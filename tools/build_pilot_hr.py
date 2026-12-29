#!/usr/bin/env python3
"""Build the offline Croatia places and help-point preview from two local, pinned inputs.

See docs/PILOT-HR-PLACES.md. The output is a standalone preview, never a catalog update.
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
from collections import defaultdict
from contextlib import closing
from itertools import pairwise
from pathlib import Path

if __name__ == '__main__':
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from engine.setup import install
from tools import build_map

PBF = {
    'url': 'https://download.geofabrik.de/europe/croatia/croatia-261227.osm.pbf',
    'date': '2026-12-27T21:21:36Z',
    'bytes': 203296238,
    'sha256': '014844180c58cb6c479552fd7f490d5a09a4b9ba6a8196305e2c2668dd10e464',
}
ADM1 = {
    'url': 'https://www.geoboundaries.org/data/snapshots/'
           '1c423398df24ddf6e730b116567d2181c9782778d0459c3f3b76ca2f9f12b6bc/'
           'gbOpen/HRV/ADM1/geoBoundaries-HRV-ADM1.geojson',
    'id': 'HRV-ADM1-27960609', 'year': 2017, 'built': '2026-11-06',
    'bytes': 6643071,
    'sha256': 'a9c6bb8040cdfad51dfb5693b9a3209626a02136e4436e8af159b28a1dc821fd',
}
CREDIT = ('© OpenStreetMap contributors (ODbL 1.0) via Geofabrik · '
          'geoBoundaries gbOpen HRV ADM1 (OpenStreetMap / Wambacher, ODbL 1.0)')
META = {
    'builder': 'build_pilot_hr', 'region': 'HR', 'title': 'Croatia (Hrvatska) - places and help points',
    'credit': CREDIT, 'copyright': 'https://www.openstreetmap.org/copyright',
    'licence': 'https://opendatacommons.org/licenses/odbl/1-0/',
    'data_as_of': PBF['date'], 'boundary_year': str(ADM1['year']), 'boundary_built': ADM1['built'],
}
CODES = tuple(f'HR-{n:02d}' for n in range(1, 22))
DBS = ('derived/geo/places.sqlite', 'derived/geo/national.sqlite')
MEMBERS = (*DBS, 'map-set.json')
ARCHIVE = 'HR-places-preview.zip'


def sha256(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def verify_source(path, pin):
    if path.stat().st_size != pin['bytes'] or sha256(path) != pin['sha256']:
        raise ValueError(f'{path.name} does not match the pinned size and SHA-256')


class Ring:
    """Bucket edges by latitude so ray casting need not scan an entire coastline per point."""
    def __init__(self, points):
        if len(points) < 4 or points[0] != points[-1]:
            raise ValueError('Expected a closed ADM1 ring')
        xs, ys = zip(*points)
        self.box = min(xs), min(ys), max(xs), max(ys)
        self.edges = defaultdict(list)
        for (x1, y1), (x2, y2) in pairwise(points):
            if y1 > y2:
                x1, y1, x2, y2 = x2, y2, x1, y1
            for band in range(int(y1 * 100), int(y2 * 100) + 1):
                self.edges[band].append((x1, y1, x2, y2))

    def contains(self, x, y):
        west, south, east, north = self.box
        if not (west <= x <= east and south <= y <= north):
            return False
        inside = False
        for x1, y1, x2, y2 in self.edges.get(int(y * 100), ()):
            if y1 <= y <= y2:
                cross = (x2 - x1) * (y - y1) - (x - x1) * (y2 - y1)
                if cross == 0 and min(x1, x2) <= x <= max(x1, x2):
                    return True
                if y < y2 and cross > 0:
                    inside = not inside
        return inside


def counties(path):
    pieces = {}
    for feature in json.loads(path.read_text(encoding='utf-8'))['features']:
        code = feature['properties']['shapeISO']
        geom = feature['geometry']
        if code in pieces or geom['type'] not in ('Polygon', 'MultiPolygon'):
            raise ValueError('Duplicate county or unexpected ADM1 geometry')
        coords = geom['coordinates']
        polygons = [coords] if geom['type'] == 'Polygon' else coords
        if not polygons or not all(polygons):
            raise ValueError('Empty ADM1 geometry')
        pieces[code] = [[Ring(ring) for ring in polygon] for polygon in polygons]
    if set(pieces) != set(CODES):
        raise ValueError('Expected HR-01 through HR-21')
    return [(code, outer, holes) for code in CODES for outer, *holes in pieces[code]]


def county_at(pieces, lon, lat):
    # First ISO code wins on a shared edge. Never snap an offshore point to land.
    for code, outer, holes in pieces:
        if outer.contains(lon, lat) and not any(h.contains(lon, lat) for h in holes):
            return code
    return None


def island_point(rings, lon, lat):
    """If the centroid is in a bay, try the widest land interval at the same latitude."""
    crossings = sorted(x1 + (lat - y1) * (x2 - x1) / (y2 - y1)
                       for ring in rings for (x1, y1), (x2, y2) in pairwise(ring)
                       if (y1 > lat) != (y2 > lat))
    intervals = list(zip(crossings[::2], crossings[1::2]))
    if not intervals or any(left <= lon <= right for left, right in intervals):
        return None
    left, right = max(intervals, key=lambda span: span[1] - span[0])
    return (left + right) / 2, lat


def extract(pbf, pieces):
    from tools import build_places_region as regional

    class CroatianPlaces(regional.Extract):
        def area(self, area):
            before = len(self.places)
            super().area(area)
            if len(self.places) == before or self.places[-1][1] != 'island':
                return
            name, kind, detail, lat, lon, *rest = self.places[-1]
            if county_at(pieces, lon, lat) is not None:
                return
            # Pag's area centroid is in the bay. Use only a point inside both
            # the original OSM area (subtracting holes) and a county polygon.
            rings = [[(n.lon, n.lat) for n in ring] for outer in area.outer_rings()
                     for ring in (outer, *area.inner_rings(outer))]
            point = island_point(rings, lon, lat)
            if point and county_at(pieces, *point):
                self.island_changes.append({'name': name, 'centroid': [lon, lat], 'point': list(point)})
                self.places[-1] = (name, kind, detail, point[1], point[0], *rest)

        def add_place(self, tags, name, lat, lon):
            if not super().add_place(tags, name, lat, lon):
                return False
            # unicode61 already folds c/s/z accents, but not the crossed d.
            aliases = [tags.get('name:hr'), tags.get('name:it')]
            if 'đ' in name or 'Đ' in name:
                aliases += [name.replace('đ', d).replace('Đ', d.capitalize()) for d in ('d', 'dj')]
            _, kind, detail, *rest = self.places[-1]
            extra = [a for a in dict.fromkeys(aliases) if a and a != name and a not in detail.split(' · ')]
            self.places[-1] = (name, kind, ' · '.join([*extra, detail]), *rest)
            return True

    handler = CroatianPlaces('Croatia', None)
    handler.island_changes = []
    handler.apply_file(str(pbf), locations=True)
    return handler


def databases(data, pbf, boundary):
    from tools import build_places_region as regional

    pieces = counties(boundary)
    rows = extract(pbf, pieces)
    counts = {code: {'places': 0, 'poi': 0} for code in CODES}
    unmatched = []
    candidates = {'places': len(rows.places), 'poi': len(rows.pois)}

    def clipped(items, layer):
        for row in items:
            if layer == 'places':
                name, kind, _, lat, lon, *_ = row
            else:
                kind, name, lon, lat = row
            code = county_at(pieces, lon, lat)
            if code is None:
                unmatched.append({'layer': layer, 'kind': kind, 'name': name, 'lon': lon, 'lat': lat})
            else:
                yield row, code

    for folder in (data, data / 'derived', data / 'derived/geo'):
        folder.mkdir()
    places, national = regional.open_dbs(data / 'derived/geo', False, 'Croatia')
    with closing(places), closing(national):
        # Exact island/village searches consult feat_idx even when there is no basemap.
        # Apply the standard schema before inserting any POIs, restoring their unique key.
        national.executescript(build_map.MAP_SCHEMA)
        regional.unique(national, 'poi', 'cls,name,lon,lat')
        for db, layer, items, sql in (
            (places, 'places', rows.places, 'place(name,kind,detail,lat,lon,rank,source) VALUES (?,?,?,?,?,?,?)'),
            (national, 'poi', rows.pois, 'poi(cls,name,lon,lat) VALUES (?,?,?,?)'),
        ):
            for row, code in clipped(items, layer):
                counts[code][layer] += db.execute('INSERT OR IGNORE INTO ' + sql, row).rowcount
            db.executemany('INSERT OR REPLACE INTO build_meta VALUES (?,?)', META.items())
        national.executemany('INSERT INTO meta VALUES (?,?)', META.items())
        places.execute("INSERT INTO place_fts(place_fts) VALUES ('rebuild')")
        places.execute("INSERT INTO place_fts(place_fts,rank) VALUES ('integrity-check',1)")
        places.commit()
        national.commit()
    totals = {k: sum(c[k] for c in counts.values()) for k in candidates}
    return {'counties': counts, 'totals': totals, 'candidates': candidates, 'unmatched': unmatched,
            'polygons': len(pieces), 'island_changes': rows.island_changes}


def encoded(value):
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + '\n').encode('utf-8')


def map_info(data, coverage):
    sizes = {name: (data / name).stat().st_size for name in DBS}
    return {**META, 'name': 'HR', 'country': 'HR', 'pilot': True,
            'sources': {'osm': PBF, 'adm1': ADM1}, 'files': sizes, 'bytes': sum(sizes.values()),
            'sha256': {name: sha256(data / name) for name in DBS},
            'counts': coverage['totals'], 'coverage_sha256': hashlib.sha256(encoded(coverage)).hexdigest()}


def receipt(bundle, info, coverage):
    archive = bundle / ARCHIVE
    return {**info, 'coverage': coverage, 'archive': {
        'name': ARCHIVE, 'bytes': archive.stat().st_size, 'sha256': sha256(archive),
        'installed_bytes': info['bytes'] + (bundle / 'data/map-set.json').stat().st_size}}


def package(bundle, coverage):
    data = bundle / 'data'
    info = map_info(data, coverage)
    with (data / 'map-set.json').open('xb') as f:
        f.write(encoded(info))
    # Local round trip only. A partial database must never appear in the Setup picker.
    with zipfile.ZipFile(bundle / ARCHIVE, 'x') as z:
        for name in MEMBERS:
            entry = zipfile.ZipInfo(name, (2026, 12, 27, 0, 0, 0))
            z.writestr(entry, (data / name).read_bytes(), compress_type=zipfile.ZIP_DEFLATED)
    result = receipt(bundle, info, coverage)
    with (bundle / 'receipt.json').open('xb') as f:
        f.write(encoded(result))
    return result


def validate(bundle, result):
    data = bundle / 'data'
    coverage = result['coverage']
    if install.check_map(data) != map_info(data, coverage):
        raise ValueError('Incorrect HR map receipt')
    for name, table, key in zip(DBS, ('place', 'poi'), ('places', 'poi')):
        with closing(sqlite3.connect((data / name).resolve().as_uri() + '?mode=ro', uri=True)) as db:
            count = db.execute(f'SELECT count(*) FROM {table}').fetchone()[0]
            if (not count or count != coverage['totals'][key]
                    or count != sum(coverage['counties'][code][key] for code in CODES)
                    or db.execute('PRAGMA integrity_check').fetchall() != [('ok',)]
                    or dict(db.execute('SELECT key,value FROM build_meta')) != META):
                raise ValueError(f'Invalid {name}')
            if table == 'place':
                if not db.execute("SELECT 1 FROM place_fts WHERE place_fts MATCH 'Croatia' LIMIT 1").fetchone():
                    raise ValueError('Missing place index')
            elif db.execute('SELECT 1 FROM feat_idx JOIN feat USING(id) LIMIT 1').fetchone():
                raise ValueError('Unexpected basemap features')
    archive = bundle / ARCHIVE
    total = result['archive']['installed_bytes']
    if install.check_zip(archive, total, install.map_member)[1] != total:
        raise ValueError('Incorrect ZIP size')
    with zipfile.ZipFile(archive) as z:
        if z.namelist() != list(MEMBERS) or any(z.read(n) != (data / n).read_bytes() for n in MEMBERS):
            raise ValueError('Incorrect ZIP contents')


DIRECTORIES = {'data', 'data/derived', 'data/derived/geo'}
FILES = {'receipt.json', ARCHIVE, *('data/' + name for name in MEMBERS)}


def check_tree(bundle, *, partial=False):
    """Reject links (including Windows junctions), unreadable trees and personal files."""
    def fail(error):
        raise error

    def check(path, directory):
        s = path.lstat()
        if (getattr(s, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
                or not (stat.S_ISDIR(s.st_mode) if directory else stat.S_ISREG(s.st_mode) and s.st_nlink == 1)):
            raise ValueError(f'Unexpected file or link in {bundle.name}: {path.name}')

    check(bundle, True)
    seen = set()
    for root, dirs, files in os.walk(bundle, onerror=fail, followlinks=False):
        for name in dirs + files:
            path = Path(root) / name
            rel = path.relative_to(bundle).as_posix()
            if rel not in (DIRECTORIES if name in dirs else FILES):
                raise ValueError(f'Unexpected path in {bundle.name}: {rel}')
            check(path, name in dirs)
            seen.add(rel)
    if not partial and seen != DIRECTORIES | FILES:
        raise ValueError(f'Incomplete {bundle.name}, inspect before rebuilding')


def preview(bundle):
    if not os.path.lexists(bundle):
        return None
    check_tree(bundle)
    raw = (bundle / 'receipt.json').read_bytes()
    coverage = json.loads(raw)['coverage']
    data = bundle / 'data'
    info = map_info(data, coverage)
    if (data / 'map-set.json').read_bytes() != encoded(info) or raw != encoded(receipt(bundle, info, coverage)):
        raise ValueError(f'Modified preview in {bundle.name}, leaving it intact')
    return raw


def preflight(live, old):
    if os.path.lexists(old):
        if not os.path.lexists(live):
            raise ValueError('No live build. Inspect and restore build.old/ to build/ before rebuilding.')
        raise ValueError('Inspect build.old/ and the live build/ before clearing the backup and rebuilding.')
    return preview(live)


def ascii_text(value):
    return str(value).encode('ascii', 'backslashreplace').decode('ascii')


def build(out, pbf, boundary):
    live, stage, old = (out / name for name in ('build', 'build.new', 'build.old'))
    previous = preflight(live, old)
    if os.path.lexists(stage):
        raise ValueError('Inspect existing build.new/ before rebuilding')
    verify_source(pbf, PBF)
    verify_source(boundary, ADM1)
    stage.mkdir(parents=True)
    try:
        coverage = databases(stage / 'data', pbf, boundary)
        result = package(stage, coverage)
        validate(stage, result)
        if preview(stage) != encoded(result):
            raise ValueError('Staged receipt changed')
        if preflight(live, old) != previous:
            raise ValueError('The live preview changed during the build')
        try:
            if previous is not None:
                live.rename(old)
            stage.rename(live)
        except BaseException:
            if previous is not None and not os.path.lexists(live) and os.path.lexists(old):
                old.rename(live)
            raise
    except FileExistsError:
        # A colliding file may belong to somebody else, even under a familiar name.
        raise
    except BaseException:
        # Never clear a pre-existing staging directory or unrecognised contents.
        if os.path.lexists(stage):
            check_tree(stage, partial=True)
            shutil.rmtree(stage)
        raise
    if previous is not None:
        try:
            if preview(old) != previous:
                raise ValueError('Backup changed during publication')
            shutil.rmtree(old)
        except (OSError, ValueError, KeyError, TypeError) as error:
            result.update(retained_old=True, cleanup_error=str(error))
            print('WARNING: New build is live. Inspect build.old/ before rebuilding.',
                  'retained_old=true cleanup_error=' + ascii_text(error), file=sys.stderr)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--pbf', type=Path, required=True)
    parser.add_argument('--boundary', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True, help='Dedicated parent of build/')
    args = parser.parse_args()
    try:
        result = build(args.out, args.pbf, args.boundary)
    except (OSError, ValueError, KeyError, TypeError, ImportError, RuntimeError,
            sqlite3.Error, zipfile.BadZipFile, install.Refused) as error:
        parser.exit(1, 'Croatia pilot: ' + ascii_text(error) + '\n')
    print('HR places', result['counts']['places'], 'poi', result['counts']['poi'],
          'unmatched', len(result['coverage']['unmatched']), 'receipt', ascii_text(args.out / 'build/receipt.json'))


if __name__ == '__main__':
    main()
