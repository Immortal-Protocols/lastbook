"""Offline Oslo pilot checks, using two tiny synthetic Geonorge archives."""
import csv
import hashlib
import io
import json
import sqlite3
import stat
import tempfile
import unittest
import zipfile
from contextlib import closing, redirect_stderr
from dataclasses import replace
from pathlib import Path
from unittest import mock

from tools import build_pilot_no_oslo as pilot


def addresses():
    out = io.StringIO()
    rows = csv.writer(out, delimiter=';')
    rows.writerow('kommunenummer adressetype adressenavn nummer bokstav adresseTekst '
                  'EPSG-kode Nord Øst postnummer poststed adresseId uuidAdresse'.split())
    # Even the 3205 control has coordinates inside Oslo and a matching postal town.
    for i, (municipality, street, number, letter, postcode) in enumerate((
            ('0301', 'Gråkamveien', '12', 'B', '0779'),
            ('0301', 'Gråkamveien', '12', '', '0779'),
            ('0301', 'Bærumsveien', '8', '', '0001'),
            ('0301', 'Økernveien', '4', '', '1295'),
            ('0301', 'Áčđŋšŧž', '3', '', '0154'),
            ('0301', 'Näätämö', '6', '', '0154'),
            ('0301', '', '', '', '0978'),
            ('3205', 'Storgata', '12', 'B', '2000'),
    ), 1):
        kind = 'vegadresse' if street else 'matrikkeladresse'
        label = f'{street} {number}{letter}' if street else '96/100-1'
        rows.writerow([municipality, kind, street, number, letter, label, '4258', '59.91', '10.75',
                       postcode, 'OSLO', str(i), f'00000000-0000-4000-8000-{i:012d}'])
    return out.getvalue()


def counties(oslo_date='20261204'):
    west, south, east, north = 10.489165, 59.809311, 10.951389, 60.135106
    ring = [[west, south], [east, south], [east, north], [west, north], [west, south]]
    features = [
        {'type': 'Feature', 'geometry': {'type': 'Polygon', 'coordinates': [ring]},
         'properties': {'objtype': 'Fylke', 'fylkesnummer': code, 'fylkesnavn': name, 'gyldigFra': date}}
        for code, name, date in (('03', 'Oslo', oslo_date), ('18', 'Nordland', '20270101'),
                                 ('50', 'Trøndelag', '20270101'))]
    return json.dumps({'type': 'FeatureCollection', 'crs': {'properties': {'name': 'EPSG:4258'}},
                       'features': features})


