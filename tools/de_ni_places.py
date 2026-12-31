"""Offline place index and source-to-map checks for the DE-NI builder."""
from collections import Counter
from contextlib import closing
from itertools import zip_longest
import math
import sqlite3
import struct

try:
    from . import build_map
except ImportError:
    import build_map

# Geofabrik free point and area layers, not the full OSM tag database.
POI_LAYERS = tuple(f'gis_osm_{kind}{suffix}_free'
                   for kind in ('pois', 'pofw', 'natural', 'traffic', 'transport')
                   for suffix in ('', '_a'))
PLACE_LAYERS = ('gis_osm_places_free', 'gis_osm_places_a_free')
MAP_POI_LAYERS = ('gis_osm_pois_free', 'gis_osm_pois_a_free',
                  'gis_osm_natural_free', 'gis_osm_natural_a_free')


def geometry(blob, label):
    """Reject unreadable, empty or invalid WGS84 geometry instead of dropping it."""
    try:
        parts = build_map.gpkg_parts(blob)
        if not parts or any(not p or len(p) % 2 for p in parts):
            raise ValueError('empty geometry')
        for part in parts:
            for x, y in zip(part[::2], part[1::2]):
                if not (math.isfinite(x) and math.isfinite(y) and -180 <= x <= 180 and -90 <= y <= 90):
                    raise ValueError('invalid WGS84 coordinate')
        return parts
    except (TypeError, ValueError, IndexError, KeyError, OverflowError, struct.error) as exc:
        raise ValueError(f'Invalid geometry in {label}') from exc


def verify_map(src, dst):
    """Compare each road's stored class, label and packed geometry, plus map POI counts by class.

    This checks the existing converter, not the completeness of the source itself.
    The converter reads the road table in its scan order and assigns sequential IDs.
    """
    source = src.execute('SELECT geom,fclass,name,ref FROM gis_osm_roads_free')
    output = dst.execute("SELECT geom,cls,name,minz FROM feat WHERE layer='road' ORDER BY id")
    sentinel = object()
    for i, (row, mapped) in enumerate(zip_longest(source, output, fillvalue=sentinel), 1):
        if row is sentinel or mapped is sentinel:
            raise ValueError('Road count mismatch during feature audit')
        blob, cls, name, ref = row
        expected = (build_map.pack(geometry(blob, f'road {i}')), cls, name or ref,
                    build_map.ROAD_Z.get(cls, 15))
        if mapped != expected:
            raise ValueError(f'Road feature mismatch at source row {i}')
    expected_pois = Counter()
    for table in MAP_POI_LAYERS:
        for blob, cls in src.execute(f'SELECT geom,fclass FROM {table}'):
            if cls in build_map.POI_KEEP and (table != 'gis_osm_natural_free' or cls == 'spring'):
                geometry(blob, table)
                expected_pois[cls] += 1
    actual_pois = dict(dst.execute('SELECT cls,count(*) FROM poi GROUP BY cls'))
    if dict(expected_pois) != actual_pois:
        raise ValueError('Map POI counts differ from source by class')
    return actual_pois


def build_places(src, path):
    """Index named road segments and all free POI layers, including unnamed records.

    Points use their original position; areas use the map converter's bounding-box
    centre, which is not an entrance. Preserve separate source features, even if
    a point and area represent the same site. No invented names or POI classes.
    """
    tables = {r[0] for r in src.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    missing = set(POI_LAYERS + PLACE_LAYERS) - tables
    if missing:
        raise ValueError('Missing source layers: ' + ', '.join(sorted(missing)))
    counts = {}
    with closing(sqlite3.connect(path)) as db:
        db.executescript('''CREATE TABLE place(id INTEGER PRIMARY KEY, name TEXT, kind TEXT, detail TEXT,
          lat REAL, lon REAL, rank INTEGER, source TEXT);
          CREATE VIRTUAL TABLE place_fts USING fts5(name, detail, content='place', content_rowid='id', tokenize='unicode61');''')
        for table in POI_LAYERS + PLACE_LAYERS:
            count = 0
            for blob, cls, name in src.execute(f'SELECT geom,fclass,name FROM {table}'):
                if not cls:
                    raise ValueError(f'Missing feature class in {table}')
                parts = geometry(blob, table)
                west, east, south, north = build_map.bbox(parts)
                kind = cls.replace('_', ' ')
                named = bool(name and name.strip())
                label = name if named else f'Unnamed {kind}'
                area = '_a_free' in table
                detail = f'{kind} · OpenStreetMap' + (' · approximate area centre' if area else '')
                rank = 1 if table in PLACE_LAYERS and named else 4 if named else 5
                db.execute('INSERT INTO place(name,kind,detail,lat,lon,rank,source) VALUES (?,?,?,?,?,?,?)',
                           (label, kind, detail, (south + north) / 2, (west + east) / 2, rank, 'OpenStreetMap'))
                count += 1
            counts[table] = count
            expected = src.execute(f'SELECT count(*) FROM {table}').fetchone()[0]
            if count != expected:
                raise ValueError(f'Place count mismatch in {table}')
        # Keep each named segment independently; same-named streets in different
        # municipalities must not be collapsed. A vertex is on the source road.
        count = 0
        for blob, name in src.execute("SELECT geom,name FROM gis_osm_roads_free WHERE name IS NOT NULL AND trim(name)<>''"):
            part = max(geometry(blob, 'named road'), key=len)
            offset = 2 * (len(part) // 4)
            lon, lat = part[offset:offset + 2]
            db.execute('INSERT INTO place(name,kind,detail,lat,lon,rank,source) VALUES (?,?,?,?,?,?,?)',
                       (name, 'street', 'street segment · OpenStreetMap', lat, lon, 3, 'OpenStreetMap'))
            count += 1
        counts['named_road_segments'] = count
        db.execute("INSERT INTO place_fts(place_fts) VALUES ('rebuild')")
        db.execute("INSERT INTO place_fts(place_fts,rank) VALUES ('integrity-check',1)")
        if db.execute('SELECT count(*) FROM place').fetchone()[0] != sum(counts.values()):
            raise ValueError('Place index count mismatch')
        if db.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
            raise ValueError('Place database integrity check failed')
        db.commit()
    return counts
