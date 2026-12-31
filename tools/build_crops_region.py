#!/usr/bin/env python3
"""Build a regional crops.sqlite from WGS84 perennial crop polygons.

  python tools/build_crops_region.py --pbf lu.osm.pbf --region Luxembourg --country LU --out crops.sqlite
  python -S tools/build_crops_region.py --osm-geojson orchards.json --year 2025 --out crops.sqlite
  python -S tools/build_crops_region.py --geojson clc.json --preset corine --out crops.sqlite
  python -S tools/build_crops_region.py --gpkg fields.gpkg --layer parcels --mapping crops.json --out crops.sqlite

For a national register use a UTF-8 mapping like
  {"code_field":"USE", "source":"Parcel register", "attribution":"Survey office",
   "licence":"CC BY 4.0", "year":2024,
   "codes":{"V":{"crop":"Grapes","kind":"vineyard"}, "A":{"crop":"Apples","kind":"orchard"}}}
Only listed codes contribute. Supply a snapshot year for undated exports (otherwise
the input file's UTC modification year is used). Reproject to EPSG:4326 first.
The bbox selects intersecting polygon envelopes, without cutting parcels at the border.

OSM and register readers feed the same polygon accumulator. A companion reader for
rasters such as AAFC or MapBiomas could supply cell areas and z13 classes directly
to write_cells and write_tiles, keeping raster and CRS libraries out of this tool.
"""
import argparse
from collections import defaultdict
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import re
import sqlite3
import stat
import struct
import tempfile
import zlib


# Same names and colours as web/map.js, in increasing CDL code order so ties
# in the tile pyramid resolve exactly as in tools/build_crops.py.
RGB = {
    'Caneberries': (150, 30, 90), 'Cherries': (190, 30, 60), 'Peaches': (240, 140, 90),
    'Apples': (200, 40, 40), 'Grapes': (120, 50, 150), 'Other tree crops': (90, 150, 70),
    'Citrus': (250, 160, 20), 'Pecans': (135, 90, 45), 'Almonds': (150, 100, 50),
    'Walnuts': (120, 80, 40), 'Pears': (170, 190, 60), 'Pistachios': (140, 160, 60),
    'Asparagus': (90, 160, 90), 'Prunes': (110, 50, 120), 'Olives': (110, 120, 50),
    'Oranges': (255, 140, 0), 'Avocados': (70, 120, 40), 'Pomegranates': (180, 30, 50),
    'Nectarines': (240, 120, 70), 'Plums': (130, 40, 110), 'Apricots': (245, 160, 50),
    'Blueberries': (60, 70, 180), 'Cranberries': (170, 20, 50),
}
KIND = dict.fromkeys(RGB, 'orchard')
KIND.update(Grapes='vineyard', Blueberries='berries', Cranberries='berries',
            Caneberries='berries', Asparagus='perennial_veg')
CLASS = {crop: i for i, crop in enumerate(RGB, 1)}
PALETTE = [bytes(4)] + [bytes((*rgb, 190)) for rgb in RGB.values()]
STEP = .0055
ACRES_PER_HA = 10000 / 4046.8564224
MAXZ, MINZ = 13, 7
WORLD = 256 << MAXZ

OSM = {'source': 'OpenStreetMap', 'attribution': '\u00a9 OpenStreetMap contributors (ODbL 1.0)',
       'licence': 'ODbL 1.0'}
CORINE = {
    'code_field': 'Code_18',
    'source': 'Copernicus Land Monitoring Service \u2014 CORINE Land Cover',
    'attribution': 'European Union, Copernicus Land Monitoring Service (EEA)',
    'licence': 'CC BY 4.0', 'year': 2018,
    'codes': {'221': {'crop': 'Grapes', 'kind': 'vineyard'},
              '222': {'crop': 'Other tree crops', 'kind': 'orchard'},
              '223': {'crop': 'Olives', 'kind': 'orchard'}},
}

CORINE_YEARS = {
    prefix + suffix: year
    for year in (2018, 2012, 2006, 2000, 1990)
    for prefix in ('code_', 'code', 'clc_', 'clc')
    for suffix in (str(year), str(year)[-2:])
}


