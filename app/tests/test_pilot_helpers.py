"""Synthetic, offline pilot contracts. Run with python -B -S -m unittest app.tests.test_pilot_helpers."""
import errno
import hashlib
import io
import json
import os
import sqlite3
import stat
import tempfile
import unittest
import zipfile
from contextlib import chdir, closing, redirect_stderr
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from tools import pilot_helpers as pilot


class TemporaryTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))


class InputTests(TemporaryTest):
    def test_exact_pins_and_ascii_errors(self):
        data = bytes(range(256)) * 4097
        path = self.root / 'source.zip'
        path.write_bytes(data)
        digest = hashlib.sha256(data).hexdigest()
        self.assertEqual(pilot.sha256_file(path), digest)
        pilot.verify_pinned(path, len(data), digest, 'extract')
        with self.assertRaisesRegex(ValueError, 'size'):
            pilot.verify_pinned(path, len(data) + 1, digest, 'extract')
        path.write_bytes(data[:-1] + b'x')
        with self.assertRaisesRegex(ValueError, 'SHA-256') as error:
            pilot.verify_pinned(path, len(data), digest, 'K\u00f6kar')
        self.assertEqual(str(error.exception), r'K\xf6kar: pinned SHA-256 mismatch')


def square(lo, hi):
    return [[lo, lo], [hi, lo], [hi, hi], [lo, hi], [lo, lo]]


# A region around a city, with a detached piece of the region inside the city.
RURAL = ('R', {'type': 'MultiPolygon', 'coordinates': [[square(0, 10), square(2, 8)], [square(4, 6)]]})
CITY = ('C', {'type': 'Polygon', 'coordinates': [square(2, 8), square(4, 6)]})


class RegionTests(unittest.TestCase):
    def test_shell_hole_and_counter_enclave(self):
        mask = pilot.RegionMask([RURAL])
        for point in [(1, 1), (0, 0), (10, 5), (5, 10), (2, 5), (8, 8), (5, 5)]:
            self.assertEqual(mask.assign(*point), 'R', point)
        for point in [(3, 5), (7, 7), (0, 10.01), (-1, 5)]:
            self.assertIsNone(mask.assign(*point), point)

    def test_nested_regions_and_shared_edges_are_order_independent(self):
        for regions in ([RURAL, CITY], [CITY, RURAL]):
            mask = pilot.RegionMask(regions)
            self.assertEqual([mask.assign(x, 5) for x in range(1, 10)], list('RCCCRCCCR'))
            self.assertEqual(mask.assign(4, 4), 'C')
            self.assertEqual(pilot.RegionMask(regions, prefer='R').assign(4, 4), 'R')

    def test_swapped_wfs_axes_sloping_coast_and_envelope(self):
        coast = [[50, 4], [50, 8], [52, 4], [50, 4]]
        shape = {'type': 'Polygon', 'coordinates': [coast]}
        mask = pilot.RegionMask([('A', shape)], swap_xy=True)
        self.assertEqual(mask.bbox, (4, 50, 8, 52))
        self.assertEqual(pilot.pad_box(mask.bbox), (3.85, 49.85, 8.15, 52.15))
        self.assertEqual(pilot.pad_box((-179, -90, 180, 89), 2), (-180, -90, 180, 90))
        self.assertEqual(mask.assign(6, 51), 'A')
        self.assertEqual(mask.assign(5.999999, 51), 'A')
        self.assertIsNone(mask.assign(6.000001, 51))
        self.assertIsNone(mask.assign(51, 6))
        self.assertEqual(coast[0], [50, 4])

    def test_half_open_ray_matches_existing_wfs_pilot_shell_and_hole_edges(self):
        # A half-open ray includes the west and south sides of each rectangle.
        mask = pilot.RegionMask([RURAL], swap_xy=True, half_open=True)
        self.assertEqual(mask.assign(0, 0), 'R')
        self.assertIsNone(mask.assign(10, 5))
        self.assertIsNone(mask.assign(5, 10))
        self.assertIsNone(mask.assign(2, 5))
        self.assertEqual(mask.assign(8, 5), 'R')
        self.assertEqual(mask.assign(4, 4), 'R')

    def test_multiple_parts_negative_latitudes_and_ray_through_vertex(self):
        diamond = [[-3, -2], [-2, -1], [-1, -2], [-2, -3], [-3, -2]]
        mask = pilot.RegionMask([('R', {'type': 'Polygon', 'coordinates': [diamond]}), RURAL])
        self.assertEqual(mask.bbox, (-3, -3, 10, 10))
        self.assertEqual(mask.assign(-2, -2), 'R')
        self.assertIsNone(mask.assign(-3, -1))
        self.assertEqual(mask.assign(-2, -1), 'R')

    def test_invalid_shapes_fail_before_indexing(self):
        for kind, coords in [('Point', [1, 2]), ('MultiPolygon', []), ('Polygon', [square(1, 2)[:-1]]),
                             ('Polygon', [square(1, float('inf'))])]:
            with self.subTest(kind=kind, coords=coords), self.assertRaises(ValueError):
                pilot.RegionMask([('A', {'type': kind, 'coordinates': coords})])

    def test_audit_distinguishes_neighbours_and_unmatched(self):
        mask = pilot.RegionMask([CITY, RURAL])
        local, all_regions = pilot.ClipAudit(target='R'), pilot.ClipAudit()
        codes = [mask.assign(x, 5) for x in (1, 3, 5, 11)]
        self.assertEqual([local.record(code) for code in codes], [True, False, True, False])
        self.assertEqual((local.regions, local.neighbours, local.unmatched), ({'R': 2}, {'C': 1}, 1))
        self.assertEqual([all_regions.record(code) for code in codes], [True, True, True, False])
        self.assertEqual((all_regions.regions, all_regions.neighbours, all_regions.unmatched),
                         ({'R': 2, 'C': 1}, {}, 1))


