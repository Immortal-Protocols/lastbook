#!/usr/bin/env python3
"""Build a local Czech place finder and help points from two pinned files. See docs/PILOT-CZ-PLACES.md."""
import argparse
import json
import os
import shutil
import sqlite3
import stat
import sys
import time
import unicodedata
from collections import Counter, defaultdict
from contextlib import closing
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools.build_map import MAP_SCHEMA
from tools.build_region_es import PLACE_SCHEMA, sha256

OSM = {
    'url': 'https://download.geofabrik.de/europe/czech-republic/czech-republic-261227.osm.pbf',
    'bytes': 957393627,
    'sha256': '416713792f0541f0ee0a9ec688f146a0cd664b81a679c1873eac5011e4c9b636',
    'data_up_to': '2026-12-27T21:21:36Z',
    'credit': '© OpenStreetMap contributors (ODbL 1.0)',
    'copyright': 'https://www.openstreetmap.org/copyright',
    'licence': 'https://opendatacommons.org/licenses/odbl/1-0/',
}
ADM1 = {
    'url': 'https://www.geoboundaries.org/data/snapshots/'
           '1c423398df24ddf6e730b116567d2181c9782778d0459c3f3b76ca2f9f12b6bc/'
           'gbOpen/CZE/ADM1/geoBoundaries-CZE-ADM1.geojson',
    'bytes': 17203601,
    'sha256': 'a18d9c300d6c27de9f09d8ad897581c6ad9cf59a9e8f422e3c861b7db421ccf4',
    'dataset': 'geoBoundaries gbOpen CZE-ADM1-73172107',
    'year': 2021, 'built': '2026-11-02',
    'credit': 'geoBoundaries (https://www.geoboundaries.org/) · ČÚZK, 2021 · CC BY 4.0 · '
              'point clipping and regional counts by Lastbook',
    'licence': 'https://creativecommons.org/licenses/by/4.0/',
}
CREDIT = OSM['credit'] + ' · ' + ADM1['credit']
# Prague also hosts the Central Bohemian office. Test a town inside CZ-20 separately.
TOWNS = {
    'CZ-10': 'Praha', 'CZ-20': 'Kladno', 'CZ-31': 'České Budějovice', 'CZ-32': 'Plzeň',
    'CZ-41': 'Karlovy Vary', 'CZ-42': 'Ústí nad Labem', 'CZ-51': 'Liberec', 'CZ-52': 'Hradec Králové',
    'CZ-53': 'Pardubice', 'CZ-63': 'Jihlava', 'CZ-64': 'Brno', 'CZ-71': 'Olomouc',
    'CZ-72': 'Zlín', 'CZ-80': 'Ostrava',
}
FOREIGN = {'Dresden': (13.738, 51.05), 'Passau': (13.46, 48.57), 'Linz': (14.29, 48.31),
           'Wien': (16.37, 48.21), 'Katowice': (19.02, 50.26), 'Bratislava': (17.11, 48.15)}
GEO = Path('derived/geo')
DATABASES = {'places.sqlite': 'place', 'national.sqlite': 'poi'}
LIBRARY = {'library-data/catalog.json': b'[]\n', 'library-data/summary.json': b'{}\n'}


def verify(path, pin):
    if path.stat().st_size != pin['bytes'] or sha256(path) != pin['sha256']:
        raise ValueError(f'{path} does not match pinned size and SHA-256')


