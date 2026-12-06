"""Inspect an unpacked Lastbook map and optionally check known places and pins."""

import argparse
from contextlib import closing
import json
import math
from pathlib import Path
import re
import sqlite3
import sys


NATIONAL = 'derived/geo/national.sqlite'
PLACES = 'derived/geo/places.sqlite'
STATUS = 'derived/geo/national-status.json'
MAP_FILES = {
    'map-set.json', STATUS, 'derived/geo/socal-cells.json',
    'library-data/geography/resources/atlas.sqlite',
}
MAP_SQLITE = re.compile(r'derived/geo/[A-Za-z0-9._-]+\.sqlite')
EARTH_RADIUS_M = 6_371_008.8


def read_object(path):
    value = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(value, dict):
        raise ValueError(f'{path} must contain a JSON object')
    return value


def coordinates(values):
    lat, lon = values['lat'], values['lon']
    if (type(lat) not in (int, float) or type(lon) not in (int, float)
            or not (-90 <= lat <= 90 and -180 <= lon <= 180)):
        raise ValueError('lat and lon must be valid latitude and longitude in degrees')
    return lat, lon


def check_bounds(value):
    if value is None:
        return None
    if not isinstance(value, list) or len(value) != 4:
        raise ValueError('bounds must be west, south, east, north')
    west, south, east, north = value
    coordinates({'lat': south, 'lon': west})
    coordinates({'lat': north, 'lon': east})
    if west >= east or south >= north:
        raise ValueError('bounds must have positive width and height')
    return value


def check_map_files(root, doc, errors):
    files = doc.get('files')
    if not isinstance(files, dict):
        raise ValueError('map-set.json must have a files object')
    for rel in sorted({NATIONAL, PLACES} - files.keys()):
        errors.append(f'map-set.json does not register {rel}')

    usable = {}
    for rel, size in files.items():
        if rel not in MAP_FILES and not MAP_SQLITE.fullmatch(rel):
            errors.append(f'path is outside the Lastbook map file contract: {rel!r}')
            continue
        if type(size) is not int or size < 0:
            errors.append(f'{rel}: expected size must be a nonnegative integer')
            continue
        path = root / rel
        if not path.resolve().is_relative_to(root) or not path.is_file():
            errors.append(f'{rel}: missing or outside the map folder')
        elif path.stat().st_size != size:
            errors.append(f'{rel}: size {path.stat().st_size} differs from recorded size {size}')
        else:
            usable[rel] = path
    return usable


def reader(path):
    return closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True))


def counts(db, table, column):
    return dict(db.execute(f'SELECT {column}, COUNT(*) FROM {table} GROUP BY {column}'))


def count_positions(db, table, bounds):
    valid = ("typeof(lon) IN ('integer','real') AND typeof(lat) IN ('integer','real') "
             'AND lon BETWEEN -180 AND 180 AND lat BETWEEN -90 AND 90')
    invalid = db.execute(f'SELECT COUNT(*) FROM {table} WHERE NOT ({valid})').fetchone()[0]
    outside = None
    if bounds is not None:
        west, south, east, north = bounds
        outside = db.execute(
            f'SELECT COUNT(*) FROM {table} WHERE ({valid}) '
            'AND NOT (lon BETWEEN ? AND ? AND lat BETWEEN ? AND ?)',
            (west, east, south, north),
        ).fetchone()[0]
    return {'invalid': invalid, 'outside_declared_bounds': outside}


def distance_m(lat, lon, other_lat, other_lon):
    lat, lon, other_lat, other_lon = map(math.radians, (lat, lon, other_lat, other_lon))
    arc = (math.sin((other_lat - lat) / 2) ** 2
           + math.cos(lat) * math.cos(other_lat) * math.sin((other_lon - lon) / 2) ** 2)
    return 2 * EARTH_RADIUS_M * math.asin(math.sqrt(min(1, arc)))


def fixture_radius(fixture):
    radius = fixture['radius_m']
    if type(radius) not in (float, int) or not math.isfinite(radius) or radius < 0:
        raise ValueError('radius_m must be a finite nonnegative number')
    return radius


