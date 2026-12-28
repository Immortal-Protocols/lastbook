"""Offline Greater London map, search and rebuild regressions."""
import hashlib
import json
import sqlite3
import struct
import tempfile
import unittest
import zipfile
from contextlib import closing
from pathlib import Path
from unittest import mock

from engine.setup import install
from tools import build_region_gb_london as gb


def london_extract(path):
    """The GeoPackage tables read by build_map, including a point, a line and a polygon."""
    header = b'GP\x00\x01' + struct.pack('<i', 4326)
    a = struct.pack('<dd', -0.14, 51.50)
    b = struct.pack('<dd', -0.13, 51.51)
    c = struct.pack('<dd', -0.14, 51.51)
    point = header + struct.pack('<BI', 1, 1) + a
    line = header + struct.pack('<BII', 1, 2, 2) + a + b
    area = header + struct.pack('<BIII', 1, 3, 1, 4) + a + b + c + a
    with closing(sqlite3.connect(path)) as db, db:
        for layer in ('water_a', 'natural_a', 'landuse_a', 'protected_areas_a', 'waterways', 'railways',
                      'roads', 'buildings_a', 'places', 'pois', 'pois_a', 'natural'):
            db.execute(f'CREATE TABLE gis_osm_{layer}_free(geom, fclass, name, ref, population)')
        db.execute("INSERT INTO gis_osm_places_free VALUES (?, 'city', 'London', NULL, 400000)", (point,))
        db.execute("INSERT INTO gis_osm_roads_free VALUES (?, 'primary', 'High Street', NULL, NULL)", (line,))
        db.execute("INSERT INTO gis_osm_buildings_a_free VALUES (?, 'house', NULL, NULL, NULL)", (area,))
        db.execute("INSERT INTO gis_osm_water_a_free VALUES (?, 'water', 'Pond', NULL, NULL)", (area,))
        db.execute("INSERT INTO gis_osm_pois_free VALUES (?, 'pharmacy', 'Renée Pharmacy', NULL, NULL)", (point,))


def open_name(name, region):
    fields = [''] * 34
    fields[2] = name
    fields[6:10] = ['transportNetwork', 'Named Road', '529090', '179645']
    fields[16], fields[18], fields[21], fields[27] = 'SW1A', 'London', 'Westminster', region
    return ','.join(fields) + '\r\n'


def sources(folder):
    folder.mkdir()
    gpkg = folder.parent / 'greater-london.gpkg'
    london_extract(gpkg)
    with zipfile.ZipFile(folder / gb.OSM, 'w') as archive:
        archive.write(gpkg, gpkg.name)
    with zipfile.ZipFile(folder / gb.POSTCODES, 'w') as archive:
        archive.writestr('Data/CSV/sw.csv', '"SW1A 1AA",10,529090,179645,E92000001,,,,E09000033,\r\n'
                         '"SW1A 9ZZ",10,529090,179645,E92000001,,,,E07000001,\r\n')
        archive.writestr('Data/CSV/ec.csv', '"EC1A 1BB",10,531073,182317,E92000001,,,,E09000019,\r\n')
    with zipfile.ZipFile(folder / gb.NAMES, 'w') as archive:
        archive.writestr('Data/TQ28.csv', open_name('Café Road', 'London') + open_name('Elsewhere', 'South East'))
    return {p.name: {**gb.SOURCES[p.name], 'size': p.stat().st_size, 'sha256': hashlib.sha256(p.read_bytes()).hexdigest()}
            for p in folder.iterdir()}


def snapshot(folder):
    return {p.relative_to(folder): p.read_bytes() for p in folder.rglob('*') if p.is_file()}


