#!/usr/bin/env python3
"""Build-time Niedersachsen validation and enrichment; no runtime network access.

The BKG VG250 boundaries are generalized; polygon intersections and the ALKIS
name comparison are diagnostic, not legal boundary or street-completeness claims.
Never merge different facilities merely because their names are similar.
"""
import argparse
import csv
import hashlib
import io
import json
import re
import shutil
import sqlite3
import unicodedata
import zipfile
from collections import Counter, defaultdict
from contextlib import closing
from pathlib import Path

try:
    from . import de_ni_geonam
except ImportError:
    import de_ni_geonam

ADDRESS_URL = 'https://data.openaddresses.io/cache/uploads/jeffdefacto/2026-08-04-e51tq/ni_alkis_addresses.csv.zip'
ADDRESS_SOURCE = 'GeoBasis-DE/LGLN (2026), ALKIS building-derived addresses via OpenAddresses, CC BY 4.0'
BKG_SOURCE = '© BKG (2026) dl-de/by-2-0; VG250 01.01.2026, transformed; https://sgx.geodatenzentrum.de/web_public/gdz/datenquellen/datenquellen_vg_nuts.pdf'
BKG_URL = 'https://daten.gdz.bkg.bund.de/produkte/vg/vg250_ebenen_0101/2026/vg250_01-01.utm32s.gpkg.ebenen.zip'
STREET_SOURCE = 'LGLN (2026), ALKIS Straßennamen, CC BY 4.0'
STREET_URL = 'https://alkis.stac.lgln.niedersachsen.de/collections/alkis-strassennamen'
CC = 'https://creativecommons.org/licenses/by/4.0/'


def digest(path):
    with open(path, 'rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def norm(text):
    text = unicodedata.normalize('NFC', text).lower()
    text = text.translate(str.maketrans({'ä': 'ae', 'ö': 'oe', 'ü': 'ue', 'ß': 'ss'}))
    return ' '.join(w[:-7] + 'str' if w.endswith('strasse') else w
                    for w in re.sub(r'[^a-z0-9 ]+', ' ', text).split())


def number(text):
    match = re.fullmatch(r'0*([1-9]\d*)\s*([a-zA-Z]?)', text.strip())
    return match.group(1) + match.group(2).upper() if match else ''


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def source_csv(path):
    """Read a single local CSV from a ZIP, without unpacking arbitrary paths."""
    with zipfile.ZipFile(path) as archive:
        members = [n for n in archive.namelist() if n.lower().endswith('.csv')]
        if len(members) != 1:
            raise ValueError(f'Expected one CSV in {path.name}, got {members}')
        with archive.open(members[0]) as stream:
            yield from csv.DictReader(io.TextIOWrapper(stream, encoding='utf-8-sig', newline=''))


def build_addresses(archive, output, district_for=None):
    """Use only the supplied building-derived street/number/city and coordinates.

    Postcodes are absent from this source, so store empty strings, not guesses.
    Source representative building points are not guaranteed entrances.
    """
    if output.exists():
        raise FileExistsError(output)
    counts = Counter()
    districts = Counter()
    output.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(output)) as db:
        db.executescript('''CREATE TABLE addr(num TEXT, street TEXT, norm TEXT, city TEXT, state TEXT,
          zip TEXT, lat REAL, lon REAL, district TEXT);
          CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT);
          CREATE UNIQUE INDEX addr_unique ON addr(num,norm,city,lat,lon);''')
        for row in source_csv(archive):
            counts['source_rows'] += 1
            if not {'street','number','city','X','Y'} <= row.keys():
                raise ValueError('Unexpected OpenAddresses columns: ' + repr(sorted(row)))
            street, city = (row['street'] or '').strip(), (row['city'] or '').strip()
            num = number(row['number'] or '')
            if not (street and city and num and norm(street)):
                counts['unsupported_or_missing_fields'] += 1
                continue
            try:
                lon, lat = de_ni_geonam.coordinates(float(row['X']), float(row['Y']))
            except (ValueError, TypeError):
                counts['invalid_or_outside_box'] += 1
                continue
            district = ''
            if district_for:
                key, district = district_for(lon, lat)
                districts[key or 'unassigned'] += 1
            cur = db.execute('INSERT OR IGNORE INTO addr VALUES (?,?,?,?,?,?,?,?,?)',
                             (num, street, norm(street), city, 'DE-NI', '', round(lat, 6), round(lon, 6), district))
            counts['indexed' if cur.rowcount else 'exact_duplicates'] += 1
        if not counts['indexed']:
            raise ValueError('No valid address rows')
        db.execute('CREATE INDEX addr_norm ON addr(norm,num)')
        db.execute('CREATE INDEX addr_zip ON addr(zip)')
        db.executemany('INSERT INTO meta VALUES (?,?)', [
            ('region','DE-NI'), ('norm','de-1'), ('count', str(counts['indexed'])),
            ('source', ADDRESS_SOURCE), ('licence', CC), ('source_url', ADDRESS_URL)])
        if db.execute('SELECT count(*) FROM addr').fetchone()[0] != counts['indexed']:
            raise ValueError('Address count mismatch')
        if db.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
            raise ValueError('Address SQLite integrity failed')
        db.commit()
    return {'counts': dict(counts), 'district_counts_before_address_dedup': dict(districts),
            'source': ADDRESS_SOURCE, 'url': ADDRESS_URL, 'sha256': digest(archive),
            'limitations': 'No postcodes; complex house numbers not supported by de-1; building representative points.'}


