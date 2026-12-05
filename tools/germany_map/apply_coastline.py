#!/usr/bin/env python3
"""Build a fresh Lastbook pack with a complete OSMCoastline land/sea mask."""

import argparse
import hashlib
import json
import math
import os
import re
import shutil
import sqlite3
import tempfile
from collections import Counter
from contextlib import closing
from datetime import date, datetime
from pathlib import Path, PurePosixPath
from zipfile import BadZipFile, ZipFile

from build_region_pilot import (
    BUILDER_SHA256, checksum_arg, file_sha256, load_builder, verify_sha256,
)


SOURCE_URL = 'https://osmdata.openstreetmap.de/download/land-polygons-split-4326.zip'
GEO = 'derived/geo'
NATIONAL = f'{GEO}/national.sqlite'
STATUS = f'{GEO}/national-status.json'
COAST_LAYERS = ('ocean', 'island')
CELL_SIZE = 0.25
GRID = 0.000001  # Lastbook stores WGS84 coordinates scaled to integer microdegrees.


def read_json(path):
    return json.loads(path.read_text(encoding='utf-8'))


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def polygons(geometry):
    if geometry.geom_type == 'Polygon' and not geometry.is_empty:
        yield geometry
    elif geometry.geom_type in ('MultiPolygon', 'GeometryCollection'):
        for part in geometry.geoms:
            yield from polygons(part)


def read_land(path, digest, bbox):
    import shapefile
    from shapely import make_valid
    from shapely.geometry import shape

    with path.open('rb') as stream:
        verify_sha256(path, hashlib.file_digest(stream, 'sha256').hexdigest(), digest)
        with ZipFile(stream) as archive:
            members = [name for name in archive.namelist()
                       if PurePosixPath(name).name == 'land_polygons.shp']
            if len(members) != 1:
                raise ValueError('expected one land_polygons.shp in the OSMCoastline ZIP')
            member = PurePosixPath(members[0])
            projection = archive.read(str(member.with_suffix('.prj'))).decode('ascii').upper()
            if not projection.lstrip().startswith('GEOGCS[') or 'WGS_1984' not in projection:
                raise ValueError('expected the WGS84 geographic OSMCoastline archive (EPSG:4326)')
            readme = archive.read(str(member.with_name('README.txt'))).decode('utf-8')
            timestamp = re.search(r'^Date of the data used is (\S+)\s*$', readme, re.MULTILINE)
            if not timestamp or datetime.fromisoformat(timestamp[1]).utcoffset() is None:
                raise ValueError('OSMCoastline README must identify its source snapshot time')
            as_of = timestamp[1]
            with archive.open(str(member)) as shp, closing(shapefile.Reader(shp=shp)) as reader:
                if reader.shapeType != shapefile.POLYGON:
                    raise ValueError('expected polygon shapefile')
                land = []
                for item in reader.iterShapes(bbox=bbox):
                    polygon = shape(item.__geo_interface__)
                    land.extend(polygons(polygon if polygon.is_valid else make_valid(polygon)))
        stream.seek(0)
        verify_sha256(path, hashlib.file_digest(stream, 'sha256').hexdigest(), digest)
    if not land:
        raise ValueError('the source has no land polygons inside the pack bounds')
    return land, as_of


def coast_rows(land, bbox, pack):
    from shapely import STRtree, box, union_all

    tree = STRtree(land)
    west, south, east, north = bbox
    for col in range(math.ceil((east - west) / CELL_SIZE)):
        x = west + col * CELL_SIZE
        for row in range(math.ceil((north - south) / CELL_SIZE)):
            y = south + row * CELL_SIZE
            # As in the source tiles, overlap adjacent cells slightly to avoid
            # antialiasing seams. Derive both masks from the same polygon union.
            cell = box(max(west, x - GRID), max(south, y - GRID),
                       min(east, x + CELL_SIZE + GRID), min(north, y + CELL_SIZE + GRID))
            clipped = (land[i].intersection(cell, grid_size=GRID)
                       for i in sorted(tree.query(cell, predicate='intersects')))
            dry = union_all([part for geometry in clipped for part in polygons(geometry)], grid_size=GRID)
            sea = cell.difference(dry, grid_size=GRID)
            for layer, mask in (('ocean', sea), ('island', dry)):
                for polygon in polygons(mask.normalize()):
                    rings = [polygon.exterior, *polygon.interiors]
                    parts = [[v for point in ring.coords for v in point] for ring in rings]
                    minx, miny, maxx, maxy = polygon.bounds
                    yield layer, (minx, maxx, miny, maxy), pack(parts)


def copy_pack(source, target, manifest, receipt, geometry):
    geo_files = {f'{GEO}/{name}' for name in geometry.GEO_NAMES}
    if set(manifest['files']) != geo_files or set(receipt['files']) != geo_files:
        raise ValueError('expected the pinned regional builder file set')
    for name, size in manifest['files'].items():
        dest = target / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source / name, dest)
        file_receipt = receipt['files'][name]
        if dest.stat().st_size != size or file_receipt['bytes'] != size:
            raise ValueError(f'wrong size for {name}')
        verify_sha256(dest, file_sha256(dest), file_receipt['sha256'])


