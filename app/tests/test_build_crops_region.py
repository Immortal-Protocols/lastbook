"""Offline vector crop builds, including the actual map readers. Run with python -B -S."""
import ast
import hashlib
import io
import json
import math
import os
import re
import sqlite3
import stat
import struct
import tempfile
import threading
import unittest
import zlib
from contextlib import ExitStack, closing, redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

import server
import tools.build_crops_region as builder

# One 0.0055-degree cell in Europe, with room for an orchard and a hole.
WEST, SOUTH = 5.5, 49.5


def square(offset=0, size=.004, inset=.0005):
    x, y = WEST + offset + inset, SOUTH + inset
    return [(x, y), (x + size, y), (x + size, y + size), (x, y + size), (x, y)]


OUTER, HOLE = square(), square(size=.002, inset=.0015)


def hectares(ring):
    west, south = ring[0]
    east, north = ring[2]
    band = math.sin(math.radians(north)) - math.sin(math.radians(south))
    return 6371008.8 ** 2 * math.radians(east - west) * band / 10000


def feature(*rings, **tags):
    return {'type': 'Feature', 'properties': tags,
            'geometry': {'type': 'Polygon', 'coordinates': rings or (OUTER,)}}


def pixel(lon, lat, z=13):
    width = 256 << z
    x = int((lon + 180) / 360 * width)
    y = int((1 - math.asinh(math.tan(math.radians(lat))) / math.pi) * width / 2)
    return x // 256, y // 256, x % 256, y % 256


def geopackage(path):
    """A big-endian WKB Polygon with a hole, and a MultiPolygon with mixed byte orders."""
    def polygon(order, *rings):
        data = struct.pack(order + 'BII', order == '<', 3, len(rings))
        for ring in rings:
            data += struct.pack(order + 'I', len(ring))
            data += b''.join(struct.pack(order + 'dd', *point) for point in ring)
        return data

    def geometry(first, last, wkb):
        # Standard little-endian GeoPackage header with XY envelope.
        return struct.pack('<2sBBi4d', b'GP', 0, 3, 4326, first[0][0], last[2][0], first[0][1], last[2][1]) + wkb

    a, b = square(.011), square(.022)
    multi = struct.pack('<BII', 1, 6, 2) + polygon('<', a) + polygon('>', b)
    with closing(sqlite3.connect(path)) as db:
        db.executescript("""
            PRAGMA application_id = 0x47504b47;
            PRAGMA user_version = 10300;
            CREATE TABLE gpkg_spatial_ref_sys(srs_name TEXT, srs_id INTEGER PRIMARY KEY,
                organization TEXT, organization_coordsys_id INT, definition TEXT, description TEXT);
            INSERT INTO gpkg_spatial_ref_sys VALUES ('WGS 84',4326,'EPSG',4326,'GEOGCS["WGS 84"]',NULL);
            CREATE TABLE gpkg_contents(table_name TEXT PRIMARY KEY, data_type TEXT, identifier TEXT,
                description TEXT, last_change DATETIME DEFAULT CURRENT_TIMESTAMP,
                min_x DOUBLE, min_y DOUBLE, max_x DOUBLE, max_y DOUBLE, srs_id INT);
            INSERT INTO gpkg_contents(table_name,data_type,srs_id) VALUES ('parcels','features',4326);
            CREATE TABLE gpkg_geometry_columns(table_name TEXT, column_name TEXT, geometry_type_name TEXT,
                srs_id INT, z INT, m INT, PRIMARY KEY(table_name,column_name));
            INSERT INTO gpkg_geometry_columns VALUES ('parcels','shape','GEOMETRY',4326,0,0);
            CREATE TABLE parcels(fid INTEGER PRIMARY KEY, parcel_code TEXT, shape GEOMETRY);
        """)
        db.executemany('INSERT INTO parcels(parcel_code,shape) VALUES (?,?)', [
            ('A', geometry(OUTER, OUTER, polygon('>', OUTER, HOLE))),
            ('B', geometry(a, b, multi))])
        db.commit()