def add_geonam(archive, path, year=2026):
    records, report = de_ni_geonam.read_places(archive, year)
    with closing(sqlite3.connect(path)) as db:
        before = db.execute('SELECT count(*) FROM place').fetchone()[0]
        if db.execute("SELECT count(*) FROM place WHERE source LIKE 'LGLN (%'").fetchone()[0]:
            raise ValueError('GeoNam already imported')
        de_ni_geonam.append_places(db, records)
        if db.execute('SELECT count(*) FROM place').fetchone()[0] != before + len(records):
            raise ValueError('GeoNam count mismatch')
        if db.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
            raise ValueError('GeoNam merged database integrity failed')
        db.commit()
    return report


def poi_audit(path):
    """Report exact duplicates and possible nearby same-name facilities, without deleting evidence.

    Unnamed generic labels and streets are not treated as facility identities.
    0.0001-degree cells are only screening bins, not a proof of duplicate facilities.
    """
    with closing(sqlite3.connect(path)) as db:
        where = "source='OpenStreetMap' AND kind<>'street' AND name NOT LIKE 'Unnamed %'"
        exact = db.execute(f'''SELECT count(*), coalesce(sum(n-1),0) FROM
          (SELECT count(*) n FROM place WHERE {where}
           GROUP BY name,kind,lat,lon HAVING n>1)''').fetchone()
        nearby = db.execute(f'''SELECT count(*), coalesce(sum(n-1),0) FROM
          (SELECT count(*) n FROM place WHERE {where}
           GROUP BY lower(name),kind,round(lat,4),round(lon,4) HAVING n>1)''').fetchone()
    return {'exact_same_name_kind_position_groups': exact[0], 'extra_exact_rows': exact[1],
            'nearby_same_name_kind_groups': nearby[0], 'extra_nearby_rows': nearby[1],
            'note': 'Candidates include non-facility named places; no deletion, no inferred facility status.'}


class Boundaries:
    """Optional build-only Shapely/GeoPandas reader of BKG VG250."""
    def __init__(self, path):
        import geopandas as gpd
        from shapely import STRtree
        layers = gpd.list_layers(path)
        names = {name.lower(): name for name in layers.name}
        g = gpd.read_file(path, layer=names['vg250_gem'])
        g.columns = [c.lower() for c in g.columns]
        g = g[g.ags.astype(str).str.startswith('03')].to_crs(4326)
        g = g[['ags','gen','geometry']].dropna(subset=['geometry']).dissolve(by='ags', as_index=False)
        self.keys = list(g.ags)
        self.names = dict(zip(g.ags, g.gen))
        self.tree = STRtree(list(g.geometry))
        self.district_keys = {k[:5] for k in self.keys}
        if len(self.district_keys) != 45 or not {'03241','03159'} <= self.district_keys:
            raise ValueError(f'Unexpected Niedersachsen districts: {sorted(self.district_keys)}')
        k = gpd.read_file(path, layer=names['vg250_krs'])
        k.columns = [c.lower() for c in k.columns]
        self.district_names = {str(r.ags)[:5]: r.gen for r in k.itertuples() if str(r.ags).startswith('03')}

    def matches(self, geometry):
        return {self.keys[i] for i in self.tree.query(geometry, predicate='intersects')}

    def district(self, lon, lat):
        from shapely.geometry import Point
        keys = {k[:5] for k in self.matches(Point(lon, lat))}
        if len(keys) != 1:
            return '', ''
        key = keys.pop()
        return key, self.district_names.get(key, '')


