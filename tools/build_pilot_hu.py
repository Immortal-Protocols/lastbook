#!/usr/bin/env python3
"""Build a local Hungary places and help-points pilot from two pinned files.

See docs/PILOT-HU-PLACES.md. Only a real build needs osmium and pyproj.
"""
import argparse
import hashlib
import json
import os
import shutil
import sqlite3
import stat
import sys
import zipfile
from collections import Counter, defaultdict
from contextlib import closing
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from engine.setup import install
from tools import build_map
from tools.build_region_es import GEO, PLACE_SCHEMA, finish_databases, sha256

PBF = {
    'name': 'hungary-261227.osm.pbf',
    'url': 'https://download.geofabrik.de/europe/hungary/hungary-261227.osm.pbf',
    'bytes': 334080399, 'sha256': '958fc745c5653068ce12215d2992cff653dc6c427f7504e53161031bf0fcfe5e',
    'data_as_of': '2026-12-27T21:21:36Z',
}
ARCHIVE = {
    'name': 'AdministrativeUnits2025.geojson.zip',
    'url': 'https://inspire.lechnerkozpont.hu/inspire/atom/data/AdministrativeUnits2025.geojson.zip',
    'bytes': 8025146, 'sha256': '411a2cabd8503b91dd2ef43d11421e09186ac883be650622e76784c006f21d82',
}
MEMBER = {
    'name': 'AU.AdministrativeUnits.2025.geojson',
    'bytes': 30276644, 'sha256': 'a4ce979ceed2d47b1924b64f5f955a0e2daa1b4f0016f88337c0f356530c8086',
    'edition': '2025',
}
TITLE = 'Hungary'
DATE = PBF['data_as_of'][:10]
CREDIT = '© OpenStreetMap contributors (ODbL 1.0) · Lechner Knowledge Center (CC BY 4.0)'
ATTRIBUTION = ('Based on geospatial data provided by Lechner Knowledge Center, modified by Lastbook '
               '(hello@lastbook.org). Licensed under CC BY 4.0. Selected and reprojected national and '
               'county boundaries to filter and count OpenStreetMap points.')
COUNTIES = {
    'HU-BA': 'Baranya', 'HU-BE': 'Békés', 'HU-BK': 'Bács-Kiskun', 'HU-BU': 'Budapest',
    'HU-BZ': 'Borsod-Abaúj-Zemplén', 'HU-CS': 'Csongrád-Csanád', 'HU-FE': 'Fejér',
    'HU-GS': 'Győr-Moson-Sopron', 'HU-HB': 'Hajdú-Bihar', 'HU-HE': 'Heves',
    'HU-JN': 'Jász-Nagykun-Szolnok', 'HU-KE': 'Komárom-Esztergom', 'HU-NO': 'Nógrád',
    'HU-PE': 'Pest', 'HU-SO': 'Somogy', 'HU-SZ': 'Szabolcs-Szatmár-Bereg', 'HU-TO': 'Tolna',
    'HU-VA': 'Vas', 'HU-VE': 'Veszprém', 'HU-ZA': 'Zala',
}
NEIGHBOURS = ('Bratislava', 'Košice', 'Oradea', 'Arad', 'Subotica', 'Osijek', 'Graz', 'Wien', 'Uzhhorod')
ZIP_NAME = 'Lastbook-Map-HU.zip'
ENTRY = 'catalog-entry.json'
MAP_FILES = tuple(f'derived/geo/{name}' for name in (
    'map.sqlite', 'national-status.json', 'national.sqlite', 'places.sqlite', 'socal-cells.json'))
MEMBERS = (*MAP_FILES, 'map-set.json')
PREVIEW = {'library-data/catalog.json': b'[]\n', 'library-data/summary.json': b'{}\n'}