class Regions:
    """Index the edges crossed by an eastward ray in narrow latitude bands, without simplifying rings."""

    def __init__(self, path):
        features = json.loads(path.read_bytes())['features']
        codes = sorted(f['properties']['shapeISO'] for f in features)
        if codes != sorted(TOWNS):
            raise ValueError('unexpected Czech ADM1 codes')
        self.bands = defaultdict(lambda: defaultdict(list))
        for feature in sorted(features, key=lambda f: f['properties']['shapeISO']):
            code = feature['properties']['shapeISO']
            geom = feature['geometry']
            if geom['type'] not in ('Polygon', 'MultiPolygon'):
                raise ValueError(f'expected polygons for {code}')
            parts = geom['coordinates']
            for rings in ([parts] if geom['type'] == 'Polygon' else parts):
                for ring in rings:
                    if len(ring) < 4 or ring[0] != ring[-1]:
                        raise ValueError(f'invalid ring in {code}')
                    for (x1, y1), (x2, y2) in zip(ring, ring[1:]):
                        if y1 > y2:
                            x1, y1, x2, y2 = x2, y2, x1, y1
                        edge = x1, y1, x2, y2
                        for band in range(int(y1 * 1000), int(y2 * 1000) + 1):
                            self.bands[band][code].append(edge)

    def locate(self, lon, lat):
        # Even-odd crossings include detached parts and subtract holes. Edges belong
        # to the first covering ISO code, including horizontal edges and vertices.
        for code, edges in self.bands.get(int(lat * 1000), {}).items():
            inside = False
            for x1, y1, x2, y2 in edges:
                if y1 <= lat <= y2:
                    cross = (x2 - x1) * (lat - y1) - (lon - x1) * (y2 - y1)
                    if cross == 0 and min(x1, x2) <= lon <= max(x1, x2):
                        return code
                    if lat < y2 and cross > 0:
                        inside = not inside
            if inside:
                return code
        return None


def extract(pbf):
    import osmium
    from tools.build_places_region import Extract
    handler = Extract('Czechia', None)
    # Skip Python callbacks for unrelated nodes and areas. Keep all geometry for area assembly.
    keys = osmium.filter.KeyFilter('place', 'amenity', 'emergency', 'shop', 'tourism')
    keys.enable_for(osmium.osm.NODE | osmium.osm.AREA)
    handler.apply_file(str(pbf), locations=True, filters=[keys])
    return handler.places, handler.pois


def metadata():
    return {'builder': 'build_pilot_cz', 'region': 'Czechia', 'country': 'CZ', 'credit': CREDIT,
            'osm': json.dumps(OSM, ensure_ascii=False), 'boundary': json.dumps(ADM1, ensure_ascii=False)}


def databases(folder, pbf, regions):
    places, pois = extract(pbf)
    check_tree(folder, complete=False)
    geo = folder / GEO
    geo.mkdir(parents=True)
    # Clip only the candidates selected by the regional tool, including its area centres.
    counts = {}
    for filename, table in DATABASES.items():
        rows = places if table == 'place' else pois
        with closing(sqlite3.connect(geo / filename)) as db, db:
            if table == 'place':
                db.executescript(PLACE_SCHEMA)
                db.execute('CREATE UNIQUE INDEX place_key ON place(name,kind,lat,lon)')
                kept = [r for r in rows if regions.locate(r[4], r[3])]
                db.executemany('INSERT OR IGNORE INTO place VALUES(NULL,?,?,?,?,?,?,?)', sorted(kept))
                db.execute("INSERT INTO place_fts(place_fts) VALUES('rebuild')")
                db.execute("INSERT INTO place_fts(place_fts,rank) VALUES('integrity-check',1)")
            else:
                # The server also queries feat_idx and feat when ranking exact village matches.
                db.executescript(MAP_SCHEMA)
                db.execute('CREATE UNIQUE INDEX poi_key ON poi(cls,name,lon,lat)')
                kept = [r for r in rows if regions.locate(r[2], r[3])]
                db.executemany('INSERT OR IGNORE INTO poi VALUES(NULL,?,?,?,?)', sorted(kept))
                db.executemany('INSERT INTO meta VALUES(?,?)', metadata().items())
            db.execute('CREATE TABLE build_meta(key TEXT PRIMARY KEY, value TEXT)')
            db.executemany('INSERT INTO build_meta VALUES(?,?)', metadata().items())
            counts[table] = {'candidates': len(rows), 'outside': len(rows) - len(kept)}
    return counts


