#!/usr/bin/env python3
"""Local NZ-CIT place finder and help points. See docs/PILOT-NZ-CHATHAM.md.

Only fetch uses the network. The three pinned inputs live in ROOT/sources.
Build and check never use the installed library or write to the source directory.
"""
import argparse
from contextlib import closing, contextmanager
from itertools import pairwise
import json
import os
from pathlib import Path
import shutil
import sqlite3
import stat
import sys
import tempfile
import urllib.request

if __name__ == '__main__':
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tools.build_map import MAP_SCHEMA
from tools.build_region_es import PLACE_SCHEMA, sha256

REGION = 'NZ-CIT'
TITLE = 'Chatham Islands Territory'
PBF = 'new-zealand-261227.osm.pbf'
ARCGIS = 'https://services2.arcgis.com/vKb0s8tBIA3bdocZ/ArcGIS/rest/services/'
SOURCES = {
    PBF: {
        'url': 'https://download.geofabrik.de/australia-oceania/new-zealand/' + PBF,
        'date': '2026-12-27T21:21:36Z', 'bytes': 408859731,
        'sha256': '1c6721e7834f92bd9d10c481af8eaafc8c7a387e6ca9280a0b4d1f0118d88054',
    },
    'regions.geojson': {
        'url': ARCGIS + 'Regional_Council_2025/FeatureServer/0/query?where=1%3D1&outFields=*&outSR=4326&f=geojson',
        'date': '2025-01-01', 'bytes': 9478397,
        'sha256': '533edfc3d4420681cc9c1c9fe408d2d886700e2adac62f7c03485bc969e82ffe',
    },
    'chatham.geojson': {
        'url': ARCGIS + 'Territorial_Authority_2025/FeatureServer/0/query?where=TA2025_V1_00_NAME'
                        '%20LIKE%20%27Chatham%25%27&outFields=*&outSR=4326&f=geojson',
        'date': '2025-01-01', 'bytes': 11442,
        'sha256': '5920f2829c8f55f3716e1059bdcf88d3dfeaab4439ea774a9ded1e3d6c6efbc0',
    },
}
META = {
    'builder': 'build_pilot_nz_chatham', 'region': REGION, 'title': TITLE,
    'scope': 'Local places and help points only',
    'osm': '© OpenStreetMap contributors (ODbL 1.0)',
    'osm_credit': 'https://www.openstreetmap.org/copyright',
    'osm_licence': 'https://opendatacommons.org/licenses/odbl/1-0/',
    'boundary': 'Stats NZ CC BY 4.0 · Crown copyright ©',
    'stats_nz': 'This work is based on/includes Stats NZ’s data which are licensed by Stats NZ for reuse '
                'under the Creative Commons Attribution 4.0 International licence.',
    'stats_credit': 'https://www.stats.govt.nz/about-us/copyright/',
    'stats_licence': 'https://creativecommons.org/licenses/by/4.0/',
    'selection': 'Stats NZ 2025, EPSG:4326. Filter OSM nodes and area centroids by the negative-longitude '
                 'polygon of REGC 99 (= TA 067). Exclude Manawatāwhi / Three Kings Islands.',
}


def verify(path, pin):
    if path.stat().st_size != pin['bytes'] or sha256(path) != pin['sha256']:
        raise ValueError(f'{path.name}: size or SHA-256 differs from the pinned input')


def sources(root, fetch=False):
    folder = root / 'sources'
    if fetch:
        folder.mkdir(parents=True, exist_ok=True)
    for name, pin in SOURCES.items():
        path = folder / name
        if fetch and not os.path.lexists(path):
            with tempfile.TemporaryDirectory(dir=folder) as tmp:
                part = Path(tmp) / name
                with urllib.request.urlopen(pin['url'], timeout=90) as response, part.open('xb') as out:
                    shutil.copyfileobj(response, out, 1024 * 1024)
                verify(part, pin)
                part.rename(path)
        else:
            verify(path, pin)
    return folder