def read_mapping(path):
    data = json.loads(path.read_text(encoding='utf-8-sig'))
    for field in ('code_field', 'source', 'attribution', 'licence'):
        if not isinstance(data.get(field), str) or not data[field].strip():
            raise ValueError(f'mapping needs a non-empty {field}')
    if not isinstance(data.get('codes'), dict) or not data['codes']:
        raise ValueError('mapping needs a codes object')
    for code, entry in data['codes'].items():
        if not isinstance(entry, dict) or entry.get('crop') not in KIND or entry.get('kind') != KIND[entry['crop']]:
            raise ValueError(f'invalid crop/kind for code {code!r} in mapping')
    return data


# Match whole species names, never a substring of a generic farmland tag.
SPECIES = {crop.lower(): crop for crop in RGB}
for crop in RGB:
    if crop.endswith('ies'):
        SPECIES[crop[:-3].lower() + 'y'] = crop
    elif crop.endswith('s') and crop not in ('Asparagus', 'Citrus', 'Peaches', 'Other tree crops'):
        SPECIES[crop[:-1].lower()] = crop
SPECIES.update(peach='Peaches', vine='Grapes', vines='Grapes', grape_vines='Grapes', grapevine='Grapes',
               grapevines='Grapes', wine_grapes='Grapes', lemon='Citrus', lemons='Citrus',
               lime='Citrus', limes='Citrus', mandarin='Citrus', mandarins='Citrus')
for berry in ('raspberry', 'blackberry', 'strawberry', 'gooseberry', 'berry'):
    SPECIES[berry] = SPECIES[berry[:-1] + 'ies'] = 'Caneberries'
for fruit in ('currant', 'blackcurrant', 'redcurrant'):
    SPECIES[fruit] = SPECIES[fruit + 's'] = 'Caneberries'
for fruit in ('fruit', 'nut', 'hazelnut', 'chestnut', 'fig', 'mango', 'date', 'persimmon', 'kiwi', 'banana'):
    SPECIES[fruit] = SPECIES[fruit + 's'] = 'Other tree crops'

ANNUALS = {'wheat', 'maize', 'corn', 'rapeseed', 'canola', 'rice', 'barley', 'rye', 'oats', 'soy', 'soybeans',
           'sunflower', 'sunflowers', 'potatoes', 'sugar_beet', 'cotton', 'cereals', 'vegetables'}
NON_FOOD = {
    'christmas', 'christmas_tree', 'christmas_trees',
    'rubber', 'hevea', 'latex',
    'timber', 'wood', 'lumber', 'pulpwood', 'firewood', 'forestry', 'logging', 'cork', 'cork_oak', 'cork_oaks', 'resin',
    'teak', 'teaks', 'eucalyptus', 'poplar', 'poplars', 'willow', 'willows', 'paulownia', 'bamboo', 'bamboos',
    'pine', 'pines', 'spruce', 'spruces', 'fir', 'firs', 'larch', 'larches', 'birch', 'birches',
    'oak', 'oaks', 'beech', 'beeches', 'cedar', 'cedars', 'cypress', 'cypresses', 'mahogany', 'acacia', 'acacias',
    'ornamental', 'ornamentals', 'nursery', 'flower', 'flowers', 'rose', 'roses', 'tulip', 'tulips', 'lavender',
    'tobacco', 'hemp', 'flax', 'jute', 'sisal', 'indigo',
    'turf', 'sod', 'grass', 'hay', 'silage', 'fodder', 'forage', 'alfalfa', 'clover',
}


def osm_crop(tags):
    land = tags.get('landuse')
    if land not in ('orchard', 'vineyard', 'farmland'):
        return None
    crop = None
    for key in ('trees', 'crop', 'produce', 'plant'):
        for value in str(tags.get(key) or '').lower().split(';'):
            token = value.strip().replace(' ', '_').replace('-', '_')
            species = re.sub(r'_(trees?|plants?|bushes|bush)$', '', token)
            if species in ANNUALS or token in NON_FOOD or species in NON_FOOD:
                return None
            crop = crop or SPECIES.get(species)
    if crop or tags.get('crop'):
        return crop
    return {'vineyard': 'Grapes', 'orchard': 'Other tree crops'}.get(land)


def read_pbf(path, add):
    try:
        import osmium
    except ImportError as exc:
        raise ValueError('--pbf requires the optional osmium package') from exc

    def points(ring):
        return [(n.lon, n.lat) for n in ring]

    class Extract(osmium.SimpleHandler):
        def area(self, area):
            crop = osm_crop(area.tags)
            if crop:
                for outer in area.outer_rings():
                    add(crop, [points(outer)] + [points(hole) for hole in area.inner_rings(outer)])

    with osmium.io.Reader(str(path), osmium.osm.NOTHING) as reader:
        snapshot = reader.header().get('osmosis_replication_timestamp')
    Extract().apply_file(str(path), locations=True)
    return snapshot