def metadata():
    return {
        'builder': 'build_pilot_hu', 'region': 'HU', 'data_as_of': DATE, 'credit': CREDIT,
        'source': PBF['url'], 'source_sha256': PBF['sha256'],
        'osm': 'https://www.openstreetmap.org/copyright',
        'odbl': 'https://opendatacommons.org/licenses/odbl/1-0/',
        'boundary_source': ARCHIVE['url'], 'boundary_sha256': ARCHIVE['sha256'],
        'boundary_member': MEMBER['name'], 'boundary_member_sha256': MEMBER['sha256'],
        'boundary_edition': MEMBER['edition'], 'attribution': ATTRIBUTION,
        'cc_by': 'https://creativecommons.org/licenses/by/4.0/',
    }


def verify(path, pin):
    if path.stat().st_size != pin['bytes'] or sha256(path) != pin['sha256']:
        raise ValueError(f"{pin['name']} does not match the pinned size and SHA-256")


def read_boundaries(path):
    # The published ZIP and its single member have different pins. Never unpack to disk.
    if path.stat().st_size == ARCHIVE['bytes']:
        verify(path, ARCHIVE)
        with zipfile.ZipFile(path) as archive:
            if archive.namelist() != [MEMBER['name']]:
                raise ValueError('Unexpected Lechner ZIP members')
            raw = archive.read(MEMBER['name'])
    elif path.stat().st_size == MEMBER['bytes']:
        raw = path.read_bytes()
    else:
        raise ValueError('Unexpected Lechner source size')
    if len(raw) != MEMBER['bytes'] or hashlib.sha256(raw).hexdigest() != MEMBER['sha256']:
        raise ValueError('Lechner GeoJSON does not match the pinned size and SHA-256')
    return json.loads(raw)


def projector():
    from pyproj import Transformer
    return Transformer.from_crs(23700, 4326, always_xy=True).transform


class Polygon:
    """Ray crossing with a bounding box and narrow latitude bands of candidate edges."""

    def __init__(self, rings, project):
        self.edges = defaultdict(list)
        for index, ring in enumerate(rings):
            points = [project(x, y) for x, y in ring]
            if len(points) < 4 or points[0] != points[-1]:
                raise ValueError('Invalid boundary ring')
            if index == 0:
                xs, ys = zip(*points)
                self.bounds = (min(xs), min(ys), max(xs), max(ys))
            for (a, b), (c, d) in zip(points, points[1:]):
                for band in range(int(min(b, d) * 100), int(max(b, d) * 100) + 1):
                    self.edges[band].append((a, b, c, d))

    def contains(self, x, y):
        west, south, east, north = self.bounds
        if not (west <= x <= east and south <= y <= north):
            return False
        # Even-odd across all rings subtracts Pest's hole regardless of winding.
        # Include the boundary. Half-open y intervals count a vertex only once.
        inside = False
        for a, b, c, d in self.edges.get(int(y * 100), ()):
            if (y - b) * (c - a) == (x - a) * (d - b) and (
                    min(a, c) <= x <= max(a, c) and min(b, d) <= y <= max(b, d)):
                return True
            if (b > y) != (d > y) and x < a + (y - b) * (c - a) / (d - b):
                inside = not inside
        return inside


def polygons(collection):
    if collection['crs']['properties']['name'] != 'urn:ogc:def:crs:EPSG::23700':
        raise ValueError('Expected HD72 / EOV coordinates')
    project = projector()
    codes = {name: code for code, name in COUNTIES.items()}
    result = {}
    for feature in collection['features']:
        props = feature['properties']
        if props.get('inspireid') == 'HU.AU.BR.1':
            code = 'HU'
        elif props.get('gml_id') == 'HU.AU.CY.County':
            code = codes.get(props['namn'])
        else:
            continue
        geom = feature['geometry']
        # The pinned edition has one polygon per selected MultiPolygon.
        if (not code or code in result or geom['type'] != 'MultiPolygon'
                or len(geom['coordinates']) != 1):
            raise ValueError('Unexpected Lechner administrative unit')
        result[code] = Polygon(geom['coordinates'][0], project)
    if set(result) != {'HU', *COUNTIES}:
        raise ValueError('Incomplete national or county boundaries')
    return result