class OsloPilot(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.live = self.root / 'build'
        self.db = self.live / pilot.DB
        (self.root / 'source').mkdir()
        self.pin('ADDRESSES', addresses())
        self.pin('COUNTIES', counties())
        self.patch('EXPECTED', (6, 1))

    def patch(self, key, value):
        patcher = mock.patch.object(pilot, key, value)
        patcher.start()
        self.addCleanup(patcher.stop)

    def pin(self, key, text):
        pin = getattr(pilot, key)
        path = self.root / 'source' / Path(pin.url).name
        member = path.stem + ('/matrikkelenAdresse.csv' if key == 'ADDRESSES' else '.geojson')
        with zipfile.ZipFile(path, 'w') as archive:
            archive.writestr(member, text.encode('utf-8-sig'))
        data = path.read_bytes()
        self.patch(key, replace(pin, size=len(data), sha256=hashlib.sha256(data).hexdigest()))

    def test_only_0301_with_separate_parcel_identifiers_and_repeatable_output(self):
        pilot.build(self.root)
        pilot.check(self.root)
        before = self.db.read_bytes()
        with closing(sqlite3.connect(self.db)) as db:
            self.assertEqual(db.execute('PRAGMA integrity_check').fetchall(), [('ok',)])
            meta = dict(db.execute('SELECT key,value FROM meta'))
            self.assertIn('Kartverket', meta['source'])
            self.assertEqual(meta['source_sha256'], pilot.ADDRESSES.sha256)
            self.assertEqual(meta['data_as_of'], '2026-12-25')
            self.assertEqual(meta['boundary_reference'], '2027-01-01')
            self.assertEqual(meta['boundary_sha256'], pilot.COUNTIES.sha256)
            self.assertEqual(meta['oslo_valid_from'], '2026-12-04')
            self.assertIn('© Kartverket', meta['credit'])
            self.assertIn('https://creativecommons.org/licenses/by/4.0/', meta['credit'])
            self.assertEqual(meta['norm'], 'no-1')
            self.assertEqual((meta['street_count'], meta['cadastral_count']), ('6', '1'))
            self.assertEqual(db.execute('SELECT DISTINCT municipality FROM addr').fetchall(), [('0301',)])
            self.assertEqual(db.execute('SELECT count(*), count(DISTINCT uuidAdresse) FROM addr').fetchone(), (6, 6))
            self.assertEqual(db.execute('SELECT adresseTekst, zip FROM cadastral').fetchall(), [('96/100-1', '0978')])
            self.assertEqual(db.execute("SELECT lat, lon, uuidAdresse FROM addr WHERE num='12B'").fetchall(),
                             [(59.91, 10.75, '00000000-0000-4000-8000-000000000001')])
            self.assertEqual(pilot.search(db, 'Storgata 12B'), [])
            self.assertEqual(pilot.search(db, '96/100-1'), [])
        pilot.build(self.root)
        self.assertEqual(self.db.read_bytes(), before)

    def test_offline_street_spellings_and_exact_number_filters(self):
        pilot.build(self.root)
        with closing(sqlite3.connect(self.db)) as db:
            for street, number, postcode, variants in (
                    ('Gråkamveien', '12B', '0779', ('Graakamveien', 'Grakamveien', 'Gra\u030akamveien')),
                    ('Bærumsveien', '8', '0001', ('Baerumsveien', 'Barumsveien')),
                    ('Økernveien', '4', '1295', ('Oekernveien', 'Okernveien')),
                    ('Áčđŋšŧž', '3', '0154', ('Acdnstz', 'ÁČĐŊŠŦŽ')),
                    ('Näätämö', '6', '0154', ('Naatamo',))):
                for typed in (street, *variants):
                    with self.subTest(typed=typed):
                        hits = pilot.search(db, f'{typed} {number}, {postcode} Oslo')
                        self.assertEqual([(h['street'], h['num'], h['zip']) for h in hits],
                                         [(street, number, postcode)])
            self.assertEqual([h['num'] for h in pilot.search(db, 'Gråkamveien 12 B')], ['12B'])
            self.assertEqual([h['num'] for h in pilot.search(db, 'Gråkamveien 12')], ['12'])
            self.assertEqual(pilot.search(db, 'Gråkamveien 12A'), [])
            self.assertEqual(pilot.search(db, 'Gråkamveien 12B, 1295 Oslo'), [])
            self.assertEqual(pilot.search(db, 'Gråkamveien 12B, 0779 Hagan'), [])
            self.assertEqual([h['street'] for h in pilot.search(db, '0001 Oslo')], ['Bærumsveien'])
            self.assertEqual(pilot.search(db, 'Gråkamveien 12B H0201'), [])

    def test_exact_street_precedes_folded_homograph(self):
        self.pin('ADDRESSES', addresses().replace('Økernveien', 'Barumsveien'))
        pilot.build(self.root)
        with closing(sqlite3.connect(self.db)) as db:
            self.assertEqual([h['street'] for h in pilot.search(db, 'Barumsveien')],
                             ['Barumsveien', 'Bærumsveien'])
            self.assertEqual([h['street'] for h in pilot.search(db, 'Bærumsveien')], ['Bærumsveien'])

    def test_new_boundary_date_in_oslo_is_not_the_verified_snapshot(self):
        self.pin('COUNTIES', counties('20270101'))
        with self.assertRaises(ValueError):
            pilot.build(self.root)
        self.assertFalse(self.live.exists())

    def test_refuse_unknown_type_invalid_point_or_uuid_shared_with_cadastral_row(self):
        for original, invalid in (('matrikkeladresse', 'unknown'), ('59.91', '10.75'),
                                  ('-000000000007', '-000000000001')):
            with self.subTest(original=original):
                self.pin('ADDRESSES', addresses().replace(original, invalid))
                with self.assertRaises(ValueError):
                    pilot.build(self.root)
                self.assertFalse(self.live.exists())
                self.assertFalse((self.root / 'build.new').exists())

    def test_same_size_wrong_digest_for_either_archive_preserves_build(self):
        pilot.build(self.root)
        before = self.db.read_bytes()
        for path in (self.root / 'source').glob('*.zip'):
            data = path.read_bytes()
            path.write_bytes(data[:-1] + bytes([data[-1] ^ 1]))
            with self.subTest(path=path), self.assertRaises(ValueError):
                pilot.build(self.root)
            self.assertEqual(self.db.read_bytes(), before)
            path.write_bytes(data)

    def test_failed_live_pin_leaves_both_cached_files_alone(self):
        source = self.root / 'source'
        original = {p.name: p.read_bytes() for p in source.iterdir()}

        def download(url, path):
            payload = original[path.name]
            path.write_bytes(payload if url == pilot.ADDRESSES.url else payload[:-1])

        with mock.patch.object(pilot, 'download', side_effect=download), self.assertRaises(ValueError):
            pilot.fetch(self.root)
        self.assertEqual({p.name: p.read_bytes() for p in source.iterdir()}, original)

    def test_failed_build_and_invalid_staged_metadata_preserve_live_database(self):
        pilot.build(self.root)
        before = self.db.read_bytes()
        build_db = pilot.build_db

        def corrupt(*args, **kwargs):
            result = build_db(*args, **kwargs)
            with closing(sqlite3.connect(self.root / 'build.new' / pilot.DB)) as db:
                db.execute("DELETE FROM meta WHERE key='source_sha256'")
                db.commit()
            return result

        for failure, error in ((sqlite3.OperationalError('disk full'), sqlite3.OperationalError), (corrupt, ValueError)):
            with mock.patch.object(pilot, 'build_db', side_effect=failure), self.assertRaises(error):
                pilot.build(self.root)
            self.assertEqual(self.db.read_bytes(), before)
            self.assertFalse((self.root / 'build.new').exists())

    def test_second_rename_failure_restores_previous_database(self):
        pilot.build(self.root)
        before = self.db.read_bytes()
        rename = Path.rename

        def fail_swap(path, target):
            if path == self.root / 'build.new' and target == self.live:
                self.assertTrue((self.root / 'build.old' / pilot.DB).is_file())
                raise OSError('swap refused')
            return rename(path, target)

        with mock.patch.object(Path, 'rename', fail_swap), self.assertRaisesRegex(OSError, 'swap refused'):
            pilot.build(self.root)
        self.assertEqual(self.db.read_bytes(), before)
        self.assertFalse((self.root / 'build.old').exists())

    def test_refuse_personal_files_and_empty_directories_before_staging(self):
        pilot.build(self.root)
        extra = self.db.parent / 'notes.txt'
        extra.write_bytes(b'keep')
        with mock.patch.object(pilot, 'build_db') as write, self.assertRaises(ValueError):
            pilot.build(self.root)
        write.assert_not_called()
        self.assertEqual(extra.read_bytes(), b'keep')
        extra.unlink()
        extra.mkdir()
        with self.assertRaises(ValueError):
            pilot.build(self.root)
        self.assertTrue(extra.is_dir())

    def test_refuse_modified_output_and_interrupted_staging(self):
        pilot.build(self.root)
        stage = self.root / 'build.new'
        stage.mkdir()
        with self.assertRaises(ValueError):
            pilot.build(self.root)
        stage.rmdir()
        self.db.write_bytes(b'personal file')
        with self.assertRaises(ValueError):
            pilot.build(self.root)
        self.assertEqual(self.db.read_bytes(), b'personal file')

    def test_refuse_symlink_even_at_expected_database_path(self):
        pilot.build(self.root)
        target = self.db.rename(self.root / 'personal.sqlite')
        try:
            self.db.symlink_to(target)
        except OSError:
            # Windows may deny link creation. Supply just the link mode the OS would report.
            target.rename(self.db)
            lstat = Path.lstat

            def link_mode(path):
                return mock.Mock(st_mode=stat.S_IFLNK) if path == self.db else lstat(path)

            with mock.patch.object(Path, 'lstat', link_mode):
                with self.assertRaisesRegex(ValueError, 'link'):
                    pilot.build(self.root)
            return
        with self.assertRaises(ValueError):
            pilot.build(self.root)
        self.assertTrue(self.db.is_symlink())
        self.assertTrue(target.is_file())

    def test_recheck_live_files_after_staging(self):
        pilot.build(self.root)
        extra = self.live / 'notes.txt'
        build_db = pilot.build_db

        def add_personal_file(*args, **kwargs):
            result = build_db(*args, **kwargs)
            extra.write_bytes(b'keep')
            return result

        with mock.patch.object(pilot, 'build_db', side_effect=add_personal_file), self.assertRaises(ValueError):
            pilot.build(self.root)
        self.assertEqual(extra.read_bytes(), b'keep')
        self.assertTrue(self.db.is_file())

    def test_cleanup_warning_leaves_live_and_old_and_blocks_next_build(self):
        pilot.build(self.root)
        before = self.db.read_bytes()
        self.pin('ADDRESSES', addresses().replace('Økernveien', 'Grønland'))
        stderr = io.StringIO()
        with mock.patch.object(pilot, 'remove_output', side_effect=PermissionError('låst')), redirect_stderr(stderr):
            report = pilot.build(self.root)
        self.assertTrue(report['retained_old'])
        self.assertTrue(report['cleanup_error'])
        self.assertTrue(stderr.getvalue().isascii())
        self.assertIn('retained_old', stderr.getvalue())
        self.assertEqual((self.root / 'build.old' / pilot.DB).read_bytes(), before)
        self.assertNotEqual(self.db.read_bytes(), before)
        pilot.check(self.root)
        with self.assertRaises(ValueError):
            pilot.build(self.root)
        self.assertTrue(self.db.is_file())
        self.assertTrue((self.root / 'build.old' / pilot.DB).is_file())