def code_column(columns, mapping):
    """Match exported field names case-insensitively, including common CLC aliases."""
    names = {name.casefold(): name for name in columns}
    candidates = [mapping['code_field'].casefold()]
    if mapping is CORINE:
        candidates.extend(CORINE_YEARS)
        candidates += ['clc_code', 'landcoverobservation', 'code']
    for name in candidates:
        if name in names:
            return names[name]
    raise ValueError(f"missing crop code field {mapping['code_field']!r}")


def mapped_crop(mapping, code):
    if mapping is CORINE and isinstance(code, dict):
        # INSPIRE LandCoverUnit exports carry the code in a vocabulary URI.
        href = code['LandCoverObservation']['class']['href']
        code = href.rstrip('/').rsplit('/', 1)[-1]
    if isinstance(code, float) and code.is_integer():
        code = int(code)
    return mapping['codes'].get(str(code).strip(), {}).get('crop')


def check_crs(obj):
    if obj.get('crs') is not None:
        props = obj['crs'].get('properties', {})
        name = str(props.get('name', props.get('code', ''))).upper()
        if not (name == '4326' or re.fullmatch(r'(?:.*[:/])?CRS84|.*EPSG[:/](?:[\d.]*[:/])?4326', name)):
            raise ValueError(f'{name!r} is not WGS84 (EPSG:4326 or CRS84)')


def read_geojson(path, mapping, add):
    doc = json.loads(path.read_text(encoding='utf-8-sig'))
    check_crs(doc)
    if doc.get('type') == 'FeatureCollection':
        features = doc['features']
    elif doc.get('type') == 'Feature':
        features = [doc]
    else:
        raise ValueError('expected a GeoJSON Feature or FeatureCollection')
    field = None
    for feature in features:
        check_crs(feature)
        geom = feature.get('geometry')
        if not geom or geom['type'] not in ('Polygon', 'MultiPolygon'):
            continue
        check_crs(geom)
        props = feature.get('properties') or {}
        if mapping is OSM:
            crop = osm_crop(props.get('tags') or props)
        else:
            if field not in props:
                field = code_column(props, mapping)
            crop = mapped_crop(mapping, props[field])
        coords = geom['coordinates']
        for rings in ([coords] if geom['type'] == 'Polygon' else coords):
            add(crop, rings)
    return field


def gpkg_polygons(blob):
    """Read the GeoPackageBinary header, then ISO WKB. Each child has its own byte order."""
    if len(blob) < 8 or blob[:3] != b'GP\x00':
        raise ValueError('invalid GeoPackage geometry header')
    flags = blob[3]
    envelope = (flags >> 1) & 7
    if flags & 0xe0 or envelope > 4:
        raise ValueError('unsupported GeoPackage geometry flags')
    if struct.unpack_from('<i' if flags & 1 else '>i', blob, 4)[0] != 4326:
        raise ValueError('GeoPackage geometry must use WGS84 (EPSG:4326)')
    if flags & 16:  # empty geometry
        return
    offset = 8 + (0, 32, 48, 48, 64)[envelope]

    def read(fmt):
        nonlocal offset
        values = struct.unpack_from(fmt, blob, offset)
        offset += struct.calcsize(fmt)
        return values

    def geometry(child=False):
        order, = read('B')
        if order not in (0, 1):
            raise ValueError('invalid WKB byte order')
        endian = '<' if order else '>'
        kind, count = read(endian + 'II')
        dimension, base = divmod(kind, 1000)
        if dimension > 3 or base not in (3, 6) or (child and base != 3):
            raise ValueError('expected WKB Polygon or MultiPolygon')
        if base == 6:
            for _ in range(count):
                yield from geometry(child=True)
        else:
            fmt = endian + 'd' * (2, 3, 3, 4)[dimension]  # XY, XYZ, XYM, XYZM
            rings = []
            for _ in range(count):
                size, = read(endian + 'I')
                rings.append([read(fmt)[:2] for _ in range(size)])
            yield rings

    yield from geometry()
    if offset != len(blob):
        raise ValueError('unexpected trailing bytes in GeoPackage geometry')