def check_points(db, fixtures):
    for point in fixtures:
        lat, lon = coordinates(point)
        radius = fixture_radius(point)
        expected, label = point.get('present', True), point.get('name')
        count = point.get('count')
        if type(expected) is not bool:
            raise ValueError('present must be true or false')
        if 'count' in point and (type(count) is not int or count < 0 or 'present' in point):
            raise ValueError('count must be a nonnegative integer and cannot be combined with present')
        rows = db.execute(
            'SELECT name, lat, lon FROM poi WHERE cls = ? AND lat BETWEEN -90 AND 90 '
            'AND lon BETWEEN -180 AND 180', (point['class'],),
        )
        distances = [distance_m(lat, lon, y, x) for name, y, x in rows if label is None or label == name]
        nearest = min(distances, default=None)
        matches = sum(distance <= radius for distance in distances)
        result = {'id': point['id'], 'kind': 'point', 'class': point['class'], 'nearest_m': nearest,
                  'radius_m': radius, 'matches': matches}
        if count is None:
            result.update({'present': expected, 'pass': bool(matches) == expected})
        else:
            result.update({'expected_count': count, 'pass': matches == count})
        yield result


def check_places(db, fixtures):
    for place in fixtures:
        rows = db.execute(
            'SELECT p.kind, p.lat, p.lon FROM place_fts JOIN place p ON p.id=place_fts.rowid '
            'WHERE place_fts MATCH ? AND p.name = ?', (place['query'], place['name']),
        ).fetchall()
        kinds = place.get('kinds')
        if kinds is not None and (not isinstance(kinds, list) or not kinds):
            raise ValueError('place kinds must be a nonempty array')
        matches = [(kind, lat, lon) for kind, lat, lon in rows if kinds is None or kind in kinds]
        result = {'id': place['id'], 'kind': 'place', 'pass': bool(matches),
                  'query': place['query'], 'name': place['name']}
        if place.keys() & {'lat', 'lon', 'radius_m'}:
            lat, lon = coordinates(place)
            radius = fixture_radius(place)
            nearby = [(distance_m(lat, lon, y, x), kind, y, x) for kind, y, x in matches
                      if type(y) in (int, float) and type(x) in (int, float)
                      and -90 <= y <= 90 and -180 <= x <= 180]
            result.update({'pass': False, 'radius_m': radius, 'nearest_m': None})
            if nearby:
                distance, kind, y, x = min(nearby, key=lambda row: row[0])
                result.update({'pass': distance <= radius, 'nearest_m': distance,
                               'matched_kind': kind, 'matched_lat': y, 'matched_lon': x})
        yield result


def check_feature_bounds(db, fixtures):
    for feature in fixtures:
        west, south, east, north = check_bounds(feature['bounds'])
        names = feature.get('names')
        if names is not None and (not isinstance(names, list) or not names):
            raise ValueError('feature names must be a nonempty array')
        rows = db.execute(
            'SELECT f.name FROM feat_idx i CROSS JOIN feat f ON f.id=i.id '
            'WHERE i.minx<=? AND i.maxx>=? AND i.miny<=? AND i.maxy>=? AND f.layer=?',
            (east, west, north, south, feature['layer']),
        )
        matches = sum(1 for (name,) in rows if names is None or name in names)
        yield {'id': feature['id'], 'kind': 'feature_bounds', 'layer': feature['layer'],
               'matches': matches, 'pass': matches > 0}