class DatabaseTests(TemporaryTest):
    def test_empty_ranking_tables_match_server_places_and_preserve_transaction(self):
        path = self.root / 'national.sqlite'
        with closing(sqlite3.connect(path)) as db, db:
            db.execute('BEGIN')
            pilot.ensure_server_ranking_tables(db)
            pilot.ensure_server_ranking_tables(db)
            self.assertTrue(db.in_transaction)
            for table, columns in [('feat', 'id layer cls name minz geom'),
                                   ('feat_idx', 'id minx maxx miny maxy minz maxz')]:
                self.assertEqual([r[1] for r in db.execute(f'PRAGMA table_info({table})')], columns.split())
                self.assertEqual(db.execute(f'SELECT count(*) FROM {table}').fetchone(), (0,))
            query = """SELECT MIN(CASE f.cls WHEN 'city' THEN 0 WHEN 'town' THEN 1 ELSE 2 END)
                       FROM feat_idx i JOIN feat f ON f.id=i.id
                       WHERE i.minx BETWEEN ? AND ? AND i.miny BETWEEN ? AND ?
                         AND i.minz<=10 AND f.layer='place' AND f.name=?"""
            self.assertEqual(db.execute(query, (0, 1, 0, 1, 'Town')).fetchone(), (None,))
        pilot.check_sqlite_integrity(path)

    def test_fts_integrity_detects_stale_external_content_without_changing_bytes(self):
        path = self.root / 'places.sqlite'
        with closing(sqlite3.connect(path)) as db, db:
            db.executescript("""
                CREATE TABLE place(id INTEGER PRIMARY KEY, name TEXT);
                CREATE VIRTUAL TABLE place_fts USING fts5(name,content='place',content_rowid='id');
                INSERT INTO place VALUES(1,'Island');
                INSERT INTO place_fts(place_fts) VALUES('rebuild');
            """)
        before = path.read_bytes()
        pilot.check_sqlite_integrity(path, ('place_fts',))
        self.assertEqual(path.read_bytes(), before)
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("UPDATE place SET name='Mainland'")
        pilot.check_sqlite_integrity(path)
        with self.assertRaises(sqlite3.DatabaseError):
            pilot.check_sqlite_integrity(path, ('place_fts',))

    def test_missing_and_damaged_databases_fail(self):
        path = self.root / 'missing.sqlite'
        with self.assertRaises(sqlite3.OperationalError):
            pilot.check_sqlite_integrity(path)
        self.assertFalse(path.exists())
        path.write_bytes(b'bad database' * 100)
        with self.assertRaises(sqlite3.DatabaseError):
            pilot.check_sqlite_integrity(path)


ROWS = 'data/derived/places.csv'
STUB = 'data/library-data/catalog.json'
MANIFEST = {ROWS: None, STUB: hashlib.sha256(b'[]\n').hexdigest(), 'map.zip': None, 'build.json': None}