def annotate_places(path, boundaries):
    """Add spatially checked municipality qualifiers, leaving ambiguous points unchanged."""
    from shapely.geometry import Point
    counts = Counter()
    with closing(sqlite3.connect(path)) as db:
        cursor = db.execute("SELECT id,lat,lon,detail FROM place WHERE source='OpenStreetMap' ORDER BY id")
        while batch := cursor.fetchmany(10000):
            updates = []
            for rowid, lat, lon, detail in batch:
                keys = boundaries.matches(Point(lon,lat))
                if len(keys) != 1:
                    counts['ambiguous_or_outside'] += 1
                    continue
                key = keys.pop()
                municipality = boundaries.names[key]
                district = boundaries.district_names.get(key[:5], '')
                qualifier = ' · '.join(dict.fromkeys(x for x in (municipality,district,'Niedersachsen') if x))
                updates.append((detail + ' · ' + qualifier, rowid))
                counts['qualified'] += 1
            db.executemany('UPDATE place SET detail=? WHERE id=?',updates)
        db.execute("INSERT INTO place_fts(place_fts) VALUES ('rebuild')")
        db.execute("INSERT INTO place_fts(place_fts,rank) VALUES ('integrity-check',1)")
        if db.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
            raise ValueError('Qualified place database integrity failed')
        db.commit()
    return dict(counts)


def unpack(blob):
    """Decode the app's packed delta-int32 WGS84 geometry."""
    from array import array
    a = array('i')
    a.frombytes(blob)
    offset = 1
    parts = []
    for _ in range(a[0]):
        size = a[offset]
        offset += 1
        x = y = 0
        points = []
        for _ in range(size):
            x += a[offset]
            y += a[offset+1]
            offset += 2
            points.append((x/1e6, y/1e6))
        if points:
            parts.append(points)
    if offset != len(a):
        raise ValueError('Invalid packed map geometry')
    return parts


def coverage(path, boundaries):
    from shapely.geometry import LineString, Point
    district_counts = Counter()
    district_pois = Counter()
    municipal_names = defaultdict(set)
    unassigned = 0
    with closing(sqlite3.connect(path)) as db:
        for cls, name, geom in db.execute("SELECT cls,name,geom FROM feat WHERE layer='road'"):
            keys = set()
            for part in unpack(geom):
                geometry = LineString(part) if len(part)>1 else Point(part[0])
                keys.update(boundaries.matches(geometry))
            if not keys:
                unassigned += 1
            for district in {k[:5] for k in keys}:
                district_counts[district] += 1
            if name:
                for key in keys:
                    municipal_names[key].add(norm(name))
        for lon, lat in db.execute('SELECT lon,lat FROM poi'):
            for district in {k[:5] for k in boundaries.matches(Point(lon,lat))}:
                district_pois[district] += 1
    report = {'source': BKG_SOURCE, 'url': BKG_URL,
              'districts': {key: {'name': boundaries.district_names.get(key,''), 'road_segments': district_counts[key],
                                  'map_poi_records': district_pois[key]} for key in sorted(boundaries.district_keys)},
              'road_segments_without_ni_intersection': unassigned,
              'note': 'A road intersecting multiple districts counts in each; approximate VG250 boundaries, not coverage guarantee.'}
    if any(not entry['road_segments'] for entry in report['districts'].values()):
        raise ValueError('A Niedersachsen district contains no mapped roads')
    return report, municipal_names


def official_streets(path, mapped, ags_col, street_col, encoding, delimiter):
    """Explicit source fields; unknown layout must be inspected rather than guessed."""
    expected = defaultdict(set)
    with path.open(encoding=encoding, newline='') as stream:
        reader = csv.DictReader(stream, delimiter=delimiter)
        if not reader.fieldnames or not {ags_col, street_col} <= set(reader.fieldnames):
            raise ValueError(f'Official CSV fields: {reader.fieldnames}')
        for row in reader:
            key, name = row[ags_col].strip(), row[street_col].strip()
            if not re.fullmatch(r'03\d{6}',key) or not norm(name):
                raise ValueError(f'Invalid official street row at line {reader.line_num}')
            expected[key].add(norm(name))
    if len({k[:5] for k in expected}) != 45:
        raise ValueError('Official register does not contain all 45 districts')
    result = {}
    for key in sorted(expected):
        missing = sorted(expected[key] - mapped.get(key,set()))
        result[key] = {'official_normalized_names': len(expected[key]), 'matched': len(expected[key])-len(missing),
                       'unmatched_normalized_names': missing}
    return {'source': STREET_SOURCE, 'url': STREET_URL, 'sha256': digest(path),
            'municipalities': result, 'note': 'Unmatched names are candidates for review, not confirmed missing roads; normalization can conflate names.'}