def county(shapes, lon, lat):
    if not shapes['HU'].contains(lon, lat):
        return None
    # Stable code order gives a shared edge to one unit only (Budapest before Pest).
    for code in COUNTIES:
        if shapes[code].contains(lon, lat):
            return code
    raise ValueError('National point without county coverage')


def extract(path):
    import osmium
    from tools.build_places_region import Extract
    reader = Extract(TITLE, None)
    # Skip Python callbacks for unrelated objects (especially building centroids).
    # Preserve all ways and relations for osmium's two-pass area assembly.
    candidates = osmium.filter.KeyFilter('place', 'amenity', 'emergency', 'shop', 'tourism')
    candidates.enable_for(osmium.osm.NODE | osmium.osm.AREA)
    reader.apply_file(str(path), locations=True, filters=[candidates])
    return reader.places, reader.pois


def clip(rows, layer, shapes, counties):
    """Count exclusions on unique rows using the regional reader's two identity keys."""
    unique = {}
    for row in rows:
        key = (row[0], row[1], row[4], row[3]) if layer == 'places' else row
        unique.setdefault(key, row)
    kept = []
    for (_, _, lon, lat), row in unique.items():
        code = county(shapes, lon, lat)
        if code:
            counties[code][layer] += 1
            kept.append(row)
    counts = {'offered': len(rows), 'duplicates': len(rows) - len(unique),
              'excluded': len(unique) - len(kept), 'stored': len(kept)}
    return kept, counts


def build_databases(geo, shapes, rows):
    counties = {code: {'places': 0, 'pois': 0} for code in COUNTIES}
    places, p = clip(rows[0], 'places', shapes, counties)
    pois, q = clip(rows[1], 'pois', shapes, counties)
    if any(not all(counts.values()) for counts in counties.values()):
        raise ValueError('Missing places or help points in a county or the capital')
    before = Counter(r[0] for r in rows[0])
    after = Counter(r[0] for r in places)
    neighbours = {n: {'offered': before[n], 'stored': after[n]} for n in NEIGHBOURS}

    meta = metadata()
    with closing(sqlite3.connect(geo / 'places.sqlite')) as db, db:
        db.executescript(PLACE_SCHEMA + 'CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT);')
        db.executemany('INSERT INTO meta VALUES (?,?)', meta.items())
        db.executemany('INSERT INTO place(name,kind,detail,lat,lon,rank,source) VALUES (?,?,?,?,?,?,?)', places)
        db.execute("INSERT INTO place_fts(place_fts) VALUES ('rebuild')")
        db.execute("INSERT INTO place_fts(place_fts,rank) VALUES ('integrity-check',1)")
    with closing(sqlite3.connect(geo / 'national.sqlite')) as db, db:
        db.executescript(build_map.MAP_SCHEMA)
        db.executemany('INSERT INTO meta VALUES (?,?)', meta.items())
        db.executemany('INSERT INTO poi(cls,name,lon,lat) VALUES (?,?,?,?)', pois)
        db.execute('CREATE INDEX poi_cls ON poi(cls,lon,lat)')
        # The server uses this spatial index for place ranking and vector tiles.
        for fid, (name, kind, _, lat, lon, _, _) in enumerate(places, 1):
            zoom = build_map.PLACE_Z.get(kind, 15)
            db.execute("INSERT INTO feat VALUES (?,'place',?,?,?,?)",
                       (fid, kind, name, zoom, build_map.pack([[lon, lat]])))
            db.execute('INSERT INTO feat_idx VALUES (?,?,?,?,?,?,?)', (fid, lon, lon, lat, lat, zoom, 30))
    finish_databases(geo, meta, len(places))
    return {'counts': {'places': p, 'pois': q}, 'counties': counties, 'neighbour_places': neighbours}


def write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + '\n',
                    encoding='utf-8', newline='\n')


def receipt(data, bounds, stats):
    files = {rel: (data / rel).stat().st_size for rel in MAP_FILES}
    return {**metadata(), 'name': 'HU', 'country': 'HU', 'title': TITLE, 'bounds': list(bounds),
            'sources': [PBF, ARCHIVE, MEMBER], **stats, 'files': files, 'bytes': sum(files.values()),
            'sha256': {rel: sha256(data / rel) for rel in files}}