def verify_pack(root, fixtures=None):
    root = root.resolve()
    fixtures = {} if fixtures is None else fixtures
    errors = []
    report = {'name': None, 'checks': [], 'errors': errors}
    try:
        categories = {'feature_layers', 'feature_bounds', 'point_classes', 'points', 'places'}
        unexpected = fixtures.keys() - categories - {'name', 'metadata', 'national_state'}
        if unexpected:
            raise ValueError(f'unrecognized expectations: {", ".join(sorted(unexpected))}')
        for field in fixtures.keys() & categories:
            if not isinstance(fixtures[field], list):
                raise ValueError(f'expectations {field} must be an array')
        expected_meta = fixtures.get('metadata', {})
        if not isinstance(expected_meta, dict):
            raise ValueError('expectations metadata must be an object')
        manifest = root / 'map-set.json'
        if not manifest.resolve().is_relative_to(root):
            raise ValueError('map-set.json is outside the map folder')
        doc = read_object(manifest)
        report['name'] = name = doc.get('name')
        if not isinstance(name, str) or not name:
            errors.append('map-set.json must name the map')
        if 'name' in fixtures and name != fixtures['name']:
            errors.append(f'expected map {fixtures["name"]!r}, found {name!r}')
        bounds = check_bounds(doc.get('bounds'))
        report['bounds'] = bounds
        files = check_map_files(root, doc, errors)
        if 'bytes' in doc and len(files) == len(doc['files']) and doc['bytes'] != sum(doc['files'].values()):
            errors.append('map-set.json bytes does not match the sum of member sizes')
    except (OSError, ValueError) as exc:
        errors.append(str(exc))
        return report

    for rel, path in sorted(files.items()):
        if not rel.endswith('.sqlite'):
            continue
        try:
            with reader(path) as db:
                if db.execute('PRAGMA quick_check').fetchall() != [('ok',)]:
                    errors.append(f'{rel}: SQLite quick_check failed')
                    continue
                if rel == NATIONAL:
                    db.execute('SELECT id, layer, cls, name, minz, geom FROM feat LIMIT 0')
                    db.execute('SELECT id, minx, maxx, miny, maxy, minz, maxz FROM feat_idx LIMIT 0')
                    meta = dict(db.execute('SELECT key, value FROM meta'))
                    report['metadata'] = meta
                    for key, expected in expected_meta.items():
                        if meta.get(key) != expected:
                            errors.append(f'national.sqlite meta.{key}: expected {expected!r}, found {meta.get(key)!r}')
                    if bounds is None and 'bounds' in meta:
                        value = meta['bounds']
                        if not isinstance(value, str):
                            raise ValueError('meta.bounds must be comma-separated coordinates')
                        bounds = check_bounds([float(part) for part in value.split(',')])
                        report['bounds'] = bounds
                    db.execute('SELECT id, cls, name, lon, lat FROM poi LIMIT 0')
                    report['feature_layers'] = counts(db, 'feat', 'layer')
                    if STATUS in files:
                        status = read_object(files[STATUS])
                        report['national_status'] = status
                        if status.get('state') == 'complete' and status.get('features') != sum(report['feature_layers'].values()):
                            errors.append(f'{STATUS}: complete status feature count differs from national.sqlite')
                        if 'status' in meta and json.loads(meta['status']) != status:
                            errors.append(f'{STATUS}: status differs from national.sqlite meta.status')
                    report['point_classes'] = counts(db, 'poi', 'cls')
                    report['point_positions'] = count_positions(db, 'poi', bounds)
                    report['checks'].extend(check_points(db, fixtures.get('points', [])))
                    report['checks'].extend(check_feature_bounds(db, fixtures.get('feature_bounds', [])))
                elif rel == PLACES:
                    db.execute('SELECT id, name, kind, detail, lat, lon, rank, source FROM place LIMIT 0')
                    db.execute('SELECT rowid FROM place_fts LIMIT 0')
                    report['place_count'] = db.execute('SELECT COUNT(*) FROM place').fetchone()[0]
                    report['place_positions'] = count_positions(db, 'place', bounds)
                    report['checks'].extend(check_places(db, fixtures.get('places', [])))
        except (OSError, sqlite3.Error, KeyError, TypeError, ValueError) as exc:
            errors.append(f'{rel}: {exc}')

    for field in ('point_positions', 'place_positions'):
        invalid = report.get(field, {}).get('invalid', 0)
        if invalid:
            errors.append(f'{field}: {invalid} invalid coordinates')
    for field in ('feature_layers', 'point_classes'):
        for required in fixtures.get(field, []):
            if required not in report.get(field, {}):
                errors.append(f'{field}: missing {required!r}')
    if 'national_state' in fixtures:
        state = report.get('national_status', {}).get('state')
        expected_state = fixtures['national_state']
        if state != expected_state:
            errors.append(f'{STATUS}: expected state {expected_state!r}, found {state!r}')
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('map_dir', type=Path, help='unpacked map folder containing map-set.json')
    parser.add_argument('--expectations', type=Path, help='JSON with independent spot-check expectations')
    args = parser.parse_args()
    try:
        expectations = read_object(args.expectations) if args.expectations else None
        report = verify_pack(args.map_dir, expectations)
    except (OSError, TypeError, ValueError) as exc:
        report = {'checks': [], 'errors': [str(exc)]}
    report['pass'] = not report['errors'] and all(check['pass'] for check in report['checks'])
    print(json.dumps(report, indent=2))
    return 0 if report['pass'] else 1


if __name__ == '__main__':
    sys.exit(main())