def check_names(db, regions):
    for code, name in list(TOWNS.items()) + [('CZ-63', 'Žďár nad Sázavou')]:
        folded = unicodedata.normalize('NFD', name).encode('ascii', 'ignore').decode()
        for query in {name, folded}:
            rows = db.execute('SELECT lon,lat FROM place JOIN place_fts ON place.id=place_fts.rowid '
                              "WHERE place_fts MATCH ? AND place.name=? AND kind IN ('city','town')",
                              (f'"{query}"', name))
            if not any(regions.locate(x, y) == code for x, y in rows):
                raise ValueError(f'place search failed for {query} in {code}')
    for name, point in FOREIGN.items():
        if regions.locate(*point) or db.execute('SELECT 1 FROM place WHERE name=?', (name,)).fetchone():
            raise ValueError(f'unexpected foreign city: {name}')


def measure(folder, regions):
    totals = {code: {} for code in TOWNS}
    for filename, table in DATABASES.items():
        uri = (folder / GEO / filename).resolve().as_uri() + '?mode=ro&immutable=1'
        with closing(sqlite3.connect(uri, uri=True)) as db:
            if db.execute('PRAGMA integrity_check').fetchall() != [('ok',)]:
                raise ValueError(f'integrity check failed for {filename}')
            if dict(db.execute('SELECT * FROM build_meta')) != metadata():
                raise ValueError(f'wrong metadata in {filename}')
            if table == 'place':
                check_names(db, regions)
            else:
                if dict(db.execute('SELECT * FROM meta')) != metadata():
                    raise ValueError('wrong national map credits')
                if db.execute('SELECT 1 FROM feat UNION ALL SELECT 1 FROM feat_idx LIMIT 1').fetchone():
                    raise ValueError('unexpected base map features')
            counts = Counter(regions.locate(*row) for row in db.execute(f'SELECT lon,lat FROM {table}'))
            if set(counts) != set(TOWNS):
                raise ValueError(f'{table}: missing region or point outside Czechia')
            for code, count in counts.items():
                totals[code][table] = count
    return totals


def encoded(value):
    return (json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + '\n').encode()


def check_tree(folder, complete=True):
    """Fail closed on links (including Windows junctions), unreadable directories and extra entries."""
    files = set(LIBRARY) | {'build.json', 'map-set.json'} | {(GEO / f).as_posix() for f in DATABASES}
    dirs = {'derived', 'derived/geo', 'library-data'}
    seen = set()

    def check(path, directory):
        info = path.lstat()
        if (getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
                or not (stat.S_ISDIR if directory else stat.S_ISREG)(info.st_mode)):
            raise ValueError(f'unsafe preview path: {path}')

    def fail(error):
        raise error

    check(folder, True)
    for base, children, names in os.walk(folder, followlinks=False, onerror=fail):
        for name in children + names:
            path = Path(base) / name
            rel = path.relative_to(folder).as_posix()
            directory = name in children
            if rel not in (dirs if directory else files):
                raise ValueError(f'unexpected preview entry: {path}')
            check(path, directory)
            seen.add(rel)
    if complete and seen != files | dirs:
        raise ValueError(f'incomplete pilot preview: {folder}')
    for rel, content in LIBRARY.items():
        if rel in seen and (folder / rel).read_bytes() != content:
            raise ValueError(f'modified preview library: {rel}')


def receipts(folder, regions, counts):
    check_tree(folder, complete=False)
    by_region = measure(folder, regions)
    sizes, hashes = {}, {}
    for filename, table in DATABASES.items():
        rel = (GEO / filename).as_posix()
        sizes[rel] = (folder / rel).stat().st_size
        hashes[rel] = sha256(folder / rel)
        counts[table]['rows'] = sum(entry[table] for entry in by_region.values())
    info = {'name': 'CZ', 'title': 'Czechia', 'country': 'CZ', 'scope': 'local places and help points only',
            'credit': CREDIT, 'data_as_of': OSM['data_up_to'][:10], 'sources': {'osm': OSM, 'boundary': ADM1},
            'files': sizes, 'bytes': sum(sizes.values())}
    report = {'builder': 'build_pilot_cz', 'map': info, 'sha256': hashes, 'counts': counts, 'regions': by_region}
    for filename, data in [('map-set.json', info), ('build.json', report)]:
        with (folder / filename).open('xb') as f:
            f.write(encoded(data))
    return report


