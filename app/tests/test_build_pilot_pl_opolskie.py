"""Offline PL-16 pilot tests. Run with python -B -m unittest app.tests.test_build_pilot_pl_opolskie."""
from contextlib import closing, redirect_stderr
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import sqlite3
import stat
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

from tools import build_pilot_pl_opolskie as pilot


# Synthetic, deliberately indented southern border, a hole, and a second piece.
OUTER = [[17, 50.28], [17.74, 50.28], [17.74, 50.15], [18.4, 50.15],
         [18.4, 51.1], [17, 51.1], [17, 50.28]]
HOLE = [[18, 50.5], [18.1, 50.5], [18.1, 50.6], [18, 50.6], [18, 50.5]]
ISLAND = [[18.5, 50.4], [18.6, 50.4], [18.6, 50.5], [18.5, 50.4]]
GEOMETRY = {'type': 'MultiPolygon', 'coordinates': [[OUTER, HOLE], [ISLAND]]}
OPOLSKIE = {'properties': {'kod': '16', 'nazwaJednostki': 'opolskie'}, 'geometry': GEOMETRY}
OTHER = {'properties': {'kod': '24', 'nazwaJednostki': 'śląskie'},
         'geometry': {'type': 'Polygon', 'coordinates': [HOLE]}}
TOWNS = [('Opole', 17.92, 50.67), ('Kędzierzyn-Koźle', 18.2, 50.34), ('Nysa', 17.33, 50.47),
         ('Brzeg', 17.47, 50.86), ('Kluczbork', 18.22, 50.97), ('Głubczyce', 17.83, 50.2),
         ('Prudnik', 17.58, 50.32), ('Łąćęńóśźż', 18.57, 50.43)]
OUTSIDE = [('Jeseník', 17.2, 50.23), ('Krnov', 17.7, 50.09), ('Zlaté Hory', 17.396, 50.263),
           ('Racibórz', 18.22, 50.09), ('Lubliniec', 18.68, 50.67), ('Wieluń', 18.57, 51.22),
           ('Kępno', 17.99, 51.28), ('Hole', 18.05, 50.55), ('Edge', 18.0, 50.55)]


class FixtureHandler:
    """Replace only pyosmium's input stream. Use the real node and area callbacks."""
    def apply_file(self, path, locations):
        for name, lon, lat in json.loads(Path(path).read_bytes()):
            point = SimpleNamespace(lon=lon, lat=lat)
            self.node(SimpleNamespace(location=point, tags={'name': name, 'place': 'town'}))
            self.node(SimpleNamespace(location=point, tags={'name': name, 'amenity': 'clinic'}))
            self.node(SimpleNamespace(location=point, tags={'emergency': 'defibrillator'}))
        for x in (17.5, 18.05):  # second centroid lies in the hole
            ring = [SimpleNamespace(lon=x + dx, lat=50.55 + dy)
                    for dx, dy in [(0, 0), (.01, 0), (0, .01), (0, 0)]]
            self.area(SimpleNamespace(outer_rings=lambda: [ring], tags={'amenity': 'hospital'}))


def fixture_reader():
    spec = importlib.util.spec_from_file_location('fixture_reader',
                                                  Path(pilot.__file__).with_name('build_places_region.py'))
    module = importlib.util.module_from_spec(spec)
    with mock.patch.dict(sys.modules, osmium=SimpleNamespace(SimpleHandler=FixtureHandler)):
        spec.loader.exec_module(module)
    return module