def catalog_entry(bundle):
    archive = bundle / ZIP_NAME
    return {'id': 'HU', 'title': TITLE, 'kind': 'region', 'available': True,
            'includes': 'Pilot: named places and help points only',
            'installed_bytes': sum((bundle / 'data' / rel).stat().st_size for rel in MEMBERS),
            'files': [{'name': ZIP_NAME, 'kind': 'zip', 'size': archive.stat().st_size, 'sha256': sha256(archive)}]}


def pack_map(bundle, info):
    data = bundle / 'data'
    write_json(data / 'map-set.json', info)
    # build_region_es.pack_map hardcodes Spain's date, country and credits.
    timestamp = date.fromisoformat(DATE).timetuple()[:6]
    with zipfile.ZipFile(bundle / ZIP_NAME, 'x') as archive:
        for rel in MEMBERS:
            archive.writestr(zipfile.ZipInfo(rel, timestamp), (data / rel).read_bytes(), zipfile.ZIP_DEFLATED)
    write_json(bundle / ENTRY, catalog_entry(bundle))


def is_link(path):
    # Also refuse Windows junctions, including on Python 3.11.
    attrs = getattr(path.lstat(), 'st_file_attributes', 0)
    return path.is_symlink() or bool(attrs & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def walk_bundle(bundle, partial=False):
    """Refuse foreign files, even empty directories, links and edited preview libraries."""
    files = {ZIP_NAME, ENTRY} | {'data/' + rel for rel in (*MEMBERS, *PREVIEW)}
    folders = {'data', 'data/library-data', 'data/derived', 'data/derived/geo'}

    def fail(error):
        raise error

    if is_link(bundle) or not bundle.is_dir():
        raise ValueError(f'Unsafe {bundle.name} directory')
    for base, dirs, names in os.walk(bundle, onerror=fail, followlinks=False):
        for name in dirs + names:
            path = Path(base) / name
            rel = path.relative_to(bundle).as_posix()
            allowed = folders if name in dirs else files
            if rel not in allowed or is_link(path) or (name in names and not path.is_file()):
                raise ValueError(f'Unexpected file, directory or link in {bundle.name}: {rel!a}')
            allowed.remove(rel)
    if not partial and (files or folders):
        raise ValueError(f'Incomplete {bundle.name} bundle')
    for rel, expected in PREVIEW.items():
        path = bundle / 'data' / rel
        if path.exists() and path.read_bytes() != expected:
            raise ValueError(f'Modified preview library: {rel}')


def check_databases(data, info):
    places = info['counts']['places']['stored']
    pois = info['counts']['pois']['stored']
    if not places or not pois or set(info['counties']) != set(COUNTIES):
        raise ValueError('Missing pilot coverage')
    for layer, total in (('places', places), ('pois', pois)):
        if sum(c[layer] for c in info['counties'].values()) != total:
            raise ValueError('County totals disagree with receipt')
    tables = {'map': {'feat': 0, 'feat_idx': 0, 'poi': 0},
              'places': {'place': places, 'place_fts': places},
              'national': {'feat': places, 'feat_idx': places, 'poi': pois}}
    for name, counts in tables.items():
        path = data / GEO / f'{name}.sqlite'
        with closing(sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True)) as db:
            if (db.execute('PRAGMA integrity_check').fetchall() != [('ok',)]
                    or dict(db.execute('SELECT key,value FROM meta')) != metadata()):
                raise ValueError(f'Invalid {name}.sqlite')
            for table, count in counts.items():
                if db.execute(f'SELECT count(*) FROM {table}').fetchone()[0] != count:
                    raise ValueError(f'Unexpected {table} count in {name}.sqlite')