def geometry(path, field, code, kind):
    features = json.loads(path.read_bytes())['features']
    matches = [f['geometry'] for f in features if f['properties'].get(field) == code]
    if len(matches) != 1 or matches[0]['type'] != kind:
        raise ValueError(f'Expected one {kind} for {field} = {code}')
    return matches[0]['coordinates']


def bounds(ring):
    xs, ys = zip(*ring)
    return [min(xs), min(ys), max(xs), max(ys)]


def contains(ring, lon, lat):
    """Even-odd crossings in one hemisphere. Include points on the boundary."""
    inside = False
    for (x, y), (u, v) in pairwise(ring):
        if min(x, u) <= lon <= max(x, u) and min(y, v) <= lat <= max(y, v):
            if (lon - x) * (v - y) == (lat - y) * (u - x):
                return True
        if (y > lat) != (v > lat) and lon < x + (u - x) * (lat - y) / (v - y):
            inside = not inside
    return inside


def boundaries(folder):
    polygons = geometry(folder / 'regions.geojson', 'REGC2025_V1_00', '99', 'MultiPolygon')
    territory = geometry(folder / 'chatham.geojson', 'TA2025_V1_00', '067', 'Polygon')
    # Both pinned polygons are simple, closed, single rings. Fail on a new shape, including holes.
    if len(polygons) != 2 or any(len(p) != 1 or len(p[0]) < 4 or p[0][0] != p[0][-1] for p in polygons):
        raise ValueError('Expected two single-ring polygons in Area Outside Region')
    west, east = sorted(polygons, key=lambda p: p[0][0][0])
    if bounds(west[0])[2] >= 0 or bounds(east[0])[0] <= 0 or west != territory:
        raise ValueError('REGC 99 must separate into western TA 067 and an eastern polygon')
    return west[0], east[0]


def extract(pbf, west):
    from osmium.filter import KeyFilter
    from tools import build_places_region as region

    class Chatham(region.Extract):
        def inside(self, lat, lon):
            return super().inside(lat, lon) and contains(west, lon, lat)

        def add_place(self, tags, name, lat, lon):
            kind = tags.get('place')
            name = name or tags.get('name:mi') or tags.get('name:rrm')
            if kind not in region.PLACE or not name:
                return False
            # Keep each name on its own OSM feature. unicode61 folds macrons at query time.
            aliases = [region.local_name(tags)]
            for key in ('name:mi', 'name:rrm', 'name:en', 'alt_name', 'alt_name:mi', 'alt_name:rrm'):
                aliases.extend(tags.get(key, '').split(';'))
            names = dict.fromkeys(v.strip() for v in aliases if v.strip() and v.strip() != name)
            detail = ' · '.join([*names, f'{TITLE} (OpenStreetMap)'])
            self.places.append((name, kind, detail, lat, lon, region.PLACE[kind], 'OpenStreetMap'))
            return True

    handler = Chatham(TITLE, bounds(west))
    # Filter callbacks, not the node locations needed to assemble areas. Keep multipolygon relations.
    keys = KeyFilter('place', 'amenity', 'shop', 'tourism', 'emergency', 'type')
    handler.apply_file(str(pbf), locations=True, filters=[keys])
    # The server's existing public-toilet pin is singular. OSM's amenity tag is plural.
    pois = [('toilet' if kind == 'toilets' else kind, name, lon, lat)
            for kind, name, lon, lat in handler.pois]
    return handler.places, pois


@contextmanager
def database(path):
    # These pilot databases are tiny. Never run schema DDL against an existing file or link.
    with path.open('xb') as out, closing(sqlite3.connect(':memory:')) as db:
        with db:
            yield db
        out.write(db.serialize())