def verify_status(db, status):
    last_id, = db.execute('SELECT max(id) FROM feat').fetchone()
    stored = db.execute("SELECT value FROM meta WHERE key='status'").fetchone()
    if not stored or json.loads(stored[0]) != status or last_id != status['features']:
        raise ValueError('finished regional feature count does not match both status records')


def replace_rows(database, status, old_counts, source, rows):
    counts = Counter()
    with closing(sqlite3.connect(database)) as db, db:
        db.execute('PRAGMA journal_mode=DELETE')
        db.execute('BEGIN IMMEDIATE')
        verify_status(db, status)
        cutoff = status['features'] - sum(old_counts.values())
        suffix = db.execute('SELECT id, layer FROM feat WHERE id > ? ORDER BY id', (cutoff,)).fetchall()
        if Counter(layer for _, layer in suffix) != old_counts:
            raise ValueError('existing coast rows do not match the recorded feature suffix')
        # RTree provides indexed lookup for an individual row ID.
        removed = db.executemany('DELETE FROM feat_idx WHERE id=?', ((fid,) for fid, _ in suffix))
        if removed.rowcount != len(suffix):
            raise ValueError('existing coast rows have incomplete spatial indexes')
        db.execute('DELETE FROM feat WHERE id > ?', (cutoff,))

        for fid, (layer, bounds, blob) in enumerate(rows, cutoff + 1):
            db.execute('INSERT INTO feat VALUES (?,?,?,NULL,0,?)', (fid, layer, layer, blob))
            db.execute('INSERT INTO feat_idx VALUES (?,?,?,?,?,0,30)', (fid, *bounds))
            counts[layer] += 1
        if not counts['island']:
            raise ValueError('the replacement has no land coverage')
        status = {**status, 'features': cutoff + sum(counts.values())}
        db.execute("UPDATE meta SET value=? WHERE key='status'", (json.dumps(status),))
        db.execute("INSERT OR REPLACE INTO meta VALUES ('coast_source',?)", (json.dumps(source),))
    return status, counts


def stock_ocean_rows(database, status, counts, source):
    """Copy the authenticated ocean mask into Lastbook's established water/ocean layer."""
    count = counts.get('ocean', 0)
    if not count:
        raise ValueError('the completed coast mask has no ocean polygons')
    with closing(sqlite3.connect(database)) as db, db:
        db.execute('PRAGMA journal_mode=DELETE')
        db.execute('BEGIN IMMEDIATE')
        verify_status(db, status)
        stored = db.execute("SELECT value FROM meta WHERE key='coast_source'").fetchone()
        meta = json.loads(stored[0]) if stored else {}
        if source['url'] != SOURCE_URL or any(meta.get(key) != source[key] for key in ('url', 'sha256', 'data_as_of')):
            raise ValueError('expected the verified OSMCoastline mask and matching source receipt')
        if db.execute("SELECT 1 FROM meta WHERE key='stock_ocean_overlay'").fetchone():
            raise ValueError('the stock ocean overlay is already present')
        cutoff = status['features'] - sum(counts.values())
        suffix = db.execute('''SELECT f.id,f.layer,f.cls,f.name,f.minz,f.geom,
                                     i.minx,i.maxx,i.miny,i.maxy,i.minz,i.maxz
                              FROM feat f CROSS JOIN feat_idx i ON i.id=f.id
                              WHERE f.id>? ORDER BY f.id''', (cutoff,)).fetchall()
        if (Counter(row[1] for row in suffix) != counts
                or any(cls != layer or name is not None or minz != 0 or not blob or index[4:] != [0, 30]
                       for _, layer, cls, name, minz, blob, *index in suffix)):
            raise ValueError('the completed coast suffix does not match its receipt')
        for fid, row in enumerate((row for row in suffix if row[1] == 'ocean'), status['features'] + 1):
            _, _, _, _, minz, blob, *index = row
            db.execute("INSERT INTO feat VALUES (?,'water','ocean',NULL,?,?)", (fid, minz, blob))
            db.execute('INSERT INTO feat_idx VALUES (?,?,?,?,?,?,?)', (fid, *index))
        status = {**status, 'features': status['features'] + count}
        overlay = {'layer': 'water', 'class': 'ocean', 'rows': count}
        db.execute("UPDATE meta SET value=? WHERE key='status'", (json.dumps(status),))
        db.execute("INSERT INTO meta VALUES ('stock_ocean_overlay',?)", (json.dumps(overlay),))
    return status, overlay