def preview(folder):
    """Check ownership and all file contents without opening the existing library for writing."""
    if not os.path.lexists(folder):
        return None
    check_tree(folder)
    receipt = (folder / 'build.json').read_bytes()
    report = json.loads(receipt)
    info = report['map']
    if (receipt != encoded(report) or report['builder'] != 'build_pilot_cz'
            or info['name'] != 'CZ' or info['credit'] != CREDIT
            or info['sources'] != {'osm': OSM, 'boundary': ADM1}
            or (folder / 'map-set.json').read_bytes() != encoded(info)):
        raise ValueError(f'foreign or modified pilot receipt: {folder}')
    for filename in DATABASES:
        rel = (GEO / filename).as_posix()
        if (folder / rel).stat().st_size != info['files'][rel] or sha256(folder / rel) != report['sha256'][rel]:
            raise ValueError(f'modified preview database: {rel}')
    return report


def ascii_text(message):
    return str(message).encode('ascii', 'backslashreplace').decode()


def build(root, pbf, boundary):
    root.mkdir(parents=True, exist_ok=True)
    live, stage, old = (root / name for name in ('build', 'build.new', 'build.old'))
    if os.path.lexists(old):
        if not os.path.lexists(live):
            raise ValueError(
                f'{live} is missing while {old} exists; inspect {old} and restore it to {live} '
                f'to preserve the only previous build, or discard it intentionally only after '
                f'verification before rebuilding'
            )
        raise ValueError(
            f'inspect {old} and move it aside or remove it after verifying {live} before rebuilding'
        )
    if os.path.lexists(stage):
        raise ValueError(f'inspect and move aside or remove {stage} before rebuilding')
    previous = preview(live)
    verify(pbf, OSM)
    verify(boundary, ADM1)
    regions = Regions(boundary)
    stage.mkdir()
    try:
        counts = databases(stage, pbf, regions)
        (stage / 'library-data').mkdir()
        for rel, data in LIBRARY.items():
            (stage / rel).write_bytes(data)
        report = receipts(stage, regions, counts)
        if preview(stage) != report or preview(live) != previous or os.path.lexists(old):
            raise ValueError('pilot preview changed during build')
        if previous is not None:
            live.rename(old)
        try:
            stage.rename(live)
        except BaseException:
            if previous is not None:
                old.rename(live)
            raise
    except BaseException:
        # Never sweep a foreign file into a failed build's cleanup.
        check_tree(stage, complete=False)
        shutil.rmtree(stage)
        raise
    if previous is not None:
        try:
            if preview(old) != previous:
                raise ValueError('previous preview changed during swap')
            shutil.rmtree(old)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            report['retained_old'] = str(old)
            report['cleanup_error'] = str(exc)
            print(ascii_text(f'warning: new build is live; retained {old}: {exc}'), file=sys.stderr)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', required=True, type=Path, help='dedicated output directory')
    parser.add_argument('--pbf', required=True, type=Path)
    parser.add_argument('--boundary', required=True, type=Path)
    args = parser.parse_args()
    start = time.monotonic()
    try:
        report = build(args.root, args.pbf, args.boundary)
    except (OSError, ValueError, RuntimeError, sqlite3.Error, ImportError, KeyError, TypeError) as exc:
        sys.exit(ascii_text(f'pilot failed: {exc}'))
    print(json.dumps(report, sort_keys=True, indent=2))
    print(f'Build took {time.monotonic() - start:.2f} seconds')


if __name__ == '__main__':
    main()