def write_databases(geo, places, pois):
    with database(geo / 'places.sqlite') as db:
        db.executescript(PLACE_SCHEMA + '''
            CREATE UNIQUE INDEX place_key ON place(name,kind,lat,lon);
            CREATE TABLE build_meta(key TEXT PRIMARY KEY, value TEXT);''')
        db.executemany('INSERT INTO build_meta VALUES (?,?)', META.items())
        db.executemany('INSERT OR IGNORE INTO place(name,kind,detail,lat,lon,rank,source) VALUES (?,?,?,?,?,?,?)',
                       sorted(places))
        db.execute("INSERT INTO place_fts(place_fts) VALUES ('rebuild')")
        db.execute("INSERT INTO place_fts(place_fts,rank) VALUES ('integrity-check',1)")
    with database(geo / 'national.sqlite') as db:
        # Exact-name ranking in server.places joins feat_idx and feat even in a POI-only preview.
        db.executescript(MAP_SCHEMA + '''
            CREATE UNIQUE INDEX poi_key ON poi(cls,name,lon,lat);
            CREATE VIEW build_meta AS SELECT key,value FROM meta;''')
        db.executemany('INSERT INTO meta VALUES (?,?)', META.items())
        db.executemany('INSERT OR IGNORE INTO poi(cls,name,lon,lat) VALUES (?,?,?,?)', sorted(pois))


# A prefix hit on Waitangi West or the locality called Wharekauri alone would be misleading.
SEARCHES = (
    ('Waitangi', 'Waitangi', 'village'), ('Pitt Island', 'Pitt Island%', 'island'),
    ('Rēkohu', 'Chatham Island', 'island'), ('Rekohu', 'Chatham Island', 'island'),
    ('Wharekauri', 'Chatham Island', 'island'), ('Kaingaroa', 'Kaingaroa', 'hamlet'),
    ('Owenga', 'Owenga', 'village'),
)


def check_databases(geo, west, east):
    counts = {}
    for filename, table, key in (('places.sqlite', 'place', 'places'), ('national.sqlite', 'poi', 'help_points')):
        with closing(sqlite3.connect((geo / filename).resolve().as_uri() + '?mode=ro', uri=True)) as db:
            if db.execute('PRAGMA integrity_check').fetchall() != [('ok',)]:
                raise ValueError(f'{filename}: SQLite integrity check failed')
            if dict(db.execute('SELECT key,value FROM build_meta')) != META:
                raise ValueError(f'{filename}: unexpected metadata')
            points = db.execute(f'SELECT lon,lat FROM {table}').fetchall()
            if not points:
                raise ValueError(f'{filename}: no {key}')
            for lon, lat in points:
                if not isinstance(lon, float) or not isinstance(lat, float):
                    raise ValueError(f'{filename}: invalid coordinates')
                if lon >= 0 or not contains(west, lon, lat) or contains(east, lon, lat):
                    raise ValueError(f'{filename}: point outside TA 067')
            counts[key] = len(points)
            if table == 'place':
                for query, target, kind in SEARCHES:
                    hit = db.execute('SELECT 1 FROM place_fts JOIN place p ON p.id=place_fts.rowid '
                                     'WHERE place_fts MATCH ? AND p.name LIKE ? AND p.kind=?',
                                     (query, target, kind)).fetchone()
                    if not hit:
                        raise ValueError(f'Missing place search: {query}')
            elif db.execute('SELECT 1 FROM feat UNION ALL SELECT 1 FROM feat_idx LIMIT 1').fetchone():
                raise ValueError('Unexpected map features in pilot')
    return counts


GEO = Path('derived/geo')
LIBRARY = Path('library-data/catalog.json')
DATABASES = (GEO / 'places.sqlite', GEO / 'national.sqlite')
FILES = {*DATABASES, LIBRARY, Path('map-set.json'), Path('build.json')}
DIRECTORIES = {GEO, GEO.parent, LIBRARY.parent}


def inspect_tree(path, partial=False):
    """Never follow a link, including a Windows junction or a dangling link at the root."""
    def inspect(entry, directory):
        info = entry.lstat()
        regular = stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode) and info.st_nlink == 1
        if not regular or getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise ValueError(f'Unexpected link or file type: {entry}')

    def fail(error):
        raise error

    inspect(path, True)
    found = set()
    for parent, dirs, names in os.walk(path, onerror=fail, followlinks=False):
        for entries, allowed, directory in ((dirs, DIRECTORIES, True), (names, FILES, False)):
            for name in entries:
                child = Path(parent) / name
                rel = child.relative_to(path)
                if rel not in allowed:
                    raise ValueError(f'Unexpected preview entry: {child}')
                inspect(child, directory)
                found.add(rel)
    if not partial and found != FILES | DIRECTORIES:
        raise ValueError(f'Incomplete preview: {path}')
    if LIBRARY in found and (path / LIBRARY).read_bytes() != b'[]\n':
        raise ValueError(f'Modified preview library: {path}')