def manifest(root, report):
    geo = root / 'derived' / 'geo'
    paths = sorted(geo.rglob('*.sqlite'))
    files = {f.relative_to(root).as_posix(): f.stat().st_size for f in paths}
    write_json(root / 'enrichment.json', report)
    prior = json.loads((root / 'build.json').read_text(encoding='utf-8'))
    prior['enrichment'] = report
    prior['outputs'] = {name: {'bytes': size, 'sha256': digest(root/name)} for name,size in files.items()}
    prior['note'] = 'OSM source includes Bremen; optional separate-source ALKIS addresses and GeoNam place records. See enrichment.json.'
    write_json(root / 'build.json', prior)
    map_files = {name:size for name,size in files.items() if '/addresses/' not in name}
    write_json(root / 'map-set.json', {'name':'DE-NI','files':map_files,'bytes':sum(map_files.values())})
    (root/'DATA-LICENCES.txt').write_text(
        'Map and OSM place records: © OpenStreetMap contributors, ODbL 1.0; https://www.openstreetmap.org/copyright\n'
        'Source: https://download.geofabrik.de/europe/germany/niedersachsen.html\n'
        'GeoNam (if included): LGLN (2026), CC BY 4.0; transformed coordinates, indexed names.\n'
        'Addresses (if included): ' + ADDRESS_SOURCE + '; transformed coordinates, normalized addresses; ' + CC + '\n'
        'Boundary audit (if included): ' + BKG_SOURCE + '; https://www.govdata.de/dl-de/by-2-0\n'
        'Street audit (if included): ' + STREET_SOURCE + '; normalized and compared; ' + CC + '\n'
        'See build.json and enrichment.json for source and output checksums and limits.\n', encoding='utf-8')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('map', type=Path, help='fresh staged map directory, not an installed map')
    address_input = parser.add_mutually_exclusive_group()
    address_input.add_argument('--addresses', type=Path)
    address_input.add_argument('--prebuilt-addresses', type=Path, help='verified address SQLite from this run')
    parser.add_argument('--address-report', type=Path)
    parser.add_argument('--geonam', type=Path)
    parser.add_argument('--boundaries', type=Path, help='unpacked BKG VG250 GeoPackage')
    parser.add_argument('--streets', type=Path, help='official street CSV, explicit field names required')
    parser.add_argument('--ags-column')
    parser.add_argument('--street-column')
    parser.add_argument('--street-encoding', default='utf-8-sig')
    parser.add_argument('--street-delimiter', default=';')
    args = parser.parse_args()
    geo = args.map/'derived'/'geo'
    if (args.map/'enrichment.json').exists():
        raise FileExistsError('Refusing to enrich twice')
    if args.streets and not (args.boundaries and args.ags_column and args.street_column):
        parser.error('--streets requires --boundaries, --ags-column and --street-column')
    if args.prebuilt_addresses and not args.address_report:
        parser.error('--prebuilt-addresses requires --address-report')
    report = {}
    boundaries = Boundaries(args.boundaries) if args.boundaries else None
    if boundaries:
        report['coverage'], mapped = coverage(geo/'national.sqlite', boundaries)
        report['municipality_qualifiers'] = annotate_places(geo/'places.sqlite', boundaries)
        report['boundaries_sha256'] = digest(args.boundaries)
        if args.streets:
            report['official_street_comparison'] = official_streets(args.streets,mapped,args.ags_column,args.street_column,args.street_encoding,args.street_delimiter)
            street_meta = args.streets.with_name('street-source.json')
            if street_meta.exists():
                report['official_street_comparison']['source_accounting'] = json.loads(street_meta.read_text(encoding='utf-8'))
    if args.addresses:
        report['addresses'] = build_addresses(args.addresses, geo/'addresses'/'DE-NI.sqlite',
                                              boundaries.district if boundaries else None)
    if args.prebuilt_addresses:
        report['addresses'] = json.loads(args.address_report.read_text(encoding='utf-8'))
        with closing(sqlite3.connect(args.prebuilt_addresses.resolve().as_uri()+'?mode=ro', uri=True)) as db:
            if db.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
                raise ValueError('Prebuilt address database integrity failed')
            if db.execute('SELECT count(*) FROM addr').fetchone()[0] != report['addresses']['counts']['indexed']:
                raise ValueError('Prebuilt address count mismatch')
        destination = geo/'addresses'/'DE-NI.sqlite'
        if destination.exists():
            raise FileExistsError(destination)
        destination.parent.mkdir(parents=True,exist_ok=True)
        shutil.copyfile(args.prebuilt_addresses,destination)
        if digest(destination) != report['addresses']['database_sha256']:
            raise ValueError('Prebuilt address database checksum mismatch')
    if args.geonam:
        report['geonam'] = add_geonam(args.geonam, geo/'places.sqlite')
    report['poi_duplicate_screen'] = poi_audit(geo/'places.sqlite')
    manifest(args.map, report)
    print(json.dumps({key: value for key,value in report.items() if key != 'official_street_comparison'}, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
