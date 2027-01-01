#!/usr/bin/env python3
"""Build a local Belgium place finder and help points from two pinned files.

python -B tools/build_pilot_be.py --source DIR --work DIR
See docs/PILOT-BE-PLACES.md. Only the PBF reader needs pyosmium.
"""
import argparse
from collections import Counter, defaultdict
from contextlib import closing
import json
import math
import os
from pathlib import Path
import shutil
import sqlite3
import stat
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools.build_map import MAP_SCHEMA
from tools.build_region_es import PLACE_SCHEMA, sha256

OSM = {
    'file': 'belgium-261227.osm.pbf',
    'url': 'https://download.geofabrik.de/europe/belgium/belgium-261227.osm.pbf',
    'bytes': 702306651,
    'sha256': '9705c479e0099f4b1db549a2ef0140c22ff3069e91334c84e86aadcfa833c1e9',
    'data_as_of': '2026-12-27T21:21:36Z',
    'credit': '© OpenStreetMap contributors (ODbL 1.0)',
    'licence': 'https://opendatacommons.org/licenses/odbl/1-0/',
}
GAPD = {
    'file': 'regions.geojson',
    'url': 'https://eservices.minfin.fgov.be/geoservices/arcgis/services/WMS/Cadastral_LayersWFS/'
           'MapServer/WFSServer?SERVICE=WFS&VERSION=2.0.0&REQUEST=GetFeature&TYPENAMES=CL:Region'
           '&SRSNAME=EPSG:4326&OUTPUTFORMAT=GEOJSON',
    'bytes': 3089520,
    'sha256': '80821fecbf9cc0cf751933ff31db4f0e100309b6f9b6cd0f0d32a1279612e04d',
    'retrieved': '2026-12-28',
    'credit': 'FPS Finance – GAPD (CC BY 4.0)',
    'licence': 'https://creativecommons.org/licenses/by/4.0/',
    'use': 'Administrative units - current situation. Axes reversed for clipping and counts only.',
}
REGIONS = {'04000': 'BE-BRU', '02000': 'BE-VLG', '03000': 'BE-WAL'}
RINGS = {'BE-BRU': {'polygons': 1, 'holes': 0}, 'BE-VLG': {'polygons': 24, 'holes': 9},
         'BE-WAL': {'polygons': 2, 'holes': 5}}
GEO = Path('derived/geo')


def verified(source, pin):
    path = source / pin['file']
    if path.stat().st_size != pin['bytes'] or sha256(path) != pin['sha256']:
        raise ValueError(f'{path.name} does not match the pinned size and SHA-256')
    return path


class Ring:
    """Ray crossing with a bounding box and a latitude index for the long borders."""

    def __init__(self, coordinates):
        # This particular WFS response uses EPSG:4326 axis order, even in GeoJSON.
        points = [(lon, lat) for lat, lon in coordinates]
        if len(points) < 4 or points[0] != points[-1]:
            raise ValueError('Invalid GAPD ring')
        xs, ys = zip(*points)
        self.west, self.east = min(xs), max(xs)
        self.south, self.north = min(ys), max(ys)
        self.edges = defaultdict(list)
        for (x, y), (xx, yy) in zip(points, points[1:]):
            if y == yy:
                continue
            if y > yy:
                x, y, xx, yy = xx, yy, x, y
            edge = (y, yy, x, (xx - x) / (yy - y))
            for band in range(int(y * 2000), int(yy * 2000) + 1):
                self.edges[band].append(edge)

    def contains(self, lon, lat):
        if not (self.west <= lon <= self.east and self.south <= lat <= self.north):
            return False
        inside = False
        for y, yy, x, slope in self.edges.get(int(lat * 2000), ()):
            if y <= lat < yy and lon < x + (lat - y) * slope:
                inside = not inside
        return inside


class Boundaries:
    def __init__(self, path):
        self.parts = []
        self.counts = {}
        for feature in json.loads(path.read_bytes())['features']:
            code = REGIONS[feature['properties']['AdReKey']]
            geom = feature['geometry']
            if code in self.counts or geom['type'] != 'MultiPolygon' or not geom['coordinates']:
                raise ValueError('Expected one GAPD MultiPolygon per region')
            polygons = geom['coordinates']
            self.counts[code] = {'polygons': len(polygons), 'holes': sum(len(p) - 1 for p in polygons)}
            for polygon in polygons:
                outer, *holes = map(Ring, polygon)
                self.parts.append((code, outer, holes))
        if self.counts != RINGS:
            raise ValueError('Unexpected GAPD region, polygon or hole counts')

    def region(self, lon, lat):
        for code, outer, holes in self.parts:
            if outer.contains(lon, lat) and not any(h.contains(lon, lat) for h in holes):
                return code
        return None