def read_gpkg(path, layer, mapping, add):
    def quoted(name):
        return '"' + name.replace('"', '""') + '"'

    with closing(sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True)) as db:
        row = db.execute('SELECT column_name,srs_id FROM gpkg_geometry_columns WHERE table_name=?',
                         (layer,)).fetchone()
        if not row:
            raise ValueError(f'no GeoPackage geometry column for layer {layer!r}')
        geom, srs = row
        if srs != 4326:
            raise ValueError(f'GeoPackage layer must use WGS84 (EPSG:4326), got SRS {srs}')
        columns = [r[1] for r in db.execute(f'PRAGMA table_info({quoted(layer)})')]
        if geom not in columns:
            raise ValueError('missing GeoPackage geometry column')
        field = code_column(columns, mapping)
        sql = f'SELECT {quoted(field)}, {quoted(geom)} FROM {quoted(layer)}'
        for code, blob in db.execute(sql):
            if blob is not None:
                crop = mapped_crop(mapping, code)
                for rings in gpkg_polygons(blob):
                    add(crop, rings)
    return field


# Geometry. Rings are closed, exterior first. Winding is immaterial.
def validate(rings):
    result = []
    for ring in rings:
        points = []
        for point in ring:
            x, y = point[:2]
            if not (-180 <= x <= 180 and -90 <= y <= 90):
                raise ValueError('expected WGS84 longitude [-180,180] and latitude [-90,90]; '
                                 'reproject projected coordinates to EPSG:4326 first')
            points.append((x, y))
        if len(points) < 4 or points[0] != points[-1]:
            raise ValueError('expected a closed polygon ring with at least four coordinates')
        result.append(points)
    return result


def bounds(ring):
    xs, ys = zip(*ring)
    return min(xs), min(ys), max(xs), max(ys)


def area_center(rings):
    """Hectares on a sphere and a local area centroid. Work near zero for tiny parcels.

    Integrate sin(latitude) d(longitude) along each straight lon/lat segment.
    The mean sine along an edge is sin(midpoint) * sinc(half its latitude change).
    """
    total = lon = lat = 0.0
    for i, ring in enumerate(rings):
        if not ring:
            continue
        x0, y0 = ring[0]
        base = math.sin(math.radians(y0))
        integral = cross_sum = cx = cy = 0.0
        for (x, y), (u, v) in zip(ring, ring[1:]):
            half = math.radians(v - y) / 2
            mean = math.sin(math.radians((y + v) / 2)) * (math.sin(half) / half if half else 1)
            integral += (x - u) * (mean - base)
            cross = (x - x0) * (v - y0) - (u - x0) * (y - y0)
            cross_sum += cross
            cx += (x + u - 2 * x0) * cross
            cy += (y + v - 2 * y0) * cross
        if cross_sum:
            ha = abs(math.radians(integral)) * 6371008.8 ** 2 / 10000
            if i:
                ha = -ha
            total += ha
            lon += ha * (x0 + cx / (3 * cross_sum))
            lat += ha * (y0 + cy / (3 * cross_sum))
    return (total, lon / total, lat / total) if total > 1e-10 else (0, 0, 0)


def clip(ring, axis, bound, lower):
    """Sutherland-Hodgman clipping against one edge of a cell."""
    out = []
    for a, b in zip(ring, ring[1:]):
        inside_a = a[axis] >= bound if lower else a[axis] <= bound
        inside_b = b[axis] >= bound if lower else b[axis] <= bound
        if inside_a != inside_b:
            t = (bound - a[axis]) / (b[axis] - a[axis])
            other = a[1 - axis] + t * (b[1 - axis] - a[1 - axis])
            out.append((other, bound) if axis else (bound, other))
        if inside_b:
            out.append(b)
    if out and out[-1] != out[0]:
        out.append(out[0])
    return out


def strips(rings, axis, low, high):
    for i in range(math.floor(low / STEP), math.ceil(high / STEP)):
        part = [clip(clip(r, axis, i * STEP, True), axis, (i + 1) * STEP, False) for r in rings]
        if part[0]:
            yield i, part