def bundle(stage, rows=b'new\n'):
    for rel, data in [(ROWS, rows), (STUB, b'[]\n')]:
        (stage / rel).parent.mkdir(parents=True)
        (stage / rel).write_bytes(data)
    with zipfile.ZipFile(stage / 'map.zip', 'x') as archive:
        item = zipfile.ZipInfo('derived/places.csv')  # Fixed timestamp and platform.
        item.create_system = 3
        archive.writestr(item, rows)
    receipt = {'sha256': pilot.sha256_file(stage / 'map.zip')}
    (stage / 'build.json').write_bytes(json.dumps(receipt).encode('ascii'))


def validate_bundle(stage):
    receipt = json.loads((stage / 'build.json').read_bytes())
    if receipt['sha256'] != pilot.sha256_file(stage / 'map.zip'):
        raise ValueError('Bad receipt')
    with zipfile.ZipFile(stage / 'map.zip') as archive:
        if (archive.namelist() != ['derived/places.csv']
                or archive.read('derived/places.csv') != (stage / ROWS).read_bytes()):
            raise ValueError('Bad archive')


def snapshot(folder):
    return {p.relative_to(folder).as_posix(): p.read_bytes() for p in folder.rglob('*') if p.is_file()}


class PublishTests(TemporaryTest):
    def setUp(self):
        super().setUp()
        self.live, self.old, self.stage = (self.root / p for p in ('build', 'build.old', 'build.new'))

    def publish(self, build=bundle, validate=validate_bundle):
        return pilot.atomic_publish(self.root, MANIFEST, build, validate)

    def assert_restored(self, previous):
        self.assertEqual(snapshot(self.live), previous)
        self.assertEqual(list(self.root.iterdir()), [self.live])

    def test_pilot_fixture_matches_expected_rows_and_rebuilds_byte_for_byte(self):
        # Sorted, unique place candidates with the same boundary ownership as the CZ/FI pilots.
        rows = [('Sea', 11, 5), ('Island', 5, 5), ('City', 3, 5), ('Town', 1, 5),
                ('City', 3, 5), ('Border', 2, 5)]
        mask = pilot.RegionMask([RURAL, CITY])

        def clip(stage):
            output = []
            for name, lon, lat in sorted(set(rows)):
                code = mask.assign(lon, lat)
                if code:
                    output.append(f'{name},{code}\n')
            bundle(stage, ''.join(output).encode('ascii'))

        self.assertEqual(self.publish(clip), {'retained_old': False, 'cleanup_error': None})
        previous = snapshot(self.live)
        self.assertEqual(previous[ROWS], b'Border,C\nCity,C\nIsland,R\nTown,R\n')
        self.assertEqual(self.publish(clip), {'retained_old': False, 'cleanup_error': None})
        self.assert_restored(previous)
        with mock.patch.object(zipfile.ZipFile, 'writestr', side_effect=OSError('ZIP failed')):
            with self.assertRaisesRegex(OSError, 'ZIP failed'):
                self.publish()
        self.assert_restored(previous)

    def test_partial_builder_and_validator_failure(self):
        bundle(self.live, b'previous\n')
        previous = snapshot(self.live)

        def fail_build(stage):
            (stage / 'build.json').write_bytes(b'partial')
            raise RuntimeError('interrupted')

        def bad_zip(stage):
            bundle(stage)
            (stage / 'map.zip').write_bytes(b'corrupt')

        with self.assertRaisesRegex(RuntimeError, 'interrupted'):
            self.publish(fail_build)
        self.assert_restored(previous)
        with self.assertRaisesRegex(ValueError, 'Bad receipt'):
            self.publish(bad_zip)
        self.assert_restored(previous)

    def test_each_rename_failure_preserves_every_previous_byte(self):
        bundle(self.live, b'previous\n')
        previous = snapshot(self.live)
        rename = Path.rename
        for failing in (self.live, self.stage):
            moves = []

            def fault(src, dst):
                moves.append((src, dst))
                if src == failing:
                    raise OSError('rename failed')
                return rename(src, dst)

            with self.subTest(failing=failing), mock.patch.object(Path, 'rename', fault):
                with self.assertRaisesRegex(OSError, 'rename failed'):
                    self.publish()
                if failing == self.stage:
                    self.assertEqual(moves, [(self.live, self.old), (self.stage, self.live), (self.old, self.live)])
                self.assert_restored(previous)

    def test_only_backup_takes_precedence_over_abandoned_stage(self):
        bundle(self.old, b'only copy')
        self.stage.mkdir()
        previous = snapshot(self.old)
        build = mock.Mock()
        with self.assertRaisesRegex(ValueError, 'Inspect and restore build.old/ to build/') as error:
            self.publish(build)
        self.assertIn('only after verification', str(error.exception))
        build.assert_not_called()
        self.assertEqual(snapshot(self.old), previous)
        self.assertFalse(self.live.exists())
        self.assertTrue(self.stage.exists())

    def test_preexisting_stage_is_never_reused_or_removed(self):
        bundle(self.stage, b'pending')
        build = mock.Mock()
        with self.assertRaisesRegex(ValueError, 'Inspect build.new/'):
            self.publish(build)
        build.assert_not_called()
        self.assertEqual((self.stage / ROWS).read_bytes(), b'pending')

    def test_first_publish_refuses_a_live_tree_that_appears_during_build(self):
        def concurrent_build(stage):
            bundle(stage)
            bundle(self.live, b'other writer')

        with self.assertRaisesRegex(ValueError, 'changed during rebuild'):
            self.publish(concurrent_build)
        self.assertEqual((self.live / ROWS).read_bytes(), b'other writer')
        self.assertFalse(self.stage.exists())
        self.assertFalse(self.old.exists())

    def test_preflight_refuses_personal_files_subdirectories_missing_files_and_modified_stub(self):
        bundle(self.live)
        build = mock.Mock()
        note = self.live / 'data/library-data/personal.txt'
        note.write_bytes(b'mine')
        with self.assertRaisesRegex(ValueError, 'Unexpected'):
            self.publish(build)
        self.assertEqual(note.read_bytes(), b'mine')
        note.unlink()
        note.mkdir()
        with self.assertRaisesRegex(ValueError, 'Unexpected'):
            self.publish(build)
        self.assertTrue(note.is_dir())
        note.rmdir()
        (self.live / STUB).unlink()
        with self.assertRaisesRegex(ValueError, 'Incomplete'):
            self.publish(build)
        (self.live / STUB).write_bytes(b'["book"]')
        with self.assertRaisesRegex(ValueError, 'Modified'):
            self.publish(build)
        self.assertEqual((self.live / STUB).read_bytes(), b'["book"]')
        build.assert_not_called()

    def test_detects_new_file_or_changed_contents_during_validation(self):
        bundle(self.live, b'original')
        previous = snapshot(self.live)
        for rel in ('data/notes.txt', STUB, ROWS):
            path = self.live / rel

            def edit_live(stage):
                validate_bundle(stage)
                path.write_bytes(b'personal')

            with self.subTest(rel=rel), self.assertRaises(ValueError):
                self.publish(validate=edit_live)
            self.assert_restored({**previous, rel: b'personal'})
            if rel in previous:
                path.write_bytes(previous[rel])
            else:
                path.unlink()

    def test_unknown_staging_file_is_preserved_even_on_failure(self):
        bundle(self.live, b'original')
        previous = snapshot(self.live)

        def add_note(stage):
            (stage / 'notes.txt').write_bytes(b'personal')

        with self.assertRaisesRegex(ValueError, 'Unexpected'):
            self.publish(validate=add_note)
        self.assertEqual((self.stage / 'notes.txt').read_bytes(), b'personal')
        self.assertEqual(snapshot(self.live), previous)

    def test_file_added_during_first_rename_returns_to_live_with_old_bundle(self):
        bundle(self.live, b'previous')
        previous = snapshot(self.live)
        rename = Path.rename

        def late_write(src, dst):
            if src == self.live:
                (src / 'late.txt').write_bytes(b'mine')
            return rename(src, dst)

        with mock.patch.object(Path, 'rename', late_write), self.assertRaisesRegex(ValueError, 'Unexpected'):
            self.publish()
        self.assert_restored({**previous, 'late.txt': b'mine'})

    def test_failed_cleanup_warns_in_ascii_and_blocks_next_build(self):
        bundle(self.live, b'previous')
        previous = snapshot(self.live)
        with mock.patch('shutil.rmtree', side_effect=OSError('busy: \u5cf6')), redirect_stderr(io.StringIO()) as err:
            result = self.publish()
        self.assertEqual(result, {'retained_old': True, 'cleanup_error': r'busy: \u5cf6'})
        self.assertTrue(err.getvalue().isascii())
        self.assertIn('New build is live', err.getvalue())
        self.assertIn('build.old/', err.getvalue())
        self.assertEqual((self.live / ROWS).read_bytes(), b'new\n')
        self.assertEqual(snapshot(self.old), previous)
        build = mock.Mock()
        with self.assertRaisesRegex(ValueError, 'after verifying build/'):
            self.publish(build)
        build.assert_not_called()
        self.old.rename(self.root / 'inspected')
        self.assertFalse(self.publish()['retained_old'])

    def test_redirected_cwd_cannot_redirect_failed_stage_cleanup(self):
        other = self.root / 'elsewhere'
        bundle(other / 'build.new', b'unrelated')

        def fail(stage):
            os.chdir(other)
            raise RuntimeError('interrupted')

        with chdir(self.root), self.assertRaisesRegex(RuntimeError, 'interrupted'):
            pilot.atomic_publish(Path('.'), MANIFEST, fail, validate_bundle)
        self.assertEqual((other / 'build.new' / ROWS).read_bytes(), b'unrelated')
        self.assertFalse(self.stage.exists())

    def test_backup_changed_during_final_rename_is_retained(self):
        bundle(self.live, b'previous')
        rename = Path.rename

        def late_write(src, dst):
            if src == self.stage:
                (self.old / STUB).write_bytes(b'["late book"]')
            return rename(src, dst)

        with mock.patch.object(Path, 'rename', late_write), redirect_stderr(io.StringIO()):
            result = self.publish()
        self.assertTrue(result['retained_old'])
        self.assertIn('Modified', result['cleanup_error'])
        self.assertEqual((self.old / STUB).read_bytes(), b'["late book"]')
        self.assertEqual((self.live / ROWS).read_bytes(), b'new\n')

    def test_failed_restore_preserves_only_backup(self):
        bundle(self.live, b'previous')
        previous = snapshot(self.live)
        rename = Path.rename

        def fault(src, dst):
            if dst == self.live:
                raise OSError('locked')
            return rename(src, dst)

        with mock.patch.object(Path, 'rename', fault), self.assertRaisesRegex(RuntimeError, 'restore build.old/'):
            self.publish()
        self.assertEqual(snapshot(self.old), previous)
        self.assertFalse(self.stage.exists())
        self.assertFalse(self.live.exists())

    def fake_stat(self, target, mode, attributes=0):
        lstat = os.lstat

        def inspect(path, *args, **kwargs):
            if Path(path) == target:
                return SimpleNamespace(st_mode=mode, st_file_attributes=attributes)
            return lstat(path, *args, **kwargs)

        return mock.patch('os.lstat', inspect)

    def test_allowed_file_cannot_be_a_symlink(self):
        bundle(self.live)
        path, target = self.live / ROWS, self.root / 'personal.txt'
        path.rename(target)
        try:
            path.symlink_to(target)
        except OSError as error:
            # exFAT cannot make links. Windows can also require a symlink privilege.
            if (getattr(error, 'winerror', None) not in (1, 50, 1314)
                    and error.errno not in (errno.EPERM, errno.EACCES, errno.ENOTSUP, errno.ENOSYS)):
                raise
            path.touch()
            self.enterContext(self.fake_stat(path, stat.S_IFLNK))
        build = mock.Mock()
        with self.assertRaisesRegex(ValueError, 'Unsafe'):
            self.publish(build)
        build.assert_not_called()
        self.assertEqual(target.read_bytes(), b'new\n')

    def test_reparse_point_on_root_directory_or_file(self):
        bundle(self.live)
        build = mock.Mock()
        for path in (self.live, self.live / 'data', self.live / STUB):
            with self.subTest(path=path), self.fake_stat(path, path.stat().st_mode, stat.FILE_ATTRIBUTE_REPARSE_POINT):
                with self.assertRaisesRegex(ValueError, 'Unsafe'):
                    self.publish(build)
        build.assert_not_called()

    def test_unreadable_directory_is_not_silently_skipped(self):
        bundle(self.live)

        def unreadable(folder, *, followlinks, onerror):
            self.assertFalse(followlinks)
            onerror(PermissionError('unreadable'))

        with mock.patch('os.walk', unreadable), self.assertRaisesRegex(PermissionError, 'unreadable'):
            self.publish()
        self.assertFalse(self.stage.exists())


if __name__ == '__main__':
    unittest.main()