def read_coast_source(args, bbox):
    import shapely
    import shapefile

    land, as_of = read_land(args.land_zip, args.land_sha256, bbox)
    source = {
        'file': args.land_zip.name, 'archive_date': args.land_date.isoformat(),
        'data_as_of': as_of,
        'sha256': args.land_sha256, 'url': SOURCE_URL, 'licence': 'ODbL 1.0',
        'attribution': '© OpenStreetMap contributors', 'cell_degrees': CELL_SIZE,
        'shapely': shapely.__version__, 'geos': shapely.geos_version_string, 'pyshp': shapefile.__version__,
    }
    return land, source


def apply_coastline(args):
    if os.path.lexists(args.out) or args.out.resolve().is_relative_to(args.map_dir.resolve()):
        raise ValueError('--out must be a fresh path outside the source map folder')
    geometry = load_builder(args.builder, BUILDER_SHA256)
    manifest = read_json(args.map_dir / 'map-set.json')
    name = geometry.region_id(manifest['name'])
    receipt = read_json(args.map_dir.with_name(args.map_dir.name + '.build.json'))
    if receipt['id'] != name or receipt['geometry_builder']['sha256'] != BUILDER_SHA256:
        raise ValueError('expected a map and sibling receipt from the pinned regional pilot builder')
    coast = receipt.get('coast')
    stock_overlay = getattr(args, 'stock_ocean_overlay', False)
    inputs = (args.land_zip, args.land_sha256, args.land_date)
    if coast:
        if not stock_overlay or any(inputs) or coast.get('stock_ocean_overlay'):
            raise ValueError('an existing coast mask supports one --stock-ocean-overlay run with no ZIP arguments')
    elif not all(inputs):
        raise ValueError('building a coast mask requires --land-zip, --land-sha256 and --land-date')
    bbox = receipt['bbox']
    if not coast:
        land, source = read_coast_source(args, bbox)

    args.out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.lastbook-coast-', dir=args.out.parent) as scratch:
        staged = Path(scratch) / 'output'
        target = staged / name
        copy_pack(args.map_dir, target, manifest, receipt, geometry)
        status = read_json(target / STATUS)
        with closing(sqlite3.connect((target / NATIONAL).resolve().as_uri() + '?mode=ro', uri=True)) as db:
            stored_bbox = db.execute("SELECT value FROM meta WHERE key='bounds'").fetchone()
        if (not stored_bbox or geometry.bbox(stored_bbox[0]) != [round(v, 6) for v in bbox]
                or status['state'] != 'complete' or status['features'] != sum(receipt['features'].values())):
            raise ValueError('receipt and finished map metadata disagree')
        if not coast:
            old = Counter({layer: receipt['features'].get(layer, 0) for layer in COAST_LAYERS})
            status, counts = replace_rows(target / NATIONAL, status, old, source, coast_rows(land, bbox, geometry.pack))
            for layer in COAST_LAYERS:
                receipt['features'][layer] = counts[layer]
            coast = receipt['coast'] = {**source, 'original': dict(old), 'replacement': dict(counts)}
        if stock_overlay:
            counts = Counter({layer: receipt['features'].get(layer, 0) for layer in COAST_LAYERS})
            if counts != Counter(coast['replacement']):
                raise ValueError('stored coastal counts disagree with the coastline receipt')
            status, overlay = stock_ocean_rows(target / NATIONAL, status, counts, coast)
            receipt['features']['water'] = receipt['features'].get('water', 0) + overlay['rows']
            coast['stock_ocean_overlay'] = overlay
        write_json(target / STATUS, status)
        for name_changed in (NATIONAL, STATUS):
            file = target / name_changed
            manifest['files'][name_changed] = file.stat().st_size
            receipt['files'][name_changed] = {'bytes': file.stat().st_size, 'sha256': file_sha256(file)}
        manifest['bytes'] = sum(manifest['files'].values())
        write_json(target / 'map-set.json', manifest)
        write_json(staged / f'{name}.build.json', receipt)
        if os.path.lexists(args.out):
            raise FileExistsError(f'{args.out} appeared during the coast build')
        staged.rename(args.out)
    return receipt['coast']


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('map_dir', type=Path, help='original map folder with a sibling build receipt')
    parser.add_argument('--builder', required=True, type=Path, help='local pinned Lastbook #80 geometry builder')
    parser.add_argument('--land-zip', type=Path, help='local land-polygons-split-4326.zip for a new mask')
    parser.add_argument('--land-sha256', type=checksum_arg)
    parser.add_argument('--land-date', type=date.fromisoformat, help='archive date, YYYY-MM-DD')
    parser.add_argument('--stock-ocean-overlay', action='store_true',
                        help='copy verified ocean polygons to the stock water/ocean draw layer')
    parser.add_argument('--out', required=True, type=Path, help='fresh output container for map and receipt')
    args = parser.parse_args()
    try:
        result = apply_coastline(args)
    except ModuleNotFoundError as error:
        parser.exit(1, f'{parser.prog}: missing dependency {error.name}; use the project build environment\n')
    except (OSError, ValueError, KeyError, sqlite3.Error, BadZipFile, argparse.ArgumentTypeError) as error:
        parser.exit(1, f'{parser.prog}: {error}\n')
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