def validate(bundle, expected=None):
    walk_bundle(bundle)
    data = bundle / 'data'
    info = install.check_map(data)
    if (info.get('builder') != 'build_pilot_hu' or info.get('name') != 'HU'
            or set(info['files']) != set(MAP_FILES)):
        raise ValueError('Unexpected map-set.json')
    # Prior editions may have different source pins. Verify their files against
    # their own ZIP and receipt, and the new build against this run's inputs.
    if expected is not None:
        if info != expected:
            raise ValueError('Staged map-set.json changed')
        check_databases(data, info)
    digests = {rel: sha256(data / rel) for rel in MAP_FILES}
    if info.get('sha256') != digests:
        raise ValueError('Changed pilot map files')
    digests['map-set.json'] = sha256(data / 'map-set.json')
    entry = catalog_entry(bundle)
    if json.loads((bundle / ENTRY).read_text(encoding='utf-8')) != entry:
        raise ValueError('Local catalog entry disagrees with pilot')
    path = bundle / ZIP_NAME
    members, total = install.check_zip(path, entry['installed_bytes'], install.map_member)
    if total != entry['installed_bytes'] or [m.filename for m, _ in members] != list(MEMBERS):
        raise ValueError('Unexpected pilot ZIP members or size')
    with zipfile.ZipFile(path) as archive:
        for rel in MEMBERS:
            with archive.open(rel) as src:
                if hashlib.file_digest(src, 'sha256').hexdigest() != digests[rel]:
                    raise ValueError(f'ZIP member disagrees with preview: {rel}')
    return entry


def check_previous(live, old):
    if os.path.lexists(old):
        if not live.is_dir() or live.is_symlink():
            raise ValueError('Only build.old remains. Inspect it and restore build.old to build '
                             'to preserve the previous build before retrying.')
        raise ValueError('Inspect retained build.old and move it aside after verification before rebuilding.')
    if os.path.lexists(live):
        return validate(live)
    return None


def build(out, pbf, boundaries):
    out.mkdir(parents=True, exist_ok=True)
    live, stage, old = (out / name for name in ('build', 'build.new', 'build.old'))
    previous = check_previous(live, old)
    if os.path.lexists(stage):
        raise ValueError('Inspect existing build.new and move it aside before rebuilding.')
    verify(pbf, PBF)
    shapes = polygons(read_boundaries(boundaries))
    rows = extract(pbf)
    stage.mkdir()
    try:
        data = stage / 'data'
        (data / GEO).mkdir(parents=True)
        (data / 'library-data').mkdir()
        for rel, content in PREVIEW.items():
            (data / rel).write_bytes(content)
        stats = build_databases(data / GEO, shapes, rows)
        info = receipt(data, shapes['HU'].bounds, stats)
        pack_map(stage, info)
        entry = validate(stage, info)
        if check_previous(live, old) != previous:
            raise ValueError('Live build changed during rebuild')
        if previous:
            live.rename(old)
        try:
            stage.rename(live)
        except BaseException:
            if previous:
                old.rename(live)
            raise
    except BaseException:
        # Never clear a pre-existing stage or unrecognised contents after a failed build.
        walk_bundle(stage, partial=True)
        shutil.rmtree(stage)
        raise

    result = {'counts': stats['counts'], 'entry': entry, 'retained_old': False, 'cleanup_error': None}
    if previous:
        try:
            walk_bundle(old)
            shutil.rmtree(old)
        except (OSError, ValueError) as error:
            result.update(retained_old=True, cleanup_error=str(error))
            print(f'Warning: new build is live. Inspect retained build.old: {error!a}', file=sys.stderr)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', required=True, type=Path, help='parent directory for the local build')
    parser.add_argument('--pbf', required=True, type=Path, help=PBF['name'])
    parser.add_argument('--boundaries', required=True, type=Path, help='Lechner 2025 ZIP or its GeoJSON member')
    args = parser.parse_args()
    try:
        print(json.dumps(build(args.out, args.pbf, args.boundaries), ensure_ascii=True))
    except (OSError, ValueError, ImportError, RuntimeError, sqlite3.Error, zipfile.BadZipFile, install.Refused) as exc:
        parser.exit(1, f'Hungary pilot failed: {exc!a}\n')


if __name__ == '__main__':
    main()