class Pilot(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.live = self.root / 'build'
        self.stage = self.root / 'build.new'
        self.old = self.root / 'build.old'
        sources = self.root / 'sources'
        sources.mkdir()
        self.enterContext(mock.patch.object(pilot, 'regional_builder', return_value=fixture_reader()))
        for pin, obj in [(pilot.PRG, {'features': [OTHER, OPOLSKIE]}),
                         (pilot.OSM, TOWNS + OUTSIDE + [TOWNS[0]])]:
            raw = json.dumps(obj).encode()
            (sources / pin['file']).write_bytes(raw)
            self.enterContext(mock.patch.dict(pin, bytes=len(raw), sha256=hashlib.sha256(raw).hexdigest()))
        geometry = json.dumps(GEOMETRY, sort_keys=True, separators=(',', ':')).encode()
        self.enterContext(mock.patch.dict(pilot.PRG, geometry_sha256=hashlib.sha256(geometry).hexdigest()))

    def build(self):
        return pilot.build(self.root)

    def contents(self, root):
        return {key: (root / key).read_bytes() for key in pilot.FILES}

    def test_strict_membership_and_selection(self):
        inside = pilot.boundary({'features': [OTHER, OPOLSKIE]})
        for _, x, y in TOWNS:
            self.assertTrue(inside(x, y))
        for _, x, y in OUTSIDE:
            self.assertFalse(inside(x, y))
        for x, y in [OUTER[0], HOLE[0], (17.4, 50.28), (18.6, 50.45), (18.52, 50.47)]:
            self.assertFalse(inside(x, y))
        for features in ([OTHER], [OPOLSKIE, OPOLSKIE], [dict(OPOLSKIE, geometry=OTHER['geometry'])]):
            with self.assertRaises(ValueError):
                pilot.boundary({'features': features})

    def test_build_credits_search_clip_both_tables_and_rebuild(self):
        report = self.build()
        original = self.contents(self.live)
        self.assertEqual(json.loads(original[pilot.RECEIPT]), report)
        self.assertEqual(report['region'], 'PL-16')
        self.assertEqual(report['counts'], {'place': len(TOWNS), 'poi': len(TOWNS) + 1})
        for filename in pilot.DATABASES:
            key = 'derived/geo/' + filename
            self.assertEqual(report['files'][key], len(original[key]))
            self.assertEqual(report['sha256'][key], hashlib.sha256(original[key]).hexdigest())
            with closing(sqlite3.connect(self.live / key)) as db:
                self.assertEqual(db.execute('PRAGMA integrity_check').fetchall(), [('ok',)])
                meta = dict(db.execute('SELECT key,value FROM build_meta'))
                for source, credit in [('osm', '© OpenStreetMap contributors (ODbL 1.0)'),
                                       ('prg', 'GUGiK / PRG (PGiK art. 40a/40c)')]:
                    self.assertEqual(meta[source + '_credit'], credit)
                    self.assertEqual(report['sources'][source]['credit'], credit)
                if filename == 'national.sqlite':
                    self.assertCountEqual(db.execute('SELECT cls,name FROM poi'),
                                          [('clinic', name) for name, _, _ in TOWNS] + [('hospital', '')])
                    self.assertEqual(db.execute('SELECT count(*) FROM feat_idx JOIN feat USING(id)').fetchone(), (0,))
                    continue
                self.assertCountEqual([r[0] for r in db.execute('SELECT name FROM place')], [r[0] for r in TOWNS])
                for query, want in [(name, name) for name, _, _ in TOWNS] + [
                        ('Kedzierzyn-Kozle', 'Kędzierzyn-Koźle'), ('Glubczyce', 'Głubczyce'),
                        ('Lacenoszz', 'Łąćęńóśźż')]:
                    match = ' AND '.join(f'"{w}"*' for w in query.split('-'))
                    rows = db.execute('SELECT p.name FROM place_fts f JOIN place p ON p.id=f.rowid '
                                      'WHERE place_fts MATCH ?', (match,)).fetchall()
                    self.assertEqual(rows, [(want,)])
        self.assertEqual(self.build(), report)
        self.assertEqual(self.contents(self.live), original)
        self.assertFalse(self.old.exists())

    def test_both_pins_refuse_same_size_damage_and_truncation(self):
        self.build()
        original = self.contents(self.live)
        for pin in (pilot.OSM, pilot.PRG):
            path = self.root / 'sources' / pin['file']
            good = path.read_bytes()
            for damage in (b'!' + good[1:], good[:-1]):
                path.write_bytes(damage)
                with self.assertRaisesRegex(ValueError, 'SHA-256'):
                    self.build()
                self.assertEqual(self.contents(self.live), original)
                self.assertFalse(self.stage.exists())
            path.write_bytes(good)

    def test_build_and_rename_failures_leave_previous_intact(self):
        self.build()
        original = self.contents(self.live)
        rename = Path.rename

        def fail_swap(path, dest):
            if path == self.stage:
                self.assertEqual(self.contents(self.old), original)
                raise OSError('swap')
            return rename(path, dest)

        for failure in (mock.patch.object(pilot, 'write_databases', side_effect=OSError('DB')),
                        mock.patch.object(Path, 'rename', fail_swap)):
            with failure, self.assertRaises(OSError):
                self.build()
            self.assertEqual(self.contents(self.live), original)
            self.assertFalse(self.old.exists())
            self.assertFalse(self.stage.exists())

    def test_refuse_personal_data_and_stale_directories_before_extract(self):
        self.build()
        with mock.patch.object(pilot, 'write_databases') as write:
            for folder in (self.old, self.stage, self.live / 'extra'):
                folder.mkdir()
                with self.assertRaises(ValueError):
                    self.build()
                self.assertTrue(folder.is_dir())
                folder.rmdir()
            note = self.live / 'derived/geo/personal.txt'
            for path in (note, self.live / pilot.LIBRARY, self.live / pilot.RECEIPT,
                         self.live / 'derived/geo/places.sqlite'):
                saved = path.read_bytes() if path.exists() else None
                path.write_bytes(b'personal')
                with self.assertRaises((ValueError, sqlite3.Error)):
                    self.build()
                self.assertEqual(path.read_bytes(), b'personal')
                if saved is None:
                    path.unlink()
                else:
                    path.write_bytes(saved)
            write.assert_not_called()

    def during_build(self, change, error=ValueError):
        write = pilot.write_databases

        def changed(*args):
            write(*args)
            change()

        with mock.patch.object(pilot, 'write_databases', changed), self.assertRaises(error):
            self.build()

    def test_refuse_new_personal_files_in_live_and_staged_preview(self):
        self.build()
        original = self.contents(self.live)
        for folder in (self.live, self.stage):
            note = folder / 'library-data/notes.txt'
            self.during_build(lambda: note.write_bytes(b'private'))
            self.assertEqual(note.read_bytes(), b'private')
            self.assertEqual(self.contents(self.live), original)
            self.assertFalse(self.old.exists())
            note.unlink()

    def test_refuse_foreign_file_at_staged_receipt_path(self):
        note = self.stage / pilot.RECEIPT
        self.during_build(lambda: note.write_bytes(b'private'), FileExistsError)
        self.assertEqual(note.read_bytes(), b'private')
        self.assertFalse(self.live.exists())

    def test_refuse_link_at_allowed_name_before_and_during_build(self):
        self.build()
        catalog = self.live / pilot.LIBRARY
        real = self.root / 'user.json'
        real.write_bytes(catalog.read_bytes())

        def replace_by_link():
            catalog.unlink()
            try:
                catalog.symlink_to(real)
            except OSError:
                # exFAT cannot create links. Simulate only the link's lstat,
                # keeping the normal traversal and both refusal checks.
                catalog.write_bytes(real.read_bytes())
                lstat = Path.lstat

                def link_stat(path):
                    return SimpleNamespace(st_mode=stat.S_IFLNK) if path == catalog else lstat(path)

                self.enterContext(mock.patch.object(Path, 'lstat', link_stat))

        self.during_build(replace_by_link)
        with self.assertRaises(ValueError):
            self.build()
        self.assertTrue(stat.S_ISLNK(catalog.lstat().st_mode))
        self.assertEqual(real.read_bytes(), b'[]\n')

    def test_cleanup_error_keeps_new_build_and_blocks_next_build(self):
        self.build()
        original = self.contents(self.live)
        rows = pilot.place_rows

        def extra_place(*args):
            yield from rows(*args)
            yield ('Another town', 'town', 'fixture', 50.7, 17.9, 2, 'OpenStreetMap')

        warning = io.StringIO()
        with mock.patch.object(pilot, 'place_rows', extra_place), redirect_stderr(warning), \
                mock.patch.object(pilot.shutil, 'rmtree', side_effect=OSError('zajęty')):
            result = self.build()
        self.assertEqual(result['retained_old'], str(self.old))
        self.assertIn('zajęty', result['cleanup_error'])
        self.assertIn('build.old', warning.getvalue())
        self.assertTrue(warning.getvalue().isascii())
        self.assertEqual(self.contents(self.old), original)
        self.assertEqual(json.loads(pilot.snapshot(self.live))['counts']['place'], len(TOWNS) + 1)
        with self.assertRaisesRegex(ValueError, 'build.old'):
            self.build()


if __name__ == '__main__':
    unittest.main()
