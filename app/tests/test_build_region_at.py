"""Austria's two Setup archives, search and rebuild safety. No network or PROJ needed."""
import io
import json
import sqlite3
import struct
import tempfile
import unittest
import zipfile
from contextlib import closing, redirect_stderr, redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from engine.setup import install, manifest
from tools import build_region_at as at
from tools.build_region_pt_30 import MAP_TABLES


def map_fixture(path):
    header = struct.pack('<2sBBi', b'GP', 0, 1, 4326)
    point = header + struct.pack('<BIdd', 1, 1, 16.37, 48.21)
    line = header + struct.pack('<BII4d', 1, 2, 2, 16.37, 48.21, 16.38, 48.22)
    ring = header + struct.pack('<BIII8d', 1, 3, 1, 4, 16.37, 48.21, 16.38, 48.21, 16.38, 48.22, 16.37, 48.21)
    with closing(sqlite3.connect(':memory:')) as db, zipfile.ZipFile(path, 'w') as archive:
        for table, extras in MAP_TABLES.items():
            columns = ','.join(('geom BLOB', 'name TEXT', 'fclass TEXT', *extras))
            db.execute(f'CREATE TABLE {table}({columns})')
        for table, geom, name, kind in (
                ('water_a', ring, 'See', 'water'), ('buildings_a', ring, None, 'house'),
                ('roads', line, 'Müllerstraße', 'residential'), ('places', point, 'Wien', 'national_capital'),
                ('places', point, 'Mödling', 'town'), ('pois', point, 'Südapotheke', 'pharmacy')):
            db.execute(f'INSERT INTO gis_osm_{table}_free(geom,name,fclass) VALUES (?,?,?)', (geom, name, kind))
        archive.writestr('austria.gpkg', db.serialize())


def address_fixture(path):
    with zipfile.ZipFile(path, 'w') as archive:
        archive.writestr('STRASSE.csv', '\ufeffSKZ;STRASSENNAME;ZUSTELLORT\n"002";"Müllerstraße";Wien\n')
        archive.writestr('ORTSCHAFT.csv', 'OKZ;ORTSNAME\n03;Wien,Innere Stadt\n')
        archive.writestr('ADRESSE.csv', 'SKZ;OKZ;GKZ;PLZ;HNR_ADR_ZUSAMMEN;GNRADRESSE;RW;HW;EPSG\n'
                         + ''.join(f'002;03;90001;{code};{num};{plot};16.37;48.21;31256\n'
                                   for code, num, plot in [('1010', '12 a', 0), ('1010', '7-9', 0),
                                                           ('1010', '10', 1), ('12345', '2', 0)]))


def snapshot(folder):
    return {p.relative_to(folder): p.read_bytes() for p in folder.rglob('*') if p.is_file()}


