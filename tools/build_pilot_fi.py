#!/usr/bin/env python3
"""Build the local Finland place finder and help points from two pinned files.

See docs/PILOT-FI-PLACES.md. No network, Setup archive or catalog entry.
"""
import argparse
from collections import Counter, defaultdict
from contextlib import closing
import hashlib
from itertools import pairwise
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import stat
import sys
import time

if __package__ in (None, ''):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tools import build_map

GEO = Path('derived/geo')
PBF = {
    'url': 'https://download.geofabrik.de/europe/finland/finland-261201.osm.pbf',
    'bytes': 779111449,
    'sha256': '5c54e41cecf624d80cf7f1f88552276d7e7676ffba28515fe2b8d514f496f013',
    'date': '2026-12-01',
    'credit': '© OpenStreetMap contributors (ODbL 1.0)',
    'license': 'https://opendatacommons.org/licenses/odbl/1-0/',
}
WFS = {
    'url': 'https://geo.stat.fi/geoserver/tilastointialueet/wfs?service=WFS&version=1.0.0&request=GetFeature'
           '&typeName=tilastointialueet:maakunta1000k_2026&outputFormat=application/json&srsName=EPSG:4326',
    'bytes': 2291800,
    'sha256': '8e2fc8bacc21962a238436417081be2baba93dfe0fa5fa9f4070e6b0f13df440',
    'date': '2026-01-01',
    'timeStamp': '2026-12-28T20:58:08.852Z',
    'credit': 'Source: Statistics Finland (underlying municipal divisions: National Land Survey of Finland, CC BY 4.0)',
    'license': 'https://creativecommons.org/licenses/by/4.0/',
}
# Statistics Finland maakunta codes in ISO 3166-2 order, FI-01 through FI-19.
CODES = {code: f'FI-{i:02}' for i, code in enumerate(
    '21 09 14 10 18 05 16 13 08 19 06 15 12 17 11 07 04 01 02'.split(), 1)}
BBOX = (19.15, 59.60, 31.74, 70.25)
LANGUAGES = ('name:fi', 'name:sv', 'name:se', 'name:smn', 'name:sms')
PROBES = {'Helsinki', 'Turku', 'Tampere', 'Oulu', 'Rovaniemi', 'Jyväskylä', 'Östersundom',
          'Mariehamn', 'Kökar', 'Jomala', 'Inari', 'Utsjoki', 'Hillágurra',
          'Nuorgam', 'Boratbokcá', 'Geavgŋávuolle', 'Haparanda', 'Kirkenes', 'Vyborg', 'Tallinn'}
META = {
    'builder': 'build_pilot_fi', 'region': 'Finland', 'code': 'FI',
    'osm_credit': PBF['credit'], 'osm_license': PBF['license'],
    'boundary_credit': WFS['credit'], 'boundary_license': WFS['license'],
    'method': 'OSM nodes and area centroids clipped to Maakunnat 2026 (1:1,000,000)',
}