# QA only. Neither register contributes any rows or aliases to the OSM databases.
def check_best(row, boundaries):
    """Return a rejection reason or None, and the original text box number if kept."""
    if row.get('status') != 'current':
        return 'non_current', None
    try:
        x, y = float(row['EPSG:3812_x']), float(row['EPSG:3812_y'])
        if x == y == 0:
            return 'zero_pair', None
        lon, lat = float(row['EPSG:4326_lon']), float(row['EPSG:4326_lat'])
    except (KeyError, TypeError, ValueError):
        return 'invalid', None
    if not all(map(math.isfinite, (x, y, lon, lat))):
        return 'invalid', None
    if not boundaries.region(lon, lat):
        return 'outside', None
    return None, row.get('box_number', '')


def ngi_hospital(subtype, status):
    """NGI healthcare inventory candidate only. No inference about access or emergency care."""
    return subtype == 5513 and status == 2


def place_row(tags, name, lat, lon, rank):
    """Use only names attested on this object. FTS5 indexes both name and detail."""
    names = dict.fromkeys(v.strip() for v in (name, tags.get('name:nl'), tags.get('name:fr'),
                                              tags.get('name:de'), tags.get('name:en')) if v and v.strip())
    if names:
        primary, *aliases = names
        detail = ' · '.join([*aliases, 'OpenStreetMap'])
        return primary, tags['place'], detail, lat, lon, rank, 'OpenStreetMap'


def read_osm(path):
    import osmium
    from tools import build_places_region as osm

    class Extract(osm.Extract):
        def add_place(self, tags, name, lat, lon):
            rank = osm.PLACE.get(tags.get('place'))
            if rank:
                row = place_row(tags, name, lat, lon, rank)
                if row:
                    self.places.append(row)
                    return True
            return False

        def add_poi(self, tags, name, lat, lon):
            if osm.poi_class(tags) and not any(tags.get(k) == 'yes' for k in
                                              ('abandoned', 'disused', 'demolished', 'construction')):
                return super().add_poi(tags, name, lat, lon)
            return False

    reader = Extract('Belgium', None)
    # Filter callbacks only. Untagged nodes and member ways still participate in area assembly.
    keys = osmium.filter.KeyFilter('place', 'amenity', 'emergency', 'shop', 'tourism')
    reader.apply_file(str(path), locations=True, filters=[keys.enable_for(osmium.osm.NODE | osmium.osm.AREA)])
    return reader.places, reader.pois


def clip(rows, boundaries, layer, receipt):
    by_region = Counter(dict.fromkeys(REGIONS.values(), 0))
    kept = []
    unmatched = 0
    for row in sorted(set(rows)):
        lon, lat = (row[4], row[3]) if layer == 'places' else row[2:4]
        region = boundaries.region(lon, lat)
        if region is None:
            unmatched += 1
        else:
            by_region[region] += 1
            kept.append(row)
    receipt[layer] = {'candidates': len(rows), 'duplicates': len(rows) - unmatched - len(kept),
                      'unmatched': unmatched, 'rows': len(kept), 'regions': dict(by_region)}
    return kept


def metadata():
    return {'builder': 'build_pilot_be', 'code': 'BE', 'region': 'Belgium',
            'source': OSM['credit'], 'licence': OSM['licence'], 'data_as_of': OSM['data_as_of'],
            'boundary': GAPD['credit'], 'boundary_licence': GAPD['licence'],
            'boundary_date': GAPD['retrieved'], 'boundary_use': GAPD['use']}


def write_databases(geo, places, pois):
    geo.mkdir(parents=True)
    with closing(sqlite3.connect(geo / 'places.sqlite')) as db, db:
        db.executescript('BEGIN; ' + PLACE_SCHEMA)
        db.execute('CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT)')
        db.executemany('INSERT INTO meta VALUES (?,?)', metadata().items())
        db.executemany('INSERT INTO place(name,kind,detail,lat,lon,rank,source) VALUES (?,?,?,?,?,?,?)', places)
        db.execute("INSERT INTO place_fts(place_fts) VALUES ('rebuild')")
        db.execute("INSERT INTO place_fts(place_fts,rank) VALUES ('integrity-check',1)")
    with closing(sqlite3.connect(geo / 'national.sqlite')) as db, db:
        # Even with no roads, server.places uses feat_idx and feat to rank exact village matches.
        db.executescript('BEGIN; ' + MAP_SCHEMA)
        db.executemany('INSERT INTO meta VALUES (?,?)', metadata().items())
        db.executemany('INSERT INTO poi(cls,name,lon,lat) VALUES (?,?,?,?)', pois)
        db.execute('CREATE INDEX poi_cls ON poi(cls,lon,lat)')


DATABASES = {'places.sqlite': ('place', 'places'), 'national.sqlite': ('poi', 'pois')}
FILES = {GEO / name for name in DATABASES} | {Path('build.json')}
DIRECTORIES = {GEO, GEO.parent}


def inspect_tree(root):
    """Never follow a link, including a Windows junction, or silently skip an unreadable directory."""
    def fail(error):
        raise error

    def regular(path, is_dir):
        info = path.lstat()
        if (getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
                or not (stat.S_ISDIR if is_dir else stat.S_ISREG)(info.st_mode)):
            raise ValueError(f'Unexpected file or link: {path}')

    regular(root, True)
    found = set()
    for folder, dirs, files in os.walk(root, followlinks=False, onerror=fail):
        for name in dirs + files:
            path = Path(folder) / name
            rel = path.relative_to(root)
            if rel not in (DIRECTORIES if name in dirs else FILES):
                raise ValueError(f'Unexpected pilot entry: {path}')
            regular(path, name in dirs)
            found.add(rel)
    if found != FILES | DIRECTORIES:
        raise ValueError('Incomplete pilot build; inspect before rebuilding')


