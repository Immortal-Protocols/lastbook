"""Offline Estonia pilot checks. The end-to-end fixtures use the builder's pyosmium."""
from contextlib import closing, redirect_stderr
import importlib.util
import io
from pathlib import Path
import shutil
import sqlite3
import stat
import struct
import tempfile
import threading
import unittest
from unittest import mock
import zipfile

from engine.setup import install
from tools import build_pilot_ee as ee


class Coverage(unittest.TestCase):
    def test_est97_control_points(self):
        # Independent EPSG:4326 -> EPSG:3301 values from PROJ (always_xy).
        for lon, lat, east, north in ((24.7572693, 59.437242, 542971.272, 6589065.579),
                                      (28.1919315, 59.3767458, 738142.445, 6589527.168),
                                      (22.4849207, 58.2527693, 411052.478, 6457892.243)):
            x, y = ee.project(lon, lat)
            self.assertAlmostEqual(x, east, delta=.001)
            self.assertAlmostEqual(y, north, delta=.001)

    def test_hole_and_offshore_piece(self):
        mask = ee.CountyMask()
        for lon, radius in ((24, 2000), (24, 500), (25, 100)):
            mask.ring('71', square(lon, 59, radius))
        self.assertIsNone(mask.county(24, 59))
        self.assertEqual(mask.county(24.02, 59), '71')
        self.assertIsNone(mask.county(24.5, 59))
        self.assertEqual(mask.county(25, 59), '71')

    def test_only_backup_requires_restoration_even_with_interrupted_staging(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            old = root / 'build.old'
            old.mkdir()
            (old / 'keep').write_bytes(b'only copy')
            for staged in (False, True):
                if staged:
                    (root / 'build.new').mkdir()
                with self.assertRaisesRegex(ValueError, 'restore build.old/ to build/'):
                    ee.build(None, None, root)
                self.assertEqual((old / 'keep').read_bytes(), b'only copy')
                self.assertFalse((root / 'build').exists())

    def test_wrong_size_and_same_size_wrong_digest(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / 'source'
            path.write_bytes(b'good')
            with mock.patch.dict(ee.PBF, bytes=4, sha256=ee.sha256(path)):
                for damaged in (b'bad', b'bad!'):
                    path.write_bytes(damaged)
                    with self.assertRaisesRegex(ValueError, 'SHA-256'):
                        ee.build(path, None, root)
                    self.assertFalse((root / 'build.new').exists())


def square(lon, lat, radius):
    x, y = ee.project(lon, lat)
    return [(x + i * radius, y + j * radius) for i, j in
            ((-1, -1), (-1, 1), (1, 1), (1, -1), (-1, -1))]


def fixture(osm, counties):
    """One small square per county. Synthetic coordinates deliberately differ from real places."""
    centers = {code: (22 + i * .3, 58.5) for i, code in enumerate(ee.CODES)}
    shp = bytearray(100)
    dbf = bytearray(129)
    struct.pack_into('<IHH', dbf, 4, len(centers), 129, 113)
    nodes = []

    def node(lon, lat, **tags):
        body = ''.join(f'<tag k="{k}" v="{v}"/>' for k, v in tags.items())
        nodes.append(f'<node id="{len(nodes)+1}" lat="{lat}" lon="{lon}">{body}</node>')

    for i, (code, (lon, lat)) in enumerate(centers.items(), 1):
        dbf.extend(b' ' * 101 + b'00' + code.encode() + b'20261101')
        ring = square(lon, lat, 1000)
        xs, ys = zip(*ring)
        record = struct.pack('<i4diii', 5, min(xs), min(ys), max(xs), max(ys), 1, len(ring), 0)
        record += b''.join(struct.pack('<dd', *point) for point in ring)
        shp.extend(struct.pack('>ii', i, len(record) // 2) + record)
        node(lon, lat, place='village', name='Village ' + code)
        node(lon, lat, amenity='pharmacy')
    with zipfile.ZipFile(counties, 'w') as archive:
        archive.writestr('maakond.shp', shp)
        archive.writestr('maakond.dbf', dbf)
        archive.writestr('maakond.prj', 'AUTHORITY["EPSG",3301]')
    for name, (kind, code) in ee.CHECKS.items():
        extra = {'name:zh': '纳尔瓦', 'name:ru': 'Нарва'} if name == 'Narva' else {}
        node(*centers[code], place=kind, name=name, **extra)
    node(*centers['84'], place='hamlet', name='Kuressaare')
    node(*centers['79'], place='hamlet', name='Kardla')
    node(*centers['87'], place='village', name='Sänna', **{'name:vro': 'Sännä'})
    node(*centers['56'], place='village', name='Aulepa', **{'name:sv': 'Dirslätt'})
    node(*centers['71'], place='hamlet', name='Šokolaadižürii')
    node(*centers['71'], place='hamlet', name='Mööda')
    node(*centers['71'], amenity='pharmacy')
    node(22.15, 58.5, place='town', name='Outside')
    node(22.15, 58.5, amenity='police')
    osm.write_bytes(('<osm version="0.6">' + ''.join(nodes) + '</osm>').encode())


@unittest.skipUnless(importlib.util.find_spec('osmium'), 'needs the osmium build dependency')
class Pilot(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Build once. Give each destructive test its own isolated copy.
        cls.template = Path(cls.enterClassContext(tempfile.TemporaryDirectory()))
        cls.osm = cls.template / 'tiny.osm'
        cls.counties = cls.template / 'counties.zip'
        fixture(cls.osm, cls.counties)
        for path, pin in ((cls.osm, ee.PBF), (cls.counties, ee.COUNTIES)):
            cls.enterClassContext(mock.patch.dict(pin, bytes=path.stat().st_size, sha256=ee.sha256(path)))
        ee.build(cls.osm, cls.counties, cls.template)
        cls.before = ee.snapshot(cls.template / 'build')

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.live = self.root / 'build'
        self.old = self.root / 'build.old'
        shutil.copytree(self.template / 'build', self.live)

    def build(self):
        return ee.build(self.osm, self.counties, self.root)

    def test_round_trip_and_search(self):
        entry = ee.validate(self.live)
        self.assertFalse(entry['available'])
        data = install.unpack(self.live / ee.ARCHIVE, self.root / 'unpacked', entry['installed_bytes'],
                              mock.Mock(), lambda *_: None, allowed=install.map_member)
        info = install.check_map(data)
        self.assertEqual(info['name'], 'EE')
        self.assertEqual(info['data_as_of'], '2026-12-27')
        self.assertIn('© OpenStreetMap contributors', info['credit'])
        self.assertIn('Maa- ja Ruumiamet 01.11.2026', info['credit'])
        self.assertEqual(info['sources']['counties']['licence'], 'MaRu-MTP')
        self.assertNotEqual(info['bounds'], info['sources']['osm']['envelope'])
        self.assertIn('347,956', str(info['notes']))
        self.assertIn('not official Rescue Board', str(info['notes']))
        audit = info['coverage']
        self.assertEqual(audit['features'], 0)
        self.assertEqual(len(audit['counties']), 15)
        self.assertEqual(audit['checks']['Kuressaare']['kind'], 'town')
        self.assertEqual(audit['places']['outside_counties'], 1)
        self.assertEqual(audit['poi']['outside_counties'], 1)
        self.assertEqual(audit['poi']['duplicates'], 1)
        for rel in ee.MEMBERS:
            self.assertEqual(ee.sha256(data / rel), self.before['data/' + rel])
        with closing(sqlite3.connect(data / ee.DATABASES[1])) as db:
            self.assertEqual(db.execute('PRAGMA integrity_check').fetchall(), [('ok',)])
            self.assertEqual(db.execute('SELECT cls,count(*) FROM poi GROUP BY cls').fetchall(), [('pharmacy', 15)])
            for table in ('feat', 'feat_idx'):
                self.assertEqual(db.execute(f'SELECT count(*) FROM {table}').fetchone(), (0,))
            self.assertIn('poi_key', [row[1] for row in db.execute('PRAGMA index_list(poi)')])
        with closing(sqlite3.connect(data / ee.DATABASES[0])) as db:
            self.assertEqual(db.execute('PRAGMA integrity_check').fetchall(), [('ok',)])
            self.assertFalse(db.execute("SELECT 1 FROM place WHERE name='Outside'").fetchall())
            pairs = [('Parnu', 'Pärnu'), ('Voru', 'Võru'), ('Kardla', 'Kärdla'), ('Polva', 'Põlva'),
                     ('Johvi', 'Jõhvi'), ('Mooda', 'Mööda'), ('Sokolaadizurii', 'Šokolaadižürii'),
                     ('Нарва', 'Narva'), ('纳尔瓦', 'Narva'), ('Dirslätt', 'Aulepa'), ('Sännä', 'Sänna')]
            for query, name in pairs + [(name, name) for name in ee.CHECKS]:
                for term in (query, name):
                    rows = db.execute('SELECT name FROM place_fts WHERE place_fts MATCH ?', (term,)).fetchall()
                    self.assertIn((name,), rows, term)
        self.build()
        self.assertEqual(ee.snapshot(self.live), self.before)

    def test_server_ranks_exact_matches_with_poi_only_national_database(self):
        import server

        data = self.live / 'data'
        # Isolate the server's cached connection and close it before Windows removes the fixture.
        with mock.patch.multiple(server, HERE=data, PLACEDB=data / ee.DATABASES[0],
                                 WATERDB=data / 'no-water.sqlite', _tls=threading.local(), _pack={}):
            with closing(server.national_mapdb()) as national:
                self.assertIsNotNone(national)
                for query, name, kind in [('Muhu', 'Muhu', 'island'), ('Kuressaare', 'Kuressaare', 'town'),
                                          ('Kardla', 'Kärdla', 'town'), ('Mööda', 'Mööda', 'hamlet')]:
                    with self.subTest(query=query):
                        hits = server.places(query, near=(58.5, 23))
                        self.assertIn((name, kind), [(hit['name'], hit['kind']) for hit in hits])

    def test_database_zip_and_swap_failures(self):
        rename = Path.rename

        def fail_swap(path, dest):
            if path.name == 'build.new':
                raise OSError('swap')
            return rename(path, dest)

        for point in ('databases', 'pack', 'swap'):
            patch = (mock.patch.object(Path, 'rename', fail_swap) if point == 'swap'
                     else mock.patch.object(ee, point, side_effect=OSError(point)))
            with self.subTest(point=point), patch, self.assertRaisesRegex(OSError, point):
                self.build()
            self.assertEqual(ee.snapshot(self.live), self.before)
            self.assertFalse(self.old.exists())
            self.assertFalse((self.root / 'build.new').exists())

    def test_mid_build_and_existing_personal_file(self):
        personal = self.live / 'data/derived/geo/notes.txt'
        pack = ee.pack

        def add_note(stage):
            pack(stage)
            personal.write_bytes(b'mine')

        with mock.patch.object(ee, 'pack', add_note), self.assertRaisesRegex(ValueError, 'Unexpected'):
            self.build()
        with mock.patch.object(ee, 'extract') as extract, self.assertRaisesRegex(ValueError, 'Unexpected'):
            self.build()
        extract.assert_not_called()
        self.assertEqual(personal.read_bytes(), b'mine')
        personal.unlink()
        self.assertEqual(ee.snapshot(self.live), self.before)

    def test_bad_county_pin_and_missing_island_leave_live_intact(self):
        with mock.patch.dict(ee.COUNTIES, sha256='0' * 64), self.assertRaisesRegex(ValueError, 'SHA-256'):
            ee.verify(self.counties, ee.COUNTIES)
        reader = ee.extract(self.osm)
        reader.places = [row for row in reader.places if row[0] != 'Muhu']
        with mock.patch.object(ee, 'extract', return_value=reader), self.assertRaisesRegex(ValueError, 'Muhu'):
            self.build()
        self.assertEqual(ee.snapshot(self.live), self.before)

    def test_valid_zip_with_changed_member_is_rejected(self):
        pack = ee.pack

        def damaged(stage):
            pack(stage)
            path = stage / ee.ARCHIVE
            with zipfile.ZipFile(path, 'w') as archive:
                for rel in ee.MEMBERS:
                    content = (stage / 'data' / rel).read_bytes()
                    archive.writestr(rel, content if rel != 'map-set.json' else b'!' + content[1:])

        with mock.patch.object(ee, 'pack', damaged), self.assertRaisesRegex(ValueError, 'ZIP members'):
            self.build()
        self.assertEqual(ee.snapshot(self.live), self.before)

    def test_modified_library_unexpected_directory_and_changed_database(self):
        for path in (self.live / ee.PREVIEW, self.live / 'data/derived/geo/places.sqlite'):
            original = path.read_bytes()
            modified = b'x' * len(original)
            path.write_bytes(modified)
            with self.assertRaises(ValueError):
                self.build()
            self.assertEqual(path.read_bytes(), modified)
            path.write_bytes(original)
        (self.live / 'empty').mkdir()
        with self.assertRaisesRegex(ValueError, 'Unexpected'):
            self.build()
        self.assertTrue((self.live / 'empty').is_dir())

    def test_link_refused_before_and_during_rebuild(self):
        catalog = self.live / ee.PREVIEW
        external = self.root / 'external'
        external.write_bytes(catalog.read_bytes())
        pack = ee.pack

        def link(stage):
            pack(stage)
            catalog.unlink()
            try:
                catalog.symlink_to(external)
            except OSError:
                # exFAT cannot create a symlink. Inject its lstat result at the same path.
                catalog.write_bytes(external.read_bytes())
                original = Path.lstat

                def lstat(path):
                    if path == catalog:
                        return mock.Mock(st_mode=stat.S_IFLNK, st_file_attributes=0)
                    return original(path)

                self.enterContext(mock.patch.object(Path, 'lstat', lstat))

        with mock.patch.object(ee, 'pack', link), self.assertRaisesRegex(ValueError, 'Link'):
            self.build()
        with self.assertRaisesRegex(ValueError, 'Link'):
            self.build()
        self.assertTrue(catalog.exists())
        self.assertEqual(external.read_bytes(), b'[]\n')

    def test_cleanup_warning_retains_backup_and_blocks_rebuild(self):
        err = io.StringIO()
        # Alter the fixture's POI class to distinguish the new and previous builds.
        reader = ee.extract(self.osm)
        reader.pois = [('hospital', *row[1:]) for row in reader.pois]
        with mock.patch.object(ee, 'extract', return_value=reader), redirect_stderr(err), \
                mock.patch.object(shutil, 'rmtree', side_effect=OSError('Võru locked')):
            result = self.build()
        self.assertTrue(result['retained_old'])
        self.assertIn('locked', result['cleanup_error'])
        self.assertIn('build.old', err.getvalue())
        self.assertTrue(err.getvalue().isascii())
        self.assertEqual(ee.snapshot(self.old), self.before)
        self.assertNotEqual(ee.snapshot(self.live), self.before)
        ee.validate(self.live)
        with self.assertRaisesRegex(ValueError, 'build.old'):
            self.build()
        self.assertEqual(ee.snapshot(self.old), self.before)