def digest(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def verify_inputs(pbf, boundary, allow_wfs_timestamp):
    if pbf.stat().st_size != PBF['bytes'] or digest(pbf) != PBF['sha256']:
        raise ValueError('PBF size or SHA-256 mismatch; use the full dated extract')
    raw = boundary.read_bytes()
    sha = hashlib.sha256(raw).hexdigest()
    source = WFS.copy()
    if len(raw) != WFS['bytes'] or sha != WFS['sha256']:
        # Verify the original byte stream after replacing ONLY the root timestamp.
        # No reserialization, rounding, key sorting or geometry equivalence.
        if not allow_wfs_timestamp:
            raise ValueError('GeoJSON size or SHA-256 mismatch; see --allow-wfs-timestamp')
        data = json.loads(raw)
        stamp = data.get('timeStamp') if isinstance(data, dict) else None
        if not isinstance(stamp, str) or not re.fullmatch(r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?Z', stamp):
            raise ValueError('Unexpected WFS timeStamp')
        key = f'"timeStamp":"{stamp}"'.encode()
        pinned = raw.replace(key, f'"timeStamp":"{WFS["timeStamp"]}"'.encode(), 1)
        if raw.count(key) != 1 or len(pinned) != WFS['bytes'] or hashlib.sha256(pinned).hexdigest() != WFS['sha256']:
            raise ValueError('GeoJSON differs beyond timeStamp; SHA-256 mismatch')
        source.update(bytes=len(raw), sha256=sha, timeStamp=stamp, pinned_sha256=WFS['sha256'])
    return json.loads(raw), {'osm': PBF, 'boundaries': source}


def inside(box, x, y):
    west, south, east, north = box
    return west <= x <= east and south <= y <= north


class Regions:
    """Index parts and their edges in 0.1-degree latitude bands for the ray test."""

    def __init__(self, data):
        self.bands = defaultdict(list)
        self.parts = {}
        self.boxes = {}
        for feature in sorted(data['features'], key=lambda f: CODES[f['properties']['maakunta']]):
            props, shape = feature['properties'], feature['geometry']
            code = CODES[props['maakunta']]
            if code in self.parts or props['vuosi'] != 2026 or shape['type'] not in ('Polygon', 'MultiPolygon'):
                raise ValueError('Unexpected maakunta feature')
            polygons = shape['coordinates'] if shape['type'] == 'MultiPolygon' else [shape['coordinates']]
            self.parts[code] = len(polygons)
            boxes = []
            for rings in polygons:
                xs, ys = zip(*rings[0])
                box = min(xs), min(ys), max(xs), max(ys)
                boxes.append(box)
                edges = defaultdict(list)
                for ring in rings:
                    if len(ring) < 4 or ring[0] != ring[-1]:
                        raise ValueError('Invalid boundary ring')
                    for (x1, y1), (x2, y2) in pairwise(ring):
                        for band in range(int(min(y1, y2) * 10), int(max(y1, y2) * 10) + 1):
                            edges[band].append((x1, y1, x2, y2))
                for band, segments in edges.items():
                    self.bands[band].append((code, box, segments))
            west, south, east, north = zip(*boxes)
            self.boxes[code] = min(west), min(south), max(east), max(north)
        if set(self.parts) != set(CODES.values()):
            raise ValueError('Expected all 19 maakunnat')

    def locate(self, x, y):
        # Even-odd across all rings subtracts holes. On a shared edge take the first ISO code.
        for code, box, edges in self.bands.get(int(y * 10), ()):
            if not inside(box, x, y):
                continue
            odd = False
            for x1, y1, x2, y2 in edges:
                if y < min(y1, y2) or y > max(y1, y2):
                    continue
                cross = (x2 - x1) * (y - y1) - (y2 - y1) * (x - x1)
                if cross == 0 and min(x1, x2) <= x <= max(x1, x2):
                    return code
                if (y1 > y) != (y2 > y) and (cross > 0) == (y2 > y1):
                    odd = not odd
            if odd:
                return code
        return None


def inventory(report, ref, tags):
    """Count raw language tags once per OSM object. Keep probe IDs even for non-indexed boundaries."""
    names = {key: tags[key] for key in LANGUAGES if key in tags}
    report['language_tags'].update(names.keys())
    if tags.get('name') in PROBES and ('place' in tags or 'boundary' in tags):
        report['probes'][ref] = {k: tags[k] for k in ('name', 'place', 'boundary', 'admin_level') if k in tags}
        report['probes'][ref].update(names)


def candidates(pbf, report):
    import osmium
    from tools import build_places_region as places

    rows = places.Extract('Finland', None)
    # The complete PBF goes through the location cache and area assembler first.
    # Limit only the Python callbacks, including raw ways/relations for the name audit.
    objects = osmium.FileProcessor(pbf).with_areas().with_filter(
        osmium.filter.KeyFilter('place', 'amenity', 'emergency', 'shop', 'tourism', *LANGUAGES))
    for obj in objects:
        kind, tags = obj.type_str(), obj.tags
        if kind != 'a':
            ref = f'{kind}{obj.id}'
            inventory(report, ref, tags)
            if kind != 'n':
                continue
            rows.node(obj)
        else:
            if tags.get('place') not in places.PLACE and not places.poi_class(tags):
                continue
            ref = ('w' if obj.from_way() else 'r') + str(obj.orig_id())
            rows.area(obj)
        if rows.places:
            row = rows.places.pop()
            yield 'place', ref, row[4], row[3], row
        elif rows.pois:
            row = rows.pois.pop()
            yield 'poi', ref, row[2], row[3], row


def build_databases(stage, pbf, regions, report):
    from tools import build_places_region as places

    pdb, ndb = places.open_dbs(stage / GEO, False, 'Finland')
    with closing(pdb), closing(ndb), (stage / 'outside.jsonl').open('w', encoding='utf-8', newline='\n') as log:
        # server.places consults feat_idx/feat for exact village matches. Leave both empty.
        ndb.executescript(build_map.MAP_SCHEMA)
        places.unique(ndb, 'poi', 'cls,name,lon,lat')
        insert = {
            'place': (pdb, 'INSERT OR IGNORE INTO place(name,kind,detail,lat,lon,rank,source) VALUES (?,?,?,?,?,?,?)'),
            'poi': (ndb, 'INSERT OR IGNORE INTO poi(cls,name,lon,lat) VALUES (?,?,?,?)'),
        }
        for table, ref, x, y, row in candidates(pbf, report):
            if not inside(BBOX, x, y):
                report['outside_bbox'][table] += 1
                continue
            code = regions.locate(x, y)
            if not code:
                report['outside_polygons'][table] += 1
                for iso in ('FI-01', 'FI-19'):
                    if inside(regions.boxes[iso], x, y):
                        report['outside_in_boxes'][iso][table] += 1
                name = row[1] if table == 'poi' else row[0]
                log.write(json.dumps(dict(osm=ref, table=table, lon=x, lat=y, name=name),
                                     ensure_ascii=False) + '\n')
                continue
            db, sql = insert[table]
            if db.execute(sql, row).rowcount:
                report['regions'][code][table] += 1
                report['origins'][table][ref[0]] += 1
            else:
                report['duplicates'][table] += 1
        pdb.execute("INSERT INTO place_fts(place_fts) VALUES ('rebuild')")
        pdb.execute("INSERT INTO place_fts(place_fts,rank) VALUES ('integrity-check',1)")
        for db in (pdb, ndb):
            db.executemany('INSERT OR REPLACE INTO build_meta VALUES (?,?)', META.items())
            db.commit()


DATABASES = {'places.sqlite': 'place', 'national.sqlite': 'poi'}
FILES = ('outside.jsonl', 'derived/geo/places.sqlite', 'derived/geo/national.sqlite')


def validate_databases(stage, report):
    for name, table in DATABASES.items():
        path = stage / GEO / name
        with closing(sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True)) as db:
            if db.execute('PRAGMA integrity_check').fetchall() != [('ok',)]:
                raise ValueError(f'{name} failed integrity_check')
            if dict(db.execute('SELECT key,value FROM build_meta')) != META:
                raise ValueError(f'{name} metadata mismatch')
            n = db.execute(f'SELECT count(*) FROM {table}').fetchone()[0]
            if not n or n != sum(v[table] for v in report['regions'].values()):
                raise ValueError(f'{table} row count mismatch')
            if table == 'place':
                if not db.execute("SELECT 1 FROM place_fts WHERE place_fts MATCH 'Finland' LIMIT 1").fetchone():
                    raise ValueError('Empty place index')
            else:
                db.execute('SELECT 1 FROM feat_idx JOIN feat USING(id) LIMIT 1')
            report['rows'][table] = n


def check_tree(folder, partial=False):
    """Refuse extra paths, missing entries, links (including Windows junctions) and special files."""
    def fail(error):
        raise error

    if linked(folder) or not folder.is_dir():
        raise ValueError(f'Unexpected link or file at {folder}')
    wanted = {'derived', 'derived/geo', 'receipt.json', *FILES}
    seen = set()
    for root, dirs, files in os.walk(folder, followlinks=False, onerror=fail):
        for name in dirs + files:
            path = Path(root) / name
            rel = path.relative_to(folder).as_posix()
            if rel not in wanted or linked(path) or (rel in ('derived', 'derived/geo')) != path.is_dir():
                raise ValueError(f'Unexpected file, directory or link: {rel}')
            if name in files and not path.is_file():
                raise ValueError(f'Unexpected special file: {rel}')
            seen.add(rel)
    if not partial and seen != wanted:
        raise ValueError('Incomplete pilot build; inspect before rebuilding')


def linked(path):
    return path.is_symlink() or getattr(path.lstat(), 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT


def file_info(folder):
    return {f: {'bytes': (folder / f).stat().st_size, 'sha256': digest(folder / f)} for f in FILES}


def receipt_bytes(report):
    """Detect accidental edits to the receipt itself as well as to its listed files."""
    data = json.dumps(report, ensure_ascii=False, sort_keys=True, indent=2)
    checksum = hashlib.sha256(data.encode()).hexdigest()
    return (json.dumps(dict(report, report_sha256=checksum), ensure_ascii=False, sort_keys=True, indent=2) + '\n').encode()


def inspect_build(folder):
    check_tree(folder)
    raw = (folder / 'receipt.json').read_bytes()
    report = json.loads(raw)
    if not isinstance(report, dict) or report.get('metadata') != META or report.get('files') != file_info(folder):
        raise ValueError('Modified or foreign pilot build; inspect before rebuilding')
    report.pop('report_sha256', None)
    if raw != receipt_bytes(report):
        raise ValueError('Modified pilot receipt; inspect before rebuilding')
    return report


def preflight(root):
    live, old = root / 'build', root / 'build.old'
    if os.path.lexists(old):
        if not os.path.lexists(live):
            raise ValueError('Only build.old/ remains. Inspect and restore build.old/ to build/ to preserve '
                             'the previous build. Discard only after verification.')
        raise ValueError('Inspect retained build.old/ and remove it only after verification before rebuilding')
    if os.path.lexists(live):
        return inspect_build(live)


def publish(root, previous):
    live, stage, old = (root / name for name in ('build', 'build.new', 'build.old'))
    if preflight(root) != previous:
        raise ValueError('Previous build changed during rebuild')
    if previous:
        live.rename(old)
    try:
        stage.rename(live)
    except BaseException:
        if previous:
            old.rename(live)
        raise
    if previous:
        try:
            if inspect_build(old) != previous:
                raise ValueError('Previous build changed during swap')
            shutil.rmtree(old)
        except (OSError, ValueError) as exc:
            print(f'Warning: new build is live; retained build.old/: {ascii(str(exc))}', file=sys.stderr)
            return {'retained_old': True, 'cleanup_error': str(exc)}
    return {'retained_old': False, 'cleanup_error': None}


def build(pbf, boundary, root, allow_wfs_timestamp=False):
    previous = preflight(root)
    stage = root / 'build.new'
    if os.path.lexists(stage):
        raise ValueError('Inspect existing build.new/ before rebuilding')
    data, sources = verify_inputs(pbf, boundary, allow_wfs_timestamp)
    regions = Regions(data)
    report = {
        'metadata': META, 'sources': sources, 'bbox': list(BBOX), 'rows': {},
        'regions': {iso: dict(parts=n, place=0, poi=0) for iso, n in regions.parts.items()},
        'outside_bbox': dict(place=0, poi=0), 'outside_polygons': dict(place=0, poi=0),
        'duplicates': dict(place=0, poi=0),
        'outside_in_boxes': {iso: dict(place=0, poi=0) for iso in ('FI-01', 'FI-19')},
        'origins': {key: dict(n=0, w=0, r=0) for key in ('place', 'poi')},
        'language_tags': Counter(), 'probes': {},
    }
    stage.mkdir(parents=True)
    try:
        build_databases(stage, pbf, regions, report)
        validate_databases(stage, report)
        report['files'] = file_info(stage)
        (stage / 'receipt.json').write_bytes(receipt_bytes(report))
        if inspect_build(stage) != report:
            raise ValueError('Staged receipt mismatch')
        status = publish(root, previous)
    except BaseException:
        if os.path.lexists(stage):
            check_tree(stage, partial=True)
            shutil.rmtree(stage)
        raise
    return {**report, **status}


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--pbf', type=Path, required=True)
    parser.add_argument('--boundary', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True, help='parent directory of the isolated build/')
    parser.add_argument('--allow-wfs-timestamp', action='store_true',
                        help='accept a fresh WFS response only if the root timeStamp alone differs')
    args = parser.parse_args()
    start = time.monotonic()
    try:
        result = build(args.pbf, args.boundary, args.out, args.allow_wfs_timestamp)
    except (OSError, ValueError, RuntimeError, sqlite3.Error, ImportError) as exc:
        parser.exit(1, f'Finland pilot failed: {ascii(str(exc))}\n')
    print(json.dumps({k: result[k] for k in ('rows', 'outside_polygons', 'retained_old', 'cleanup_error')}))
    print(f'Built FI in {time.monotonic() - start:.2f} seconds')


if __name__ == '__main__':
    main()