def fingerprints(geo):
    return {name: {'bytes': (geo / name).stat().st_size, 'sha256': sha256(geo / name)}
            for name in DATABASES}


def valid_counts(counts):
    fields = ('candidates', 'duplicates', 'unmatched', 'rows')
    if not isinstance(counts, dict) or set(counts) != {*fields, 'regions'}:
        return False
    regions = counts['regions']
    if not isinstance(regions, dict) or regions.keys() != RINGS.keys():
        return False
    values = [counts[key] for key in fields] + list(regions.values())
    return (all(type(n) is int and n >= 0 for n in values)
            and counts['rows'] == sum(regions.values())
            and counts['candidates'] == counts['duplicates'] + counts['unmatched'] + counts['rows'])


def check(root):
    inspect_tree(root)
    receipt = json.loads((root / 'build.json').read_bytes())
    geo = root / GEO
    if (not isinstance(receipt, dict) or set(receipt) != {'metadata', 'inputs', 'boundaries', 'places', 'pois', 'files'}
            or receipt['metadata'] != metadata() or receipt['inputs'] != [OSM, GAPD]
            or receipt['boundaries'] != RINGS or receipt['files'] != fingerprints(geo)):
        raise ValueError('Modified or foreign pilot build')
    for name, (table, layer) in DATABASES.items():
        counts = receipt[layer]
        if not valid_counts(counts):
            raise ValueError(f'Invalid {layer} receipt')
        with closing(sqlite3.connect((geo / name).resolve().as_uri() + '?mode=ro', uri=True)) as db:
            if db.execute('PRAGMA integrity_check').fetchall() != [('ok',)]:
                raise ValueError(f'{name} failed integrity_check')
            rows = db.execute(f'SELECT count(*) FROM {table}').fetchone()[0]
            if not rows or rows != counts['rows'] or dict(db.execute('SELECT key,value FROM meta')) != metadata():
                raise ValueError(f'Invalid counts or metadata in {name}')
            if layer == 'places':
                if not db.execute("SELECT rowid FROM place_fts WHERE place_fts MATCH 'OpenStreetMap' LIMIT 1").fetchone():
                    raise ValueError('Missing place index')
            else:
                db.execute('SELECT id FROM feat_idx JOIN feat USING(id) LIMIT 1')
    return receipt


def previous(live, old):
    if os.path.lexists(old):
        if not os.path.lexists(live):
            raise ValueError('Only build.old/ remains. Inspect and restore build.old/ to build/ '
                             'to preserve the previous build. Discard only after verification.')
        raise ValueError('Inspect retained build.old/ and move it aside before rebuilding')
    if os.path.lexists(live):
        return check(live)


def ascii_text(value):
    return str(value).encode('ascii', 'backslashreplace').decode('ascii')


def build(work, source):
    live, stage, old = (work / name for name in ('build', 'build.new', 'build.old'))
    before = previous(live, old)
    # Exclusive creation also guards against an interrupted build or a second writer.
    stage.mkdir(parents=True)
    try:
        borders = Boundaries(verified(source, GAPD))
        places, pois = read_osm(verified(source, OSM))
        receipt = {'metadata': metadata(), 'inputs': [OSM, GAPD], 'boundaries': borders.counts}
        places = clip(places, borders, 'places', receipt)
        pois = clip(pois, borders, 'pois', receipt)
        write_databases(stage / GEO, places, pois)
        receipt['files'] = fingerprints(stage / GEO)
        (stage / 'build.json').write_text(json.dumps(receipt, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        if check(stage) != receipt or previous(live, old) != before:
            raise ValueError('Pilot changed during build')
        if before:
            live.rename(old)
        try:
            if before:
                inspect_tree(old)
            stage.rename(live)
        except BaseException:
            if before:
                old.rename(live)
            raise
    except BaseException:
        shutil.rmtree(stage, ignore_errors=True)
        raise

    if before:
        try:
            shutil.rmtree(old)
        except OSError as error:
            receipt.update(retained_old=True, cleanup_error=ascii_text(error))
            print('WARNING: New build is live. Inspect retained build.old/: ' + receipt['cleanup_error'],
                  file=sys.stderr)
    return receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--work', type=Path, required=True, help='parent directory for build/')
    parser.add_argument('--source', type=Path, required=True, help='read-only directory with both pinned inputs')
    args = parser.parse_args()
    start = time.monotonic()
    try:
        report = build(args.work, args.source)
    except (OSError, ValueError, RuntimeError, sqlite3.Error, ImportError) as error:
        sys.exit('Pilot failed: ' + ascii_text(error))
    print(json.dumps(report, indent=2))
    print(f'Build took {time.monotonic() - start:.2f} seconds')


if __name__ == '__main__':
    main()