def encoded(value):
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + '\n').encode('utf-8')


def manifests(path, west, east):
    counts = check_databases(path / GEO, west, east)
    files = {f.as_posix(): (path / f).stat().st_size for f in DATABASES}
    info = {**META, 'sources': SOURCES, 'bounds': bounds(west), 'excluded_bounds': bounds(east)}
    map_set = {**info, 'name': REGION, 'files': files, 'bytes': sum(files.values())}
    outputs = {key: {'bytes': size, 'sha256': sha256(path / key)} for key, size in files.items()}
    return map_set, {**info, 'counts': counts, 'outputs': outputs}


def check(path, west, east):
    inspect_tree(path)
    map_set, receipt = manifests(path, west, east)
    for name, value in (('map-set.json', map_set), ('build.json', receipt)):
        if (path / name).read_bytes() != encoded(value):
            raise ValueError(f'Preview changed or inconsistent with {name}: {path}')
    return receipt


def stage(path, west, east, places, pois):
    (path / GEO).mkdir(parents=True)
    (path / LIBRARY.parent).mkdir()
    with (path / LIBRARY).open('xb') as f:
        f.write(b'[]\n')
    write_databases(path / GEO, places, pois)
    map_set, receipt = manifests(path, west, east)
    for name, value in (('map-set.json', map_set), ('build.json', receipt)):
        with (path / name).open('xb') as f:
            f.write(encoded(value))


def build(root):
    live, new, old = (root / name for name in ('build', 'build.new', 'build.old'))
    for leftover in (new, old):
        if os.path.lexists(leftover):
            raise ValueError(f'Inspect and move aside {leftover} before rebuilding')
    folder = sources(root)
    west, east = boundaries(folder)

    def current():
        return check(live, west, east) if os.path.lexists(live) else None

    before = current()
    places, pois = extract(folder / PBF, west)
    new.mkdir()
    try:
        stage(new, west, east, places, pois)
        receipt = check(new, west, east)
        if current() != before or os.path.lexists(old):
            raise ValueError('Preview changed while building')
        if before:
            live.rename(old)
        try:
            new.rename(live)
        except BaseException:
            if before:
                old.rename(live)
            raise
    except FileExistsError:
        # A name we tried to create exclusively was already taken. Preserve it for inspection.
        raise
    except BaseException:
        # Only clean our own staging tree. Leave unexpected contents for inspection.
        if os.path.lexists(new):
            inspect_tree(new, partial=True)
            shutil.rmtree(new)
        raise

    if before:
        try:
            if check(old, west, east) != before:
                raise ValueError('Previous preview changed during swap')
            shutil.rmtree(old)
        except (OSError, ValueError, sqlite3.Error) as error:
            receipt.update(retained_old=str(old), cleanup_error=str(error))
            print(f'WARNING: new build is live. Inspect retained build.old: {ascii(str(error))}', file=sys.stderr)
    return receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('fetch', 'build', 'check'))
    parser.add_argument('--root', type=Path, required=True, help='dedicated pilot directory')
    args = parser.parse_args()
    try:
        if args.action == 'fetch':
            sources(args.root, fetch=True)
            print('Verified all three pinned inputs.')
            return
        if args.action == 'build':
            report = build(args.root)
        else:
            report = check(args.root / 'build', *boundaries(sources(args.root)))
        print(json.dumps(report, ensure_ascii=True, indent=2))
    except (OSError, ValueError, RuntimeError, sqlite3.Error, ImportError) as error:
        parser.exit(1, f'NZ-CIT: {ascii(str(error))}\n')


if __name__ == '__main__':
    main()