class RegionalCrops(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.out = self.root / 'crops.sqlite'

    def geojson(self, *features):
        path = self.root / 'fields.geojson'
        path.write_text(json.dumps({'type': 'FeatureCollection', 'features': features}), encoding='utf-8')
        return path

    def build(self, *args):
        with redirect_stdout(io.StringIO()):
            builder.main([*map(str, args), '--out', str(self.out)])

    def rejected(self, *args):
        with redirect_stderr(io.StringIO()) as errors, self.assertRaises(SystemExit) as exc:
            self.build(*args)
        self.assertEqual(exc.exception.code, 2)
        return errors.getvalue()

    def rows(self, query, *params):
        with closing(sqlite3.connect(self.out.as_uri() + '?mode=ro', uri=True)) as db:
            return db.execute(query, params).fetchall()

    def rgba(self, lon, lat, z=13):
        tx, ty, x, y = pixel(lon, lat, z)
        [(png,)] = self.rows('SELECT png FROM tile WHERE z=? AND x=? AND y=?', z, tx, ty)
        self.assertEqual(png[:8], b'\x89PNG\r\n\x1a\n')
        data = bytearray()
        pos = 8
        while pos < len(png):
            length, kind = struct.unpack_from('>I4s', png, pos)
            end = pos + 8 + length
            chunk = png[pos + 8:end]
            self.assertEqual(struct.unpack_from('>I', png, end)[0], zlib.crc32(kind + chunk))
            if kind == b'IHDR':
                self.assertEqual(struct.unpack('>IIBBBBB', chunk), (256, 256, 8, 6, 0, 0, 0))
            if kind == b'IDAT':
                data.extend(chunk)
            pos = end + 4
        self.assertEqual(kind, b'IEND')
        raw = zlib.decompress(data)
        self.assertEqual(len(raw), 256 * 1025)
        self.assertEqual(raw[y * 1025], 0)  # unfiltered rows, as in build_crops.py
        pos = y * 1025 + 1 + x * 4
        return tuple(raw[pos:pos + 4])

    def test_palette_matches_both_map_and_cdl_class_order(self):
        # Read the CDL literals without importing its optional raster dependencies.
        root = Path(__file__).resolve().parents[2]
        js = (root / 'web/map.js').read_text(encoding='utf-8')
        colours = json.loads(re.search(r'const CROP_RGB = (.*?);', js)[1])
        tree = ast.parse((root / 'tools/build_crops.py').read_text(encoding='utf-8'))
        cdl = ast.literal_eval(next(node.value for node in tree.body if isinstance(node, ast.Assign)
                                    and getattr(node.targets[0], 'id', '') == 'CROPS'))
        self.assertEqual(len(colours), 23)
        self.assertEqual(list(builder.RGB), [cdl[key][0] for key in sorted(cdl)])
        self.assertEqual({name: list(rgb) for name, rgb in builder.RGB.items()}, colours)
        self.assertEqual(set(builder.KIND.values()), server.CROP_KINDS)

    def test_osm_perennials_and_filters(self):
        tags = [dict(landuse='orchard'), dict(landuse='orchard', trees='olive_trees'),
                dict(landuse='orchard', trees='apple_trees'), dict(landuse='vineyard'),
                dict(landuse='farmland', crop='asparagus'), dict(landuse='farmland', produce='blueberry'),
                dict(landuse='farmland', plant='raspberry'), dict(landuse='farmland')]
        tags.extend(dict(landuse='farmland', crop=crop) for crop in ('wheat', 'maize', 'rapeseed', 'rice'))
        tags.extend([dict(landuse='orchard', produce='wheat'), dict(landuse='vineyard', plant='maize'),
                     dict(landuse='farmland', trees='apple_trees', crop='rice')])
        source = self.geojson(*(feature(square(.011 * i), **props) for i, props in enumerate(tags)),
                              feature(square(.176, size=.0004), landuse='orchard'),
                              feature(square(.33), landuse='vineyard'))
        args = '--osm-geojson', source, '--bbox', '5.5,49.5,5.7,49.6'
        self.build(*args)
        self.assertEqual(self.rows('SELECT name,kind FROM resource ORDER BY lon'), [
            ('Other tree crops', 'orchard'), ('Olives', 'orchard'), ('Apples', 'orchard'),
            ('Grapes', 'vineyard'), ('Asparagus', 'perennial_veg'), ('Blueberries', 'berries'),
            ('Caneberries', 'berries')])
        self.build(*args, '--min-ha', '.1')
        self.assertEqual(self.rows('SELECT count(*) FROM resource'), [(8,)])

    def test_osm_non_food_plantations_excluded(self):
        # Standalone non-food plantations must produce no resource pins and no crop tiles.
        non_food = self.geojson(
            feature(square(0.0), landuse='orchard', trees='christmas_trees'),
            feature(square(0.2), landuse='orchard', trees='rubber'),
            feature(square(0.4), landuse='orchard', trees='eucalyptus'),
            feature(square(0.6), landuse='orchard', produce='timber'),
        )
        self.build('--osm-geojson', non_food)
        self.assertEqual(self.rows('SELECT count(*) FROM resource'), [(0,)])
        self.assertEqual(self.rows('SELECT count(*) FROM tile'), [(0,)])
        self.assertEqual(self.rows('PRAGMA integrity_check'), [('ok',)])

        # Mixed build: non-food and annual parcels yield neither pins nor tiles,
        # while edible and untagged orchards stay intact.
        mixed = self.geojson(
            feature(square(0.0), landuse='orchard', trees='apple_trees'),
            feature(square(0.2), landuse='orchard'),
            feature(square(0.4), landuse='orchard', trees='christmas_trees'),
            feature(square(0.6), landuse='orchard', trees='rubber'),
            feature(square(0.8), landuse='farmland', crop='wheat'),
        )
        self.build('--osm-geojson', mixed)
        self.assertEqual(self.rows('SELECT name,kind FROM resource ORDER BY lon'), [
            ('Apples', 'orchard'), ('Other tree crops', 'orchard')])
        self.assertEqual(self.rgba(WEST + .002, SOUTH + .002), (200, 40, 40, 190))
        self.assertEqual(self.rgba(WEST + 0.2 + .002, SOUTH + .002), (90, 150, 70, 190))
        for offset in (0.4, 0.6, 0.8):
            tx, ty, _, _ = pixel(WEST + offset + .002, SOUTH + .002)
            self.assertEqual(self.rows('SELECT count(*) FROM tile WHERE z=13 AND x=? AND y=?', tx, ty), [(0,)])

    def test_hole_area_and_overlay(self):
        source = self.geojson(feature(OUTER, HOLE, landuse='orchard', trees='olive_trees'))
        self.build('--osm-geojson', source)
        [(raw,)] = self.rows('SELECT detail FROM resource')
        detail = json.loads(raw)
        area = hectares(OUTER) - hectares(HOLE)
        for key in ('crop', 'perennial'):
            self.assertEqual(detail[key + '_ha'], round(area, 2))
            self.assertEqual(detail[key + '_acres'], round(area * 2.4710538, 1))
        self.assertEqual(self.rgba(WEST + .0025, SOUTH + .0025)[3], 0)
        self.assertEqual(self.rgba(WEST + .005, SOUTH + .0025)[3], 0)
        for zoom in range(7, 14):
            self.assertEqual(self.rgba(WEST + .001, SOUTH + .001, zoom), (110, 120, 50, 190))

    def test_downsample_uses_majority_in_a_two_by_two_block(self):
        # Build three plots on exact z13 pixel boundaries. Olives occupy the
        # top row, with two other colours beneath, one per pixel.
        tx, ty, x, y = pixel(WEST + .0025, SOUTH + .0025)
        width = 256 << 13

        def point(dx, dy):
            u = (tx * 256 + x - x % 2 + dx) / width
            v = (ty * 256 + y - y % 2 + dy) / width
            return 360 * u - 180, math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * v))))

        def patch(left, top, right, bottom, trees):
            ring = [point(left, top), point(right, top), point(right, bottom),
                    point(left, bottom), point(left, top)]
            return feature(ring, landuse='orchard', trees=trees)

        source = self.geojson(patch(0, 0, 2, 1, 'olive_trees'), patch(0, 1, 1, 2, 'apple_trees'),
                              patch(1, 1, 2, 2, 'orange_trees'))
        self.build('--osm-geojson', source, '--min-ha', '.001')
        self.assertEqual(self.rgba(*point(.5, 1.5)), (200, 40, 40, 190))
        self.assertEqual(self.rgba(*point(1.5, 1.5)), (255, 140, 0, 190))
        self.assertEqual(self.rgba(*point(.5, 1.5), 12), (110, 120, 50, 190))

    def test_mixed_cell_dominance_and_large_polygon(self):
        apples, vines, large = square(size=.002), square(size=.001, inset=.003), square(.022, size=.011)
        source = self.geojson(feature(apples, landuse='orchard', trees='apple_trees'),
                              feature(vines, landuse='vineyard'), feature(large, landuse='orchard'))
        self.build('--osm-geojson', source)
        details = [json.loads(row[0]) for row in self.rows('SELECT detail FROM resource ORDER BY lon')]
        self.assertEqual(details[0]['crop'], 'Apples')
        self.assertEqual(details[0]['crop_ha'], round(hectares(apples), 2))
        self.assertEqual(details[0]['perennial_ha'], round(hectares(apples) + hectares(vines), 2))
        self.assertGreater(len(details[1:]), 1)
        self.assertAlmostEqual(sum(row['crop_ha'] for row in details[1:]), hectares(large), delta=.05)

    def test_dateline_parcel_only_touches_the_two_edge_tiles(self):
        ring = [(179.999, -16), (-179.999, -16), (-179.999, -15.998), (179.999, -15.998), (179.999, -16)]
        source = self.geojson(feature(ring, landuse='orchard', trees='cherry_trees'))
        self.build('--osm-geojson', source)
        self.assertEqual(self.rows('SELECT DISTINCT x FROM tile WHERE z=13 ORDER BY x'), [(0,), (8191,)])
        rows = self.rows('SELECT lon,detail FROM resource')
        self.assertTrue(all(abs(lon) > 179.99 for lon, _ in rows))
        unwrapped = [(lon % 360, lat) for lon, lat in ring]
        self.assertAlmostEqual(sum(json.loads(raw)['crop_ha'] for _, raw in rows), hectares(unwrapped), delta=.01)
        for lon in (-179.9995, 179.9995):
            self.assertEqual(self.rgba(lon, -15.999), (190, 30, 60, 190))

    def test_corine_preset(self):
        source = self.geojson(*(feature(square(.011 * i), Code_18=code)
                                for i, code in enumerate([221, '222', '223', 211])))
        self.build('--geojson', source, '--preset', 'corine')
        self.assertEqual(self.rows('SELECT name,kind FROM resource ORDER BY lon'), [
            ('Grapes', 'vineyard'), ('Other tree crops', 'orchard'), ('Olives', 'orchard')])
        self.assertEqual(json.loads(self.rows('SELECT detail FROM resource')[0][0])['year'], 2018)

    def test_corine_inspire_and_older_edition(self):
        code = {'LandCoverObservation': {'class': {'href': 'https://example.org/landcover/221'}}}
        source = self.geojson(feature(landCoverObservation=code))
        self.build('--geojson', source, '--preset', 'corine')
        self.assertEqual(self.rows('SELECT name FROM resource'), [('Grapes',)])
        self.geojson(feature(CODE_12=223))
        self.build('--geojson', source, '--preset', 'corine')
        [(name, raw)] = self.rows('SELECT name,detail FROM resource')
        self.assertEqual((name, json.loads(raw)['year']), ('Olives', 2012))

    def test_lpis_geopackage(self):
        source = self.root / 'parcels.gpkg'
        geopackage(source)
        mapping = self.root / 'mapping.json'
        mapping.write_text(json.dumps({
            'code_field': 'parcel_code', 'source': 'LPIS', 'year': 2024,
            'attribution': 'Survey', 'licence': 'CC BY 4.0',
            'codes': {'A': {'crop': 'Pears', 'kind': 'orchard'}, 'B': {'crop': 'Grapes', 'kind': 'vineyard'}}
        }), encoding='utf-8')
        args = '--gpkg', source, '--layer', 'parcels', '--mapping', mapping
        self.build(*args)
        rows = self.rows('SELECT name,detail FROM resource ORDER BY lon')
        self.assertEqual([name for name, _ in rows], ['Pears', 'Grapes', 'Grapes'])
        self.assertEqual(json.loads(rows[0][1])['crop_ha'], round(hectares(OUTER) - hectares(HOLE), 2))
        self.assertEqual(self.rgba(WEST + .0025, SOUTH + .0025)[3], 0)
        self.assertEqual(dict(self.rows('SELECT * FROM meta'))['attribution'], 'Survey')
        with closing(sqlite3.connect(source)) as db:
            db.execute('UPDATE gpkg_geometry_columns SET srs_id=3857')
            db.commit()
        self.rejected(*args)

    def test_real_server_and_provenance(self):
        source = self.geojson(feature(landuse='orchard', trees='apple_trees'),
                              feature(square(.011), landuse='vineyard'))
        self.build('--osm-geojson', source, '--region', 'lu', '--country', 'LU', '--year', '2025')
        tx, ty, _, _ = pixel(WEST + .001, SOUTH + .001)
        # sqlite3 connections used as context managers end a transaction but stay
        # open. Close each real reader before Windows removes the temp directory.
        connect = sqlite3.connect
        with ExitStack() as readers:
            def reader(*args, **kwargs):
                return readers.enter_context(closing(connect(*args, **kwargs)))

            readers.enter_context(mock.patch.object(server, 'CROPDB', self.out))
            readers.enter_context(mock.patch.object(server, '_tls', threading.local()))
            readers.enter_context(mock.patch.object(server.sqlite3, 'connect', reader))
            for kind, crop in [('orchard', 'Apples'), ('vineyard', 'Grapes')]:
                [hit] = server.resource_near(SOUTH, WEST, kind, 1)
                self.assertEqual((hit['cls'], hit['name']), (kind, crop))
                self.assertIn('acres', hit['detail'])
            members = server.members(WEST, SOUTH, WEST + .02, SOUTH + .01, ['orchard', 'vineyard'], SOUTH, WEST)
            png = server.crop_tile(13, tx, ty)
            self.assertTrue(png.startswith(b'\x89PNG\r\n\x1a\n'))
        self.assertEqual(members['total'], 2)
        self.assertCountEqual([row['name'] for row in members['items']], ['Apples', 'Grapes'])
        for row in members['items']:
            detail = row['detail']
            self.assertEqual((detail['crop'], detail['year']), (row['name'], 2025))
            self.assertEqual(detail['crop_ha'], detail['perennial_ha'])
            self.assertGreater(detail['crop_ha'], 0)
        meta = dict(self.rows('SELECT * FROM meta'))
        self.assertEqual(meta['input_sha256'], hashlib.sha256(source.read_bytes()).hexdigest())
        self.assertEqual(meta['attribution'], '\xa9 OpenStreetMap contributors (ODbL 1.0)')
        self.assertEqual((meta['region'], meta['country']), ('lu', 'LU'))
        for key in ('source', 'licence', 'data_as_of'):
            self.assertTrue(meta[key])
        built = json.loads(meta['built'])
        self.assertEqual((built['cells'], built['polygons'], built['year']), (2, 2, 2025))
        self.assertEqual(built['tiles'], self.rows('SELECT count(*) FROM tile')[0][0])
        self.assertTrue(built['adapter'] and built['at'])

    def test_rebuild_and_atomic_failures(self):
        def snapshot():
            hashes = [(z, x, y, hashlib.sha256(png).digest()) for z, x, y, png in
                      self.rows('SELECT z,x,y,png FROM tile ORDER BY z,x,y')]
            return self.rows('SELECT * FROM resource ORDER BY id'), self.rows('SELECT * FROM spatial ORDER BY id'), hashes

        source = self.geojson(feature(landuse='vineyard'))
        args = '--osm-geojson', source
        self.build(*args)
        first = snapshot()
        self.build(*args)
        self.assertEqual(snapshot(), first)
        before = self.out.read_bytes()
        self.geojson(feature(landuse='orchard'))
        with mock.patch.object(os, 'replace', side_effect=OSError('publish failed')) as replace:
            with redirect_stderr(io.StringIO()), self.assertRaises((OSError, SystemExit)):
                self.build(*args)
            replace.assert_called()
        self.assertEqual(self.out.read_bytes(), before)
        self.geojson(feature(square(500000), landuse='orchard'))
        self.assertRegex(self.rejected(*args), r'(?i)WGS|longitude|latitude|coordinate|4326')
        self.assertEqual(self.out.read_bytes(), before)
        self.assertEqual(set(self.root.iterdir()), {source, self.out})
        self.assertEqual(self.rows('PRAGMA integrity_check'), [('ok',)])

    def test_refuses_a_symlink_even_to_a_valid_crop_database(self):
        source = self.geojson(feature(landuse='vineyard'))
        self.build('--osm-geojson', source)
        original = self.out.rename(self.root / 'original.sqlite')
        before = original.read_bytes()
        try:
            self.out.symlink_to(original)
        except OSError:
            # Some Windows volumes cannot create links. Supply only lstat's
            # link result there and still exercise the actual publish guard.
            lstat = Path.lstat

            def linked(path):
                if path == self.out:
                    return os.stat_result((stat.S_IFLNK,) + (0,) * 9)
                return lstat(path)

            with mock.patch.object(Path, 'lstat', linked):
                self.assertIn('linked output', self.rejected('--osm-geojson', source))
            self.assertFalse(self.out.exists())
            self.assertEqual(original.read_bytes(), before)
            return
        self.geojson(feature(landuse='orchard'))
        self.rejected('--osm-geojson', source)
        self.assertTrue(self.out.is_symlink())
        self.assertEqual(original.read_bytes(), before)

    def test_projected_crs_rejected_even_with_small_coordinates(self):
        source = self.geojson(feature(landuse='orchard'))
        doc = json.loads(source.read_text(encoding='utf-8'))
        doc['crs'] = {'type': 'name', 'properties': {'name': 'EPSG:3857'}}
        source.write_text(json.dumps(doc), encoding='utf-8')
        self.assertIn('WGS84', self.rejected('--osm-geojson', source))
        self.assertFalse(self.out.exists())

    def test_unrelated_database_is_preserved(self):
        source = self.geojson(feature(landuse='vineyard'))
        with closing(sqlite3.connect(self.out)) as db:
            db.execute('CREATE TABLE other(id INT)')
        before = self.out.read_bytes()
        self.rejected('--osm-geojson', source)
        self.assertEqual(self.out.read_bytes(), before)


if __name__ == '__main__':
    unittest.main()