class Austria(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = Path(cls.enterClassContext(tempfile.TemporaryDirectory())).resolve()
        cls.live = cls.root / 'build'
        sources = cls.root / 'sources'
        sources.mkdir()
        for key, make in [('OSM', map_fixture), ('BEV', address_fixture)]:
            pin = getattr(at, key)
            path = sources / pin.name
            make(path)
            cls.enterClassContext(patch.object(at, key, pin._replace(size=path.stat().st_size, sha256=at.es.sha256(path))))
        cls.enterClassContext(patch.object(at, 'projections', return_value={'31256': lambda x, y: (x, y)}))
        cls.enterClassContext(patch.object(at.urllib.request, 'urlopen', side_effect=AssertionError('network')))
        with redirect_stdout(io.StringIO()) as output:
            at.fetch(cls.root)
            cls.counts = at.build(cls.root)
        cls.output = output.getvalue()
        cls.before = snapshot(cls.live)

    def test_setup_round_trip_and_search(self):
        import server
        self.assertTrue(self.output.isascii())
        self.assertEqual(self.counts['addresses'], 1)
        catalog = json.loads((self.live / at.CATALOG).read_text(encoding='utf-8'))
        control = SimpleNamespace(check=lambda: None)
        for key, filename, allowed in (
                ('maps', at.MAP_ZIP, install.map_member),
                ('address_indexes', at.ADDRESS_ZIP, lambda name, is_dir: name == at.ADDRESS)):
            entry = catalog[key][0]
            file, = entry['files']
            self.assertEqual(file['name'], filename)
            self.assertEqual(file['sha256'], at.es.sha256(self.live / filename))
            def verify_address(folder):
                self.assertEqual((folder / at.ADDRESS).stat().st_size, entry['installed_bytes'])

            lib = install.unpack(self.live / filename, self.root / 'setup', entry['installed_bytes'],
                                 control, lambda *_: None, allowed=allowed,
                                 verify=verify_address if key == 'address_indexes' else None)
            # Only a published manifest supplies download URLs.
            file['url'] = 'https://downloads.lastbook.org/maps/' + filename
        self.assertEqual(manifest.validate(catalog)['maps'][0]['kind'], 'country')
        info = install.check_map(lib)
        self.assertEqual((info['name'], info['country'], info['title']), ('eu-at', 'AT', 'Austria'))
        self.assertEqual(info['bounds'], [9.3768, 46.2198, 17.3141, 49.174])
        self.assertEqual(info['data_as_of'], '2026-11-01')
        self.assertEqual([s['day'] for s in info['sources']], ['2026-11-01', '2026-04-01'])
        for term in ('© OpenStreetMap contributors', 'ODbL 1.0', 'CC BY 4.0',
                     '© Österreichisches Adressregister, Stichtagsdaten vom 01.04.2026'):
            self.assertIn(term, info['credit'])
        self.assertEqual(set(info['files']), set(at.MAP_FILES))
        for rel in (*info['files'], at.ADDRESS):
            self.assertEqual((lib / rel).read_bytes(), (self.live / 'data' / rel).read_bytes())
            if rel.endswith('.sqlite'):
                with closing(sqlite3.connect(lib / rel)) as db:
                    self.assertEqual(db.execute('PRAGMA integrity_check').fetchall(), [('ok',)])
        with patch.object(server, 'HERE', lib), patch.object(server, 'PLACEDB', lib / at.es.GEO / 'places.sqlite'), \
                patch.object(server, 'WATERDB', lib / 'no-water.sqlite'), patch.object(server, 'home_area', return_value=None), \
                patch.object(server, 'national_mapdb', return_value=None):
            for name, alias in [('Österreich', 'Oesterreich'), ('Mödling', 'Moedling'),
                                ('Südapotheke', 'Suedapotheke'), ('Müllerstraße', 'Muellerstrasse'),
                                ('Müllerstraße 12A', 'Muellerstr. 12a Wien')]:
                for query in (name, alias):
                    with self.subTest(query=query):
                        self.assertEqual(server.places(query)[0]['name'], name)
            self.assertEqual(server.places('Wien')[0]['kind'], 'national capital')
            self.assertEqual(server.places('1010')[0]['kind'], 'postcode area')
            self.assertEqual(server.places('Wien 1010')[0]['name'], '1010')
            hit, = server.places('Muellerstrasse 12a Innere Stadt')
            self.assertEqual((hit['kind'], hit['detail']), ('Street address', '1010 Wien-Innere Stadt'))
            self.assertEqual((hit['lon'], hit['lat']), (16.37, 48.21))

    def assert_intact(self):
        self.assertEqual(snapshot(self.live), self.before)
        self.assertFalse((self.root / 'build.new').exists())
        self.assertFalse((self.root / 'build.old').exists())

    def test_refuse_damaged_source_before_build(self):
        for pin in (at.BEV, at.OSM):
            path = self.root / 'sources' / pin.name
            good = path.read_bytes()
            try:
                for broken in (good[:-1], bytes([good[0] ^ 1]) + good[1:]):
                    path.write_bytes(broken)
                    with self.assertRaisesRegex(ValueError, 'SHA-256'):
                        at.build(self.root)
                    self.assert_intact()
            finally:
                path.write_bytes(good)

    def test_database_failure(self):
        with patch.object(at.build_map, 'build', side_effect=sqlite3.OperationalError('disk full')), \
                redirect_stdout(io.StringIO()), self.assertRaisesRegex(sqlite3.OperationalError, 'disk full'):
            at.build(self.root)
        self.assert_intact()

    def test_packaging_failure(self):
        with patch.object(at, 'pack_zip', side_effect=OSError('zip failed')), \
                redirect_stdout(io.StringIO()), self.assertRaisesRegex(OSError, 'zip failed'):
            at.build(self.root)
        self.assert_intact()

    def test_wrong_bytes_even_with_correct_sizes(self):
        real_pack = at.pack_zip

        def damaged(work, filename, members, day):
            real_pack(work, filename, members, day)
            if filename == at.ADDRESS_ZIP:
                with zipfile.ZipFile(work / filename, 'w') as archive:
                    archive.writestr(at.ADDRESS, bytes((work / 'data' / at.ADDRESS).stat().st_size))

        with patch.object(at, 'pack_zip', damaged), redirect_stdout(io.StringIO()), \
                self.assertRaisesRegex(ValueError, 'Wrong archived bytes'):
            at.build(self.root)
        self.assert_intact()

    def test_swap_failure_restores_every_file(self):
        rename = Path.rename

        def fail_second_move(src, dst):
            if src == self.root / 'build.new' and dst == self.live:
                self.assertFalse(self.live.exists())
                self.assertEqual(snapshot(self.root / 'build.old'), self.before)
                raise PermissionError('busy')
            return rename(src, dst)

        with patch.object(Path, 'rename', fail_second_move), redirect_stdout(io.StringIO()), \
                self.assertRaisesRegex(PermissionError, 'busy'):
            at.build(self.root)
        self.assert_intact()

    def test_refuses_to_replace_preview_with_unexpected_files(self):
        note = self.live / 'data' / 'user-note.txt'
        note.write_text('keep me\n', encoding='utf-8')
        try:
            with patch.object(at.build_map, 'build') as convert:
                with self.assertRaisesRegex(ValueError, 'user-note.txt'):
                    at.build(self.root)
                convert.assert_not_called()
            self.assertEqual(note.read_text(encoding='utf-8'), 'keep me\n')
        finally:
            note.unlink(missing_ok=True)
        self.assert_intact()

    def test_cleanup_failure_publishes_new_build_and_retains_old(self):
        # Run in an isolated root so shared class fixtures stay untouched.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            (root / 'sources').mkdir()
            for pin in (at.OSM, at.BEV):
                (root / 'sources' / pin.name).write_bytes((self.root / 'sources' / pin.name).read_bytes())
            with redirect_stdout(io.StringIO()):
                at.build(root)
            live, old = root / 'build', root / 'build.old'
            v1 = snapshot(live)
            osm_path = root / 'sources' / at.OSM.name
            with zipfile.ZipFile(osm_path, 'a') as z:
                z.comment = b'v2 snapshot'
            new_osm = at.OSM._replace(size=osm_path.stat().st_size, sha256=at.es.sha256(osm_path))
            real_rmtree = at.shutil.rmtree

            def fail_old(path, *args, **kwargs):
                if Path(path) == old:
                    raise PermissionError('locked old preview')
                return real_rmtree(path, *args, **kwargs)

            err = io.StringIO()
            with patch.object(at, 'OSM', new_osm), patch.object(at.shutil, 'rmtree', fail_old), \
                    redirect_stdout(io.StringIO()), redirect_stderr(err):
                counts = at.build(root)
            self.assertEqual(counts['retained_old'], 'build.old')
            self.assertIn('locked old preview', counts['cleanup_error'])
            self.assertIn('published new build', err.getvalue())
            self.assertTrue(err.getvalue().isascii())
            v2 = snapshot(live)
            self.assertNotEqual(v2, v1)
            self.assertEqual(snapshot(old), v1)
            with patch.object(at, 'OSM', new_osm), self.assertRaisesRegex(ValueError, 'build.old'):
                at.build(root)
            self.assertEqual(snapshot(live), v2)
