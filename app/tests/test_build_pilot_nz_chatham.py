"""Offline checks for the local NZ-CIT preview. Only the XML extraction test needs osmium."""
from contextlib import closing, redirect_stderr
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import sqlite3
import stat
import tempfile
import unittest
from unittest import mock

from tools import build_pilot_nz_chatham as pilot


# Concave west ring. (-175.5, -43.5) is in its box but outside the polygon.
WEST = [[-177, -45], [-175, -45], [-175, -44], [-176, -44], [-176, -43], [-177, -43], [-177, -45]]
EAST = [[171, -35], [173, -35], [173, -33], [171, -33], [171, -35]]
OSM = """<osm version="0.6" generator="test">
  <node id="1" lat="-43.8" lon="-176.5"><tag k="place" v="village"/><tag k="name" v="Waitangi"/></node>
  <node id="2" lat="-43.7" lon="-176.6"><tag k="place" v="locality"/><tag k="name" v="Waitangi West"/></node>
  <node id="3" lat="-43.9" lon="-176.4"><tag k="place" v="island"/><tag k="name" v="Chatham Island"/>
    <tag k="name:rrm" v="Rēkohu"/><tag k="name:mi" v="Wharekauri"/></node>
  <node id="4" lat="-44.2" lon="-176.2"><tag k="place" v="island"/><tag k="name" v="Pitt Island"/>
    <tag k="name:mi" v="Rangiāuria"/><tag k="alt_name" v="Rangihaute"/></node>
  <node id="5" lat="-43.6" lon="-176.3"><tag k="place" v="hamlet"/><tag k="name" v="Kaingaroa"/></node>
  <node id="6" lat="-44.1" lon="-176.2"><tag k="place" v="village"/><tag k="name" v="Owenga"/></node>
  <node id="7" lat="-44.1" lon="-176.2"><tag k="amenity" v="toilets"/></node>
  <node id="8" lat="-34" lon="172"><tag k="place" v="island"/><tag k="name" v="Manawatāwhi"/></node>
  <node id="9" lat="-34" lon="172"><tag k="amenity" v="fuel"/></node>
  <node id="10" lat="-43.5" lon="-175.5"><tag k="place" v="town"/><tag k="name" v="Outside"/></node>
  <node id="11" lat="-43.5" lon="-175.5"><tag k="amenity" v="police"/></node>
  <node id="12" lat="-29.27" lon="-177.92"><tag k="place" v="island"/><tag k="name" v="Raoul"/></node>
  <node id="13" lat="-44.1" lon="-176.4"/><node id="14" lat="-44.2" lon="-176.4"/>
  <node id="15" lat="-44.2" lon="-176.5"/>
  <way id="16"><nd ref="13"/><nd ref="14"/><nd ref="15"/><nd ref="13"/><tag k="amenity" v="clinic"/></way>
</osm>"""


def collection(key, code, kind, coords):
    return json.dumps({'type': 'FeatureCollection', 'features': [
        {'type': 'Feature', 'properties': {key: code}, 'geometry': {'type': kind, 'coordinates': coords}}
    ]}).encode()


def snapshot(path):
    return {f.relative_to(path): f.read_bytes() for f in path.rglob('*') if f.is_file()}


class PilotTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.live = self.root / 'build'
        self.folder = self.root / 'sources'
        self.folder.mkdir()
        pins = {}
        for name, data in (
            ('sample.osm', OSM.encode()),
            ('regions.geojson', collection('REGC2025_V1_00', '99', 'MultiPolygon', [[EAST], [WEST]])),
            ('chatham.geojson', collection('TA2025_V1_00', '067', 'Polygon', [WEST])),
        ):
            (self.folder / name).write_bytes(data)
            pins[name] = {'bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest()}
        self.enterContext(mock.patch.object(pilot, 'SOURCES', pins))
        self.enterContext(mock.patch.object(pilot, 'PBF', 'sample.osm'))
        self.enterContext(mock.patch.object(pilot.urllib.request, 'urlopen', side_effect=AssertionError('network')))
        # Exercise the real SQLite and publication path even on machines without build dependencies.
        self.places = [
            ('Chatham Island', 'island', 'Rēkohu · Wharekauri', -43.9, -176.4, 4, 'OpenStreetMap'),
            ('Pitt Island', 'island', 'Rangiāuria · Rangihaute', -44.2, -176.2, 4, 'OpenStreetMap'),
            ('Kaingaroa', 'hamlet', '', -43.6, -176.3, 4, 'OpenStreetMap'),
            ('Owenga', 'village', '', -44.1, -176.2, 3, 'OpenStreetMap'),
            ('Waitangi West', 'locality', '', -43.7, -176.6, 4, 'OpenStreetMap'),
            ('Waitangi', 'village', '', -43.8, -176.5, 3, 'OpenStreetMap'),
        ]
        self.pois = [('toilet', '', -176.2, -44.1), ('clinic', '', -176.43, -44.16)]

    def build(self):
        with mock.patch.object(pilot, 'extract', return_value=(self.places, self.pois)):
            return pilot.build(self.root)

    def test_components_by_sign_and_all_coordinates(self):
        west, east = pilot.boundaries(self.folder)
        self.assertEqual((west, east), (WEST, EAST))
        self.assertTrue(pilot.contains(west, -176.4, -43.8))
        self.assertTrue(pilot.contains(west, -176, -43.5))  # edge
        self.assertFalse(pilot.contains(west, -175.5, -43.5))
        self.assertTrue(pilot.contains(east, 172, -34))
        self.assertFalse(pilot.contains(west, 172, -34))
        self.assertFalse(pilot.contains(west, -177.92, -29.27))
        for code, ring in [('067', WEST[:3] + [[-176.1, -44]] + WEST[4:]), ('066', WEST)]:
            (self.folder / 'chatham.geojson').write_bytes(collection('TA2025_V1_00', code, 'Polygon', [ring]))
            with self.assertRaises(ValueError):
                pilot.boundaries(self.folder)
        (self.folder / 'chatham.geojson').write_bytes(collection('TA2025_V1_00', '067', 'Polygon', [WEST]))
        for polygons in ([[WEST]], [[WEST], [WEST]], [[WEST], [EAST, EAST]]):
            (self.folder / 'regions.geojson').write_bytes(
                collection('REGC2025_V1_00', '99', 'MultiPolygon', polygons))
            with self.assertRaises(ValueError):
                pilot.boundaries(self.folder)

    def assert_searches(self):
        with closing(sqlite3.connect(self.live / pilot.GEO / 'places.sqlite')) as db:
            for term, expected in (
                ('Waitangi', 'Waitangi'), ('Pitt', 'Pitt Island'), ('Pitt Island', 'Pitt Island'),
                ('Rēkohu', 'Chatham Island'), ('Rekohu', 'Chatham Island'), ('Wharekauri', 'Chatham Island'),
                ('Kaingaroa', 'Kaingaroa'), ('Owenga', 'Owenga'), ('Rangiauria', 'Pitt Island'),
                ('Rangiāuria', 'Pitt Island'), ('Rangihaute', 'Pitt Island'),
            ):
                rows = db.execute('SELECT name FROM place_fts WHERE place_fts MATCH ?',
                                  (' '.join(f'"{w}"*' for w in term.split()),)).fetchall()
                self.assertIn((expected,), rows)
            self.assertEqual(db.execute("SELECT name FROM place_fts WHERE place_fts MATCH 'Manawatawhi'").fetchall(), [])
            detail, = db.execute("SELECT detail FROM place WHERE name='Chatham Island'").fetchone()
            self.assertIn('Rēkohu', detail)
            self.assertIn('Wharekauri', detail)

    @unittest.skipUnless(importlib.util.find_spec('osmium'), 'osmium is a build-time dependency')
    def test_osm_nodes_and_closed_way_respect_mask_and_keep_local_names(self):
        report = pilot.build(self.root)
        self.assertEqual(report['counts'], {'places': 6, 'help_points': 2})
        self.assert_searches()
        with closing(sqlite3.connect(self.live / pilot.GEO / 'national.sqlite')) as db:
            self.assertEqual(db.execute('SELECT cls,name FROM poi ORDER BY cls').fetchall(),
                             [('clinic', ''), ('toilet', '')])
            self.assertEqual(db.execute('SELECT count(*) FROM feat_idx JOIN feat USING(id)').fetchone(), (0,))

    def test_repeatable_databases_receipts_and_credits(self):
        self.places.append(self.places[0])
        self.pois.append(self.pois[0])
        report = self.build()
        original = snapshot(self.live)
        self.assertEqual(set(original), pilot.FILES)
        self.assertEqual(report, json.loads(original[Path('build.json')]))
        self.assertEqual(report['counts'], {'places': 6, 'help_points': 2})
        self.assertEqual(report['excluded_bounds'], [171, -35, 173, -33])
        self.assertEqual(report['sources'], pilot.SOURCES)
        manifest = json.loads(original[Path('map-set.json')])
        self.assertEqual(manifest['name'], 'NZ-CIT')
        self.assertEqual(manifest['bytes'], sum(len(original[f]) for f in pilot.DATABASES))
        for path in pilot.DATABASES:
            with closing(sqlite3.connect(self.live / path)) as db:
                self.assertEqual(db.execute('PRAGMA integrity_check').fetchall(), [('ok',)])
                for meta in (dict(db.execute('SELECT * FROM build_meta')), report, manifest):
                    self.assertEqual(meta['osm'], '© OpenStreetMap contributors (ODbL 1.0)')
                    self.assertIn('Stats NZ CC BY 4.0', meta['boundary'])
                    self.assertIn('Stats NZ’s data', meta['stats_nz'])
                self.assertEqual(report['outputs'][path.as_posix()]['sha256'], hashlib.sha256(original[path]).hexdigest())
        self.assert_searches()
        self.places.reverse()
        self.assertEqual(self.build(), report)
        self.assertEqual(snapshot(self.live), original)
        self.assertFalse((self.root / 'build.old').exists())

    def test_bad_size_or_hash_of_each_input_refused_before_extraction(self):
        self.build()
        saved = snapshot(self.live)
        for file in self.folder.iterdir():
            data = file.read_bytes()
            for bad in (data[:-1], data[:-1] + b'!'):
                file.write_bytes(bad)
                with mock.patch.object(pilot, 'extract') as read, self.assertRaisesRegex(ValueError, 'SHA-256'):
                    pilot.build(self.root)
                read.assert_not_called()
            file.write_bytes(data)
        self.assertEqual(snapshot(self.live), saved)

    def test_output_checks_refuse_out_of_mask_rows_or_missing_village(self):
        self.build()
        saved = snapshot(self.live)
        for lon, lat in ((172, -34), (-175.5, -43.5)):
            self.pois.append(('fuel', '', lon, lat))
            with self.assertRaisesRegex(ValueError, 'outside TA'):
                self.build()
            self.pois.pop()
        self.places.pop()  # Waitangi West alone is not the village.
        with self.assertRaisesRegex(ValueError, 'Waitangi'):
            self.build()
        self.assertEqual(snapshot(self.live), saved)

    def test_database_failure_and_failed_swap_preserve_live_bytes(self):
        self.build()
        saved = snapshot(self.live)
        self.pois.append(('fuel', '', -176.4, -43.8))
        rename = Path.rename

        def fail_final(path, dest):
            if path.name == 'build.new':
                self.assertEqual(snapshot(self.root / 'build.old'), saved)
                raise OSError('injected final rename')
            return rename(path, dest)

        for failure in (mock.patch.object(pilot, 'write_databases', side_effect=OSError('injected write')),
                        mock.patch.object(Path, 'rename', fail_final)):
            with failure, self.assertRaisesRegex(OSError, 'injected'):
                self.build()
            self.assertEqual(snapshot(self.live), saved)
            self.assertFalse((self.root / 'build.new').exists())
            self.assertFalse((self.root / 'build.old').exists())

    def test_unexpected_files_directories_and_changed_library_stop_before_extraction(self):
        self.build()
        saved = snapshot(self.live)
        with mock.patch.object(pilot, 'extract') as read:
            empty = self.live / 'derived' / 'private'
            empty.mkdir()
            with self.assertRaisesRegex(ValueError, 'Unexpected'):
                pilot.build(self.root)
            empty.rmdir()
            for rel in (Path('derived/geo/personal.txt'), pilot.LIBRARY, Path('map-set.json'), Path('build.json')):
                path = self.live / rel
                path.write_bytes(b'private')
                with self.assertRaises(ValueError):
                    pilot.build(self.root)
                self.assertEqual(path.read_bytes(), b'private')
                if rel in saved:
                    path.write_bytes(saved[rel])
                else:
                    path.unlink()
            read.assert_not_called()
        self.assertEqual(snapshot(self.live), saved)

    def test_second_walk_preserves_mid_build_personal_file(self):
        self.build()
        saved = snapshot(self.live)
        stage = pilot.stage
        path = self.live / 'library-data' / 'diary'

        def add_diary(*args):
            stage(*args)
            path.write_bytes(b'private')

        with mock.patch.object(pilot, 'stage', add_diary), self.assertRaisesRegex(ValueError, 'Unexpected'):
            self.build()
        self.assertEqual(snapshot(self.live), {**saved, path.relative_to(self.live): b'private'})

    def test_refuse_reparse_points_even_when_the_name_is_expected(self):
        self.build()
        saved = snapshot(self.live)
        actual = Path.lstat
        flagged = set()

        def lstat(path):
            info = actual(path)
            if path in flagged:
                return mock.Mock(st_mode=info.st_mode, st_nlink=info.st_nlink,
                                 st_file_attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT)
            return info

        def flag_during_build(*args):
            flagged.add(self.live / pilot.LIBRARY)
            return self.places, self.pois

        with mock.patch.object(Path, 'lstat', lstat):
            for entry in (self.live, self.live / pilot.GEO):
                flagged.add(entry)
                with self.assertRaisesRegex(ValueError, 'link'):
                    self.build()
                flagged.clear()
            with mock.patch.object(pilot, 'extract', flag_during_build), self.assertRaisesRegex(ValueError, 'link'):
                pilot.build(self.root)
        self.assertEqual(snapshot(self.live), saved)

    def test_refuse_a_symlink_in_place_of_the_library(self):
        self.build()
        external = self.root / 'personal'
        library = self.live / pilot.LIBRARY
        library.rename(external)
        try:
            library.symlink_to(external)
        except (OSError, NotImplementedError):
            # exFAT cannot make a symlink. Exercise the same lstat guard at the expected filename.
            library.write_bytes(external.read_bytes())
            actual = Path.lstat

            def lstat(path):
                return mock.Mock(st_mode=stat.S_IFLNK) if path == library else actual(path)

            self.enterContext(mock.patch.object(Path, 'lstat', lstat))
        with self.assertRaisesRegex(ValueError, 'link'):
            self.build()
        self.assertEqual(external.read_bytes(), b'[]\n')

    def test_edited_database_cannot_be_adopted_as_an_owned_preview(self):
        self.build()
        with closing(sqlite3.connect(self.live / pilot.GEO / 'national.sqlite')) as db, db:
            db.execute("UPDATE poi SET name='private' WHERE cls='clinic'")
        edited = snapshot(self.live)
        with mock.patch.object(pilot, 'extract') as read, self.assertRaisesRegex(ValueError, 'build.json'):
            pilot.build(self.root)
        read.assert_not_called()
        self.assertEqual(snapshot(self.live), edited)

    def test_staging_collision_preserves_the_unowned_file(self):
        self.build()
        saved = snapshot(self.live)
        write = pilot.write_databases
        target = self.root / 'build.new' / pilot.GEO / 'national.sqlite'

        def collide(*args):
            target.write_bytes(b'private')
            write(*args)

        with mock.patch.object(pilot, 'write_databases', collide), self.assertRaises(FileExistsError):
            self.build()
        with self.assertRaisesRegex(ValueError, 'build.new'):
            self.build()
        self.assertEqual(target.read_bytes(), b'private')
        self.assertEqual(snapshot(self.live), saved)

    def test_cleanup_warning_new_preview_live_and_retained_old_blocks_retry(self):
        self.build()
        old = self.root / 'build.old'
        saved = snapshot(self.live)
        self.pois.append(('fuel', '', -176.4, -43.8))
        err = io.StringIO()
        with mock.patch.object(pilot.shutil, 'rmtree', side_effect=OSError('busy Rēkohu')), redirect_stderr(err):
            result = self.build()
        self.assertEqual(result['retained_old'], str(old))
        self.assertIn('busy', result['cleanup_error'])
        self.assertIn('build.old', err.getvalue())
        self.assertTrue(err.getvalue().isascii())
        self.assertEqual(snapshot(old), saved)
        self.assertEqual(pilot.check(self.live, WEST, EAST)['counts']['help_points'], 3)
        with self.assertRaisesRegex(ValueError, 'build.old'):
            self.build()
        self.assertEqual(snapshot(old), saved)


if __name__ == '__main__':
    unittest.main()