class LondonMap(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.work = self.root / 'build'
        self.archive = self.work / 'Lastbook-Map-GB-LND.zip'
        self.catalog = self.work / 'manifest-v1.json'
        self.enterContext(mock.patch.dict(gb.SOURCES, sources(self.root / 'sources')))
        self.enterContext(mock.patch('socket.create_connection', side_effect=AssertionError('network')))
        # Known grid points let this run without the optional build dependency.
        xy = {(529090, 179645): (-0.14159, 51.50101), (531073, 182317): (-0.112, 51.525)}
        self.convert = self.enterContext(mock.patch.object(gb, 'grid_converter', return_value=lambda e, n: xy[e, n]))

    def test_setup_round_trip_and_credits(self):
        gb.build(self.root)
        entry, = json.loads(self.catalog.read_text(encoding='utf-8'))['maps']
        self.assertEqual(entry['id'], 'GB-LND')
        file, = entry['files']
        self.assertEqual(file['name'], self.archive.name)
        self.assertEqual(file['size'], self.archive.stat().st_size)
        self.assertEqual(file['sha256'], hashlib.sha256(self.archive.read_bytes()).hexdigest())
        lib = install.unpack(self.archive, self.root / 'unpacked', entry['installed_bytes'],
                             mock.Mock(), lambda *_: None, allowed=install.map_member)
        info = install.check_map(lib)
        self.assertEqual((info['name'], info['title'], info['country']), ('GB-LND', 'Greater London', 'GB'))
        self.assertEqual(info['sources'], gb.SOURCES)
        for credit in ('© OpenStreetMap contributors', 'ODbL', 'Open Government Licence v3.0', gb.ODBL, gb.OGL,
                       'Contains Ordnance Survey data © Crown copyright and database right 2026.',
                       'Contains OS data © Crown Copyright and database rights 2026.',
                       'Contains Royal Mail data © Royal Mail copyright and database right 2026.',
                       'Contains National Statistics data © Crown copyright and database right 2026.'):
            self.assertIn(credit, info['credit'])
        self.assertEqual(info['bytes'], sum(info['files'].values()))
        self.assertEqual(entry['installed_bytes'], info['bytes'] + (lib / 'map-set.json').stat().st_size)
        self.assertEqual(snapshot(lib), {Path(rel): (self.work / 'data' / rel).read_bytes()
                                         for rel in (*info['files'], 'map-set.json')})
        for name in ('map', 'national', 'places'):
            with closing(sqlite3.connect(lib / 'derived' / 'geo' / f'{name}.sqlite')) as db:
                self.assertEqual(db.execute('PRAGMA integrity_check').fetchall(), [('ok',)])

    def test_app_search_both_postcode_spellings_and_accents(self):
        import server
        gb.build(self.root)
        data = self.work / 'data'
        geo = data / 'derived' / 'geo'
        with mock.patch.multiple(server, HERE=data, PLACEDB=geo / 'places.sqlite', WATERDB=geo / 'water.sqlite',
                                 _pack={}, home_area=lambda: None, national_mapdb=lambda: None):
            for code, expected in [('SW1A 1AA', (-0.14159, 51.50101)), ('EC1A 1BB', (-0.112, 51.525))]:
                for query in (code, code.replace(' ', '').lower()):
                    with self.subTest(query=query):
                        hit, = server.places(query)
                        self.assertEqual((hit['name'], hit['kind'], hit['onMap']), (code, 'postcode', True))
                        self.assertEqual((hit['lon'], hit['lat']), expected)
            for original, folded in [('Renée Pharmacy', 'Renee Pharmacy'), ('Café Road', 'Cafe Road')]:
                for query in (original, folded):
                    self.assertEqual([p['name'] for p in server.places(query)], [original])
            self.assertEqual(server.places('SW1A9ZZ'), [])
            self.assertEqual(server.places('Elsewhere'), [])

    def test_bad_size_and_same_size_corruption_are_refused_before_build(self):
        path = self.root / 'sources' / gb.POSTCODES
        raw = path.read_bytes()
        for damage, reason in [(raw[:-1], 'size'), (b'X' + raw[1:], 'SHA-256')]:
            path.write_bytes(damage)
            with mock.patch.object(gb, 'build_databases') as build, self.assertRaisesRegex(ValueError, reason):
                gb.build(self.root)
            build.assert_not_called()
            self.assertFalse(self.work.exists())

    def test_tampered_catalog_is_refused(self):
        gb.build(self.root)
        catalog = json.loads(self.catalog.read_text(encoding='utf-8'))
        catalog['maps'][0]['files'][0]['sha256'] = '0' * 64
        self.catalog.write_text(json.dumps(catalog), encoding='utf-8')
        with self.assertRaises(ValueError):
            gb.validate(self.work)

    def test_changed_member_is_refused_even_with_a_matching_catalog(self):
        gb.build(self.root)
        with zipfile.ZipFile(self.archive) as z:
            members = {name: z.read(name) for name in z.namelist()}
        members['derived/geo/socal-cells.json'] = b'{}'  # same size as []
        with zipfile.ZipFile(self.archive, 'w') as z:
            for name, data in members.items():
                z.writestr(name, data)
        catalog = json.loads(self.catalog.read_text(encoding='utf-8'))
        catalog['maps'][0]['files'][0].update(size=self.archive.stat().st_size,
                                              sha256=hashlib.sha256(self.archive.read_bytes()).hexdigest())
        self.catalog.write_text(json.dumps(catalog), encoding='utf-8')
        with self.assertRaises(ValueError):
            gb.validate(self.work)

    def test_rebuild_keeps_previous_data_zip_and_catalog_on_each_failure(self):
        gb.build(self.root)
        before = snapshot(self.work)
        self.convert.return_value = lambda e, n: (-0.14, 51.50)  # distinguish a partial replacement
        rename = Path.rename

        def fail_after_backup(path, target):
            if path == self.root / 'build.new' and target == self.work:
                self.assertEqual(snapshot(self.root / 'build.old'), before)
                raise OSError('injected swap failure')
            return rename(path, target)

        for stage, failure in [('database', mock.patch.object(gb, 'build_databases', side_effect=OSError('injected DB'))),
                               ('zip', mock.patch.object(gb, 'package', side_effect=OSError('injected ZIP'))),
                               ('swap', mock.patch.object(Path, 'rename', fail_after_backup))]:
            with self.subTest(stage=stage):
                with failure, self.assertRaisesRegex(OSError, 'injected'):
                    gb.build(self.root)
                self.assertEqual(snapshot(self.work), before)
                gb.validate(self.work)