def fragments(rings, box, whole):
    """Keep small orchards whole. Split larger parcels so every block has a local hit."""
    west, south, east, north = box
    if east - west <= STEP and north - south <= STEP:
        _, x, y = whole
        yield (math.floor(x / STEP), math.floor(y / STEP)), whole
        return
    for i, column in strips(rings, 0, west, east):
        _, bottom, _, top = bounds(column[0])
        for j, part in strips(column, 1, bottom, top):
            area = area_center(part)
            if area[0]:
                yield (i, j), area


# Tiles are sparse dictionaries of 256-byte class rows, including at z13.
def pixel(point):
    lon, lat = point
    lat = max(-85.05112878, min(85.05112878, lat))
    return (lon + 180) * WORLD / 360, (1 - math.asinh(math.tan(math.radians(lat))) / math.pi) * WORLD / 2


def rasterize(tiles, rings, code):
    """Scan pixel centres. Half-open edges count shared vertices once, even across tiles."""
    cuts = defaultdict(list)
    for ring in rings:
        points = list(map(pixel, ring))
        for (x0, y0), (x1, y1) in zip(points, points[1:]):
            if y1 < y0:
                x0, y0, x1, y1 = x1, y1, x0, y0
            for y in range(math.ceil(y0 - .5), math.ceil(y1 - .5)):
                x = x0 + (y + .5 - y0) * (x1 - x0) / (y1 - y0)
                cuts[y].append(math.ceil(x - .5))
    for y, edges in cuts.items():
        edges.sort()
        for left, right in zip(edges[::2], edges[1::2]):
            while left < right:
                tx, px = divmod(left, 256)
                n = min(right - left, 256 - px)
                tile = tiles.setdefault((tx, y // 256), {})
                row = tile.setdefault(y % 256, bytearray(256))
                row[px:px + n] = bytes([code]) * n
                left += n


EMPTY = bytes(256)


def down(tile, parent, dx, dy):
    """Insert a half-size tile into its parent quadrant. Ignore zero in the vote."""
    for y in {r // 2 for r in tile}:
        top, bottom = tile.get(2 * y, EMPTY), tile.get(2 * y + 1, EMPTY)
        row = parent.setdefault(dy + y, bytearray(256))
        for i in range(0, 256, 2):
            a, b = top[i], top[i + 1]
            c, d = bottom[i], bottom[i + 1]
            if not (a or b or c or d):
                continue
            # As in build_crops.down, the last repeated class wins a 2:2 tie.
            if d and d in (a, b, c):
                value = d
            elif c and c in (a, b):
                value = c
            elif b and a == b:
                value = b
            else:
                value = max(a, b, c, d)
            row[dx + i // 2] = value


def png_rgba(tile):
    def chunk(tag, data):
        return struct.pack('>I', len(data)) + tag + data + struct.pack('>I', zlib.crc32(tag + data))

    raw = bytearray(256 * 1025)  # filter byte 0 followed by 256 RGBA pixels
    for y, row in tile.items():
        start = y * 1025 + 1
        raw[start:start + 1024] = b''.join(map(PALETTE.__getitem__, row))
    return (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', 256, 256, 8, 6, 0, 0, 0))
            + chunk(b'IDAT', zlib.compress(raw)) + chunk(b'IEND', b''))


def write_tiles(db, level):
    count = 0
    for z in range(MAXZ, MINZ - 1, -1):
        count += len(level)
        parents = {}
        for x, y in sorted(level):
            tile = level.pop((x, y))
            db.execute('INSERT INTO tile VALUES (?,?,?,?)', (z, x, y, png_rgba(tile)))
            if z > MINZ:
                parent = parents.setdefault((x // 2, y // 2), {})
                down(tile, parent, (x % 2) * 128, (y % 2) * 128)
        level = parents
    return count


class Crops:
    def __init__(self, min_ha, bbox):
        self.min_ha = min_ha
        self.bbox = bbox
        self.cells = defaultdict(dict)
        self.tiles = {}
        self.polygons = 0

    def add(self, crop, rings):
        rings = validate(rings)  # reject projected data even before code/bbox filtering
        if not crop or not rings:
            return
        box = bounds(rings[0])
        if box[2] - box[0] > 180:
            # Unwrap across the date line, then cut at the map seam after
            # applying the size threshold to the entire parcel.
            rings = [[(x % 360, y) for x, y in ring] for ring in rings]
            if area_center(rings)[0] < self.min_ha:
                return
            east = [clip(r, 0, 180, False) for r in rings]
            west = [[(x - 360, y) for x, y in clip(r, 0, 180, True)] for r in rings]
            a = self.add_part(crop, east, 0)
            b = self.add_part(crop, west, 0)
            self.polygons += int(a or b)
        else:
            self.polygons += self.add_part(crop, rings, self.min_ha)

    def add_part(self, crop, rings, min_ha):
        if not rings[0]:
            return False
        box = bounds(rings[0])
        if self.bbox:
            w, s, e, n = self.bbox
            if box[2] < w or box[0] > e or box[3] < s or box[1] > n:
                return False
        whole = area_center(rings)
        if not whole[0] or whole[0] < min_ha:
            return False
        for key, (ha, x, y) in fragments(rings, box, whole):
            totals = self.cells[key].setdefault(crop, [0., 0., 0.])
            totals[0] += ha
            totals[1] += x * ha
            totals[2] += y * ha
        rasterize(self.tiles, rings, CLASS[crop])
        return True


def write_cells(db, cells, year, source):
    count = 0
    for (i, j), crops in sorted(cells.items()):
        crop = min(crops, key=lambda c: (-crops[c][0], CLASS[c]))
        ha, x, y = crops[crop]
        lon, lat = x / ha, y / ha
        total = math.fsum(t[0] for t in crops.values())
        if not round(total, 2):  # don't publish 0.00 ha pins for slivers along a cell edge
            continue
        count += 1
        detail = {'crop': crop, 'year': year, 'crop_ha': round(ha, 2), 'perennial_ha': round(total, 2),
                  'crop_acres': round(ha * ACRES_PER_HA, 1), 'perennial_acres': round(total * ACRES_PER_HA, 1)}
        cur = db.execute('INSERT INTO resource(source_id,kind,name,lat,lon,detail,source) VALUES (?,?,?,?,?,?,?)',
                         (f'{i}:{j}', KIND[crop], crop, lat, lon, json.dumps(detail), source))
        db.execute('INSERT INTO spatial VALUES (?,?,?,?,?)', (cur.lastrowid, lon, lon, lat, lat))
    return count


SCHEMA = """
CREATE TABLE resource(id INTEGER PRIMARY KEY, source_id TEXT, kind TEXT, name TEXT, lat REAL, lon REAL, detail TEXT, source TEXT);
CREATE INDEX resource_kind ON resource(kind);
CREATE VIRTUAL TABLE spatial USING rtree(id, minx, maxx, miny, maxy);
CREATE TABLE tile(z INT, x INT, y INT, png BLOB, PRIMARY KEY(z,x,y)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT);
"""


def check_target(out, region):
    """Only replace our own standalone database, never a link or live WAL set."""
    for path in (out, *out.absolute().parents):
        try:
            info = path.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise ValueError(f'refusing linked output path {path}')
    for suffix in ('-wal', '-shm', '-journal'):
        if os.path.lexists(str(out) + suffix):
            raise ValueError(f'refusing output with SQLite sidecar {out}{suffix}')
    if not out.exists():
        return None
    info = out.stat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink > 1:
        raise ValueError(f'not a standalone file: {out}')
    with closing(sqlite3.connect(out.absolute().as_uri() + '?mode=ro&immutable=1', uri=True)) as db:
        meta = dict(db.execute('SELECT key,value FROM meta'))
    if meta.get('builder') != 'build_crops_region' or meta.get('region') != region:
        raise ValueError(f'refusing to overwrite an unrelated database: {out}')
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


def publish(out, previous, crops, meta, year, adapter):
    """No changes to the old file until the new database is closed and verified."""
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=out.parent, prefix=out.name + '.', suffix='.tmp', delete=False) as f:
        temp = Path(f.name)
    try:
        with closing(sqlite3.connect(temp)) as db:
            db.executescript(SCHEMA)
            cells = write_cells(db, crops.cells, year, meta['source'])
            tiles = write_tiles(db, crops.tiles)
            built = {'cells': cells, 'tiles': tiles, 'polygons': crops.polygons,
                     'year': year, 'adapter': adapter, 'at': datetime.now(timezone.utc).isoformat(timespec='seconds')}
            meta['built'] = json.dumps(built)
            db.executemany('INSERT INTO meta VALUES (?,?)', meta.items())
            db.commit()
            if db.execute('PRAGMA integrity_check').fetchall() != [('ok',)]:
                raise ValueError('SQLite integrity check failed')
        if check_target(out, meta['region']) != previous:
            raise ValueError('output changed during build')
        os.replace(temp, out)
        return built
    finally:
        temp.unlink(missing_ok=True)


def build(args):
    path = args.pbf or args.osm_geojson or args.geojson or args.gpkg
    region = args.region or path.stem.removesuffix('.osm')
    previous = check_target(args.out, region)
    if args.out.exists() and (args.out.samefile(path) or (args.mapping and args.out.samefile(args.mapping))):
        raise ValueError('--out cannot be an input file')
    mapping = read_mapping(args.mapping) if args.mapping else CORINE if args.preset else OSM
    crops = Crops(args.min_ha, args.bbox)
    stamp = path.stat()
    with path.open('rb') as f:
        digest = hashlib.file_digest(f, 'sha256').hexdigest()
    snapshot = field = None
    if args.pbf:
        adapter = 'osm-pbf'
        snapshot = read_pbf(path, crops.add)
    elif args.gpkg:
        adapter = 'gpkg'
        field = read_gpkg(path, args.layer, mapping, crops.add)
    else:
        adapter = 'osm-geojson' if args.osm_geojson else 'geojson'
        field = read_geojson(path, mapping, crops.add)
    if path.stat().st_mtime_ns != stamp.st_mtime_ns:
        raise ValueError('input changed during build')

    year = args.year if args.year is not None else mapping.get('year')
    if args.preset and args.year is None and field:
        year = CORINE_YEARS.get(field.casefold(), year)
    if year is None:
        year = int(snapshot[:4]) if snapshot else datetime.fromtimestamp(stamp.st_mtime, timezone.utc).year
    if type(year) is not int or not 1000 <= year <= 9999:
        raise ValueError('expected a four-digit snapshot year')
    meta = {key: mapping[key] for key in ('source', 'attribution', 'licence')}
    meta.update(builder='build_crops_region', region=region, input_sha256=digest,
                data_as_of=snapshot[:10] if snapshot and args.year is None else str(year))
    if args.country:
        meta['country'] = args.country
    return publish(args.out, previous, crops, meta, year, adapter)


def bbox(value):
    try:
        w, s, e, n = map(float, value.split(','))
        if -180 <= w < e <= 180 and -90 <= s < n <= 90:
            return w, s, e, n
    except ValueError:
        pass
    raise argparse.ArgumentTypeError('expected WGS84 west,south,east,north')


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    inputs = parser.add_mutually_exclusive_group(required=True)
    inputs.add_argument('--pbf', type=Path, help='OSM extract (requires osmium)')
    inputs.add_argument('--osm-geojson', type=Path, help='OSM features with tags as properties')
    inputs.add_argument('--geojson', type=Path, help='register features in WGS84')
    inputs.add_argument('--gpkg', type=Path, help='GeoPackage in EPSG:4326')
    parser.add_argument('--layer', help='GeoPackage feature table')
    codes = parser.add_mutually_exclusive_group()
    codes.add_argument('--mapping', type=Path, help='JSON register code mapping')
    codes.add_argument('--preset', choices=['corine'], help='CORINE Land Cover (default year 2018)')
    parser.add_argument('--out', required=True, type=Path, help='destination crops.sqlite file')
    parser.add_argument('--region', help='region name (default: input stem)')
    parser.add_argument('--country', help='country for layer metadata')
    parser.add_argument('--year', type=int, help='override the snapshot year')
    parser.add_argument('--min-ha', type=float, default=.25, help='minimum net polygon area in ha (default: 0.25)')
    parser.add_argument('--bbox', type=bbox, help='west,south,east,north (use --bbox=-... for negative west)')
    args = parser.parse_args(argv)
    if bool(args.gpkg) != bool(args.layer):
        parser.error('--gpkg and --layer must be used together')
    if bool(args.gpkg or args.geojson) != bool(args.mapping or args.preset):
        parser.error('--geojson and --gpkg require a mapping or preset, OSM inputs use their own tags')
    if not math.isfinite(args.min_ha) or args.min_ha < 0:
        parser.error('--min-ha must be finite and non-negative')
    try:
        built = build(args)
    except (OSError, sqlite3.Error, ValueError, KeyError, TypeError, AttributeError, struct.error, RuntimeError) as exc:
        parser.error(str(exc).encode('ascii', 'backslashreplace').decode())
    print(json.dumps(built))


if __name__ == '__main__':
    main()
