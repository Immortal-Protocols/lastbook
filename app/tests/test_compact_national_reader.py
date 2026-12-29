"""Offline generated parity and refusal checks for the national map reader."""
import json
import math
import sqlite3
import struct
import tempfile
import threading
import unittest
import zlib
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, patch

import server
from app.tests.compact_national_fixture import BOX, PLACES, build, receipt
from engine import compact_national as compact
from tools.build_map import MAP_SCHEMA

WORLD = (-180, 180, -90, 90, 18)


def tile(z, lon=10.25, lat=40.25):
    n = 1 << z
    return z, int((lon + 180) * n / 360), int((1 - math.asinh(math.tan(math.radians(lat))) / math.pi) * n / 2)


class NationalReader(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.root = Path(tmp.name) / 'maps #1%'
        cls.geo = cls.root / 'derived/geo'
        cls.geo.mkdir(parents=True)
        cls.legacy = cls.root / 'legacy'
        cls.original = cls.legacy / 'derived/geo/national.sqlite'
        cls.original.parent.mkdir(parents=True)
        cls.path = cls.geo / 'national.sqlite'
        cls.trusted = build(cls.original, cls.path)
        cls.good = cls.path.read_bytes()

    def setUp(self):
        self.old = self.enterContext(closing(compact.open_national(self.original)))
        self.local = self.enterContext(closing(sqlite3.connect(':memory:')))
        self.local.executescript(MAP_SCHEMA)
        self.enterContext(patch.multiple(server, HERE=self.root, LIB=self.root, _tls=threading.local(),
                                         NATIONAL_DESCRIPTOR=self.trusted, _socal={'cells': set()},
                                         MAPDB=self.root / 'map', CROPDB=self.root / 'crop', TERRAINDB=self.root / 'terrain',
                                         WATERDB=self.root / 'water', BLDGDB=self.root / 'buildings'))
        self.enterContext(patch.object(server, 'mapdb', return_value=self.local))
        self.addCleanup(self.close_server)
        for cached in (server._map_tile, server.map_contents, server.socal_classes):
            cached.cache_clear()
            self.addCleanup(cached.cache_clear)

    def close_server(self):
        if hasattr(server._tls, 'national_map'):
            server._tls.national_map.close()
            del server._tls.national_map

    def changed(self, sql, args=()):
        """Pin a deliberately faulty fixture to exercise checks *past* the file hash."""
        path = self.root / 'fault.sqlite'
        path.write_bytes(self.good)
        with closing(sqlite3.connect(path)) as db, db:
            db.executescript('PRAGMA synchronous=OFF; PRAGMA journal_mode=MEMORY;')
            db.execute(sql, args)
        return path, receipt(path)

    def test_original_connection_and_support_queries(self):
        self.assertIs(type(self.old), sqlite3.Connection)
        reader = server.national_mapdb()
        for db in (self.old, reader):
            self.assertEqual(db.execute('PRAGMA query_only').fetchone(), (1,))
        for sql in ('SELECT * FROM poi', 'SELECT * FROM meta', PLACES):
            self.assertEqual(reader.execute(sql).fetchall(), self.old.execute(sql).fetchall())
        self.assertEqual(server.near(40.25, 10.25, ['clinic'])[0]['name'], 'Clinic')
        # A registered function belongs to just one SQLite connection.
        for _ in range(2):
            db, dedupe = server._poi_sources(-119, 33, -118, 34)[-1]
            self.assertTrue(dedupe)
            self.assertEqual(db.execute('SELECT socal(cls,lon,lat) FROM poi').fetchone(), (0,))
            db.close()
        self.assertEqual(self.old.execute(BOX, WORLD).fetchall(), server.national_mapdb().rows(WORLD))

    def test_map_contents_respects_trust(self):
        with patch.object(server, 'NATIONAL_DESCRIPTOR', None):
            self.assertEqual(server.map_contents()['layers'], [])
        server.map_contents.cache_clear()
        self.assertEqual(server.map_contents()['layers'], ['clinic'])
        self.assertFalse(hasattr(server._tls, 'national_map'))

    def test_schema_lookups_use_sqlite_master(self):
        connect = sqlite3.connect
        statements = []

        def traced(*args, **kwargs):
            db = connect(*args, **kwargs)
            db.set_trace_callback(statements.append)
            return db

        compact._verify.cache_clear()  # Exercise the compact schema check even after a previous open.
        with patch.object(sqlite3, 'connect', traced):
            for path, descriptor in ((self.original, None), (self.path, self.trusted)):
                statements.clear()
                with self.subTest(path=path), closing(compact.open_national(path, descriptor)):
                    sql = '\n'.join(s for s in statements if not s.startswith('--')).lower()
                    self.assertIn('from sqlite_master', sql)
                    self.assertNotRegex(sql, r'\b(sqlite_schema|table_xinfo|returning|strict)\b')

    def test_legacy_reopens_after_failed_candidate(self):
        key = tile(12)
        with patch.multiple(server, HERE=self.legacy, NATIONAL_DESCRIPTOR=None):
            original = server.national_mapdb()
            self.assertIs(type(original), sqlite3.Connection)
            expected = server.map_tile(*key)
        with patch.object(server, 'NATIONAL_DESCRIPTOR', replace(self.trusted, sha256='0' * 64)):
            with self.assertRaises(compact.NationalError):
                server.map_tile(*key)
        self.assertFalse(hasattr(server._tls, 'national_map'))
        self.assertEqual(server.map_tile(*key), expected)
        reader = server.national_mapdb()
        with patch.multiple(server, HERE=self.legacy, NATIONAL_DESCRIPTOR=None):
            self.assertEqual(server._map_tile.__wrapped__(*key, 'retry'), expected)
            self.assertIsNone(reader.db)

    def test_changed_identity_retires_handle_before_cache_hit(self):
        key = tile(12)
        expected = server.map_tile(*key)
        reader = server.national_mapdb()
        with patch.object(compact, '_identity', side_effect=FileNotFoundError):
            with self.assertRaises(compact.NationalError):
                server.map_tile(*key)
        self.assertIsNone(reader.db)
        self.assertEqual(server.map_tile(*key), expected)

    def test_untrusted_file_cannot_reuse_a_cached_legacy_tile(self):
        key = tile(8)
        with patch.object(server, 'NATIONAL_DESCRIPTOR', None):
            with patch.object(server, 'HERE', self.legacy):
                self.assertTrue(json.loads(server.map_tile(*key))['layers'])
            self.close_server()
            with self.assertRaises(compact.NationalError):
                server.map_tile(*key)

    def test_disabled_reader_keeps_cached_base_tiles_with_incomplete_national_file(self):
        base = self.root / 'base'
        geo = base / 'derived/geo'
        geo.mkdir(parents=True)
        (geo / 'national-status.json').write_text('{"state":"complete"}')
        path = geo / 'national.sqlite'
        # Use the generated features as the detailed map, with no national layer.
        with patch.multiple(server, HERE=base, NATIONAL_DESCRIPTOR=None, mapdb=lambda: self.old):
            detail = server.map_tile(*tile(12))
            overview = server.map_tile(*tile(8))
            covered = tile(16, 10.27, 40.27)  # Inside one detailed cell around the generated town.
            town = server.map_tile(*covered)
            self.assertTrue(json.loads(detail)['layers'])
            self.assertTrue(json.loads(overview)['layers'])
            self.assertTrue(json.loads(town)['layers'])

            with patch.object(server, 'national_mapdb', wraps=server.national_mapdb) as national:
                self.assertEqual(server.map_tile(*tile(12)), detail)
                path.write_bytes(self.good[:32])  # Incomplete SQLite header.
                self.assertEqual(server.map_tile(*tile(12)), detail)
                server._map_tile.cache_clear()  # Force the overview to come from disk.
                self.assertEqual(server.map_tile(*tile(8)), overview)
                server._socal['cells'] = None  # Recompute coverage for an uncached detail tile.
                self.assertEqual(server.map_tile(*covered), town)
                national.assert_not_called()

            path.write_bytes(self.good)
            with self.assertRaises(compact.NationalError):
                server.map_tile(*tile(9))  # A miss must still reject unpinned ZR01.
            self.assertFalse(hasattr(server._tls, 'national_map'))

    def test_support_query_interruption_closes_reader(self):
        for fetch in (list, lambda c: c.fetchone(), lambda c: c.fetchall()):
            reader = server.national_mapdb()
            cursor = reader.execute('SELECT name FROM rankplace')
            reader.db.set_progress_handler(lambda: 1, 1)
            with self.assertRaises(compact.NationalError):
                fetch(cursor)
            self.assertIsNone(reader.db)
            self.assertEqual(server.national_mapdb().execute('SELECT name FROM poi').fetchone(), ('Clinic',))

    def test_rows_at_edges_zooms_and_misses(self):
        reader = server.national_mapdb()
        args = [(*WORLD[:4], z) for z in (4, 5, 7, 8, 11, 12, 15, 16, 18)]
        args.extend([(0, 1, 21, 22, 18), (60, 61, 2, 3, 18)])
        for l, r, b, t, z in self.old.execute('SELECT minx,maxx,miny,maxy,minz FROM feat_idx'):
            args.extend([(l, l, b, b, z), (r, r, t, t, z), (r + 1e-7, r + 2e-7, t, t, z), (l, r, b, t, z - 1)])
        for box in args:
            self.assertEqual(reader.rows(box), self.old.execute(BOX, box).fetchall(), box)
        self.assertEqual([r[0] for r in reader.rows(WORLD)], [2, 3, 8, 17, 43, 99])
        self.assertFalse(reader.db.in_transaction)

    def test_tile_bytes_through_server_without_cache(self):
        misses = [tile(4), tile(14, -77, 8)]
        for key in [tile(z) for z in (5, 8, 11, 12, 16)] + misses:
            with patch.multiple(server, HERE=self.legacy, NATIONAL_DESCRIPTOR=None):
                expected = server._map_tile.__wrapped__(*key, 'legacy')
            actual = server._map_tile.__wrapped__(*key, 'compact')
            self.assertEqual(actual, expected)
            self.assertEqual(bool(json.loads(actual)['layers']), key not in misses)

    def test_trust_and_marker_conflicts(self):
        for desc in (None, replace(self.trusted, sha256='0' * 64), replace(self.trusted, pages=5)):
            with self.assertRaises(compact.NationalError):
                compact.open_national(self.path, desc)
        for kwargs in (dict(version=2), dict(sha256='bad'), dict(size=compact.MAX_FILE + 4096), dict(pages=0)):
            with self.assertRaises(compact.NationalError):
                replace(self.trusted, **kwargs)
        for sql in ('PRAGMA application_id=0', 'PRAGMA application_id=2345', 'PRAGMA user_version=2'):
            path, desc = self.changed(sql)
            for pin in (None, desc):
                with self.assertRaises(compact.NationalError):
                    compact.open_national(path, pin)

    def test_truncation_and_same_size_corruption_before_sqlite(self):
        path = self.root / 'damaged.sqlite'
        for data in (self.good[:-1], self.good[:-1] + bytes([self.good[-1] ^ 1])):
            path.write_bytes(data)
            with patch.object(sqlite3, 'connect', side_effect=AssertionError), self.assertRaises(compact.NationalError):
                compact.open_national(path, self.trusted)
            path.unlink()

    def test_schema_bounds_and_missing_or_oversized_pages(self):
        for sql in ('DROP TABLE meta', 'DROP VIEW feat', 'DELETE FROM styles WHERE id=0',
                    'UPDATE boxes SET l=-400 WHERE id=1', 'DELETE FROM boxes WHERE id=2',
                    'DELETE FROM page WHERE id=2', f'UPDATE page SET data=zeroblob({compact.MAX_BLOCK + 4096}) WHERE id=2'):
            candidate = self.changed(sql)
            with self.subTest(sql=sql), self.assertRaises(compact.NationalError):
                compact.open_national(*candidate)

    def test_damaged_streams_and_record_lengths(self):
        original = server.national_mapdb().execute('SELECT data FROM page WHERE id=2').fetchone()[0]
        raw = zlib.decompress(original)
        bad = bytearray(raw)
        bad[10:14] = b'\xff' * 4  # corrupt shuffled bounds
        for block in (original[:-1], original[:-1] + bytes([original[-1] ^ 1]), original + zlib.compress(b''),
                      zlib.compress(b''), zlib.compress(raw[:-1]), zlib.compress(bad),
                      zlib.compress(struct.pack('<H', 129) + raw[2:])):
            with closing(compact.open_national(*self.changed('UPDATE page SET data=? WHERE id=2', (block,)))) as db:
                with self.assertRaises(compact.NationalError):
                    db.rows(WORLD)
                self.assertIsNone(db.db)

    def test_cache_and_bounded_inflation(self):
        reader = server.national_mapdb()
        self.assertEqual(reader.db.execute('PRAGMA cache_size').fetchone(), (-2048,))
        self.assertEqual(len(reader.hashes), 32 * self.trusted.pages)
        self.assertEqual(compact._verify.cache_info().maxsize, 1)
        self.assertEqual(reader.db.getlimit(sqlite3.SQLITE_LIMIT_LENGTH), compact.MAX_BLOCK + 1024)
        block = zlib.compress(bytes(compact.MAX_PAGE + 1))
        inflater = Mock(wraps=zlib.decompressobj())
        with closing(compact.open_national(*self.changed('UPDATE page SET data=? WHERE id=1', (block,)))) as db:
            with patch.object(zlib, 'decompressobj', return_value=inflater), self.assertRaisesRegex(
                    compact.NationalError, 'oversized'):
                db.rows((*WORLD[:4], 5))
        inflater.decompress.assert_called_once_with(block, compact.MAX_PAGE + 1)
        inflater.flush.assert_not_called()
        for name, value in (('MAX_TILE_BYTES', 250), ('MAX_TILE_PAGES', 1), ('MAX_HITS', 2), ('MAX_GEOMETRY', 40)):
            with patch.object(compact, name, value), self.assertRaises(compact.NationalError):
                server.national_mapdb().rows(WORLD)

    def test_bad_second_page_never_publishes_partial_tile(self):
        reader = server.national_mapdb()
        reader.hashes = reader.hashes[:32] + bytes(32) + reader.hashes[64:]
        key = tile(8)
        with patch.object(server, 'national_status', return_value={'state': 'complete'}):
            with self.assertRaisesRegex(compact.NationalError, 'checksum'):
                server.map_tile(*key)
        self.assertIsNone(reader.db)
        self.assertEqual(server._map_tile.cache_info().currsize, 0)
        self.assertFalse((self.geo / 'tilecache').exists())
        with patch.object(server, 'national_mapdb', return_value=self.old):
            expected = server._map_tile.__wrapped__(*key, 'legacy')
        self.assertEqual(server.map_tile(*key), expected)

    def test_http_refusal_without_server_or_socket(self):
        request = Mock(path='/api/map/tile/8/135/96?v=test')
        with patch.object(server, 'NATIONAL_DESCRIPTOR', None):
            server.Handler.do_GET(request)
        request.send_json.assert_called_once_with({'error': 'National map unavailable.'}, 503, cache='no-store')
        self.assertFalse(hasattr(server._tls, 'national_map'))

    def test_interrupt_and_denied_rollback_release_and_reopen(self):
        for deny in (False, True):
            reader = server.national_mapdb()
            db = reader.db
            interrupted, rollbacks = [], []

            def cancel():
                if db.in_transaction and not interrupted:
                    interrupted.append(True)
                    return 1
                return 0

            def authorize(action, op, *_):
                if action == sqlite3.SQLITE_TRANSACTION and op == 'ROLLBACK':
                    rollbacks.append(op)
                    if deny:
                        return sqlite3.SQLITE_DENY
                return sqlite3.SQLITE_OK

            db.set_authorizer(authorize)
            db.set_progress_handler(cancel, 1)
            with self.assertRaises(compact.NationalError):
                reader.rows(WORLD)
            self.assertTrue(interrupted and rollbacks)
            self.assertIsNone(reader.db)
            with self.assertRaises(sqlite3.ProgrammingError):
                db.execute('SELECT 1')
            with closing(sqlite3.connect(self.path, timeout=0)) as writer:
                writer.execute('BEGIN EXCLUSIVE')
                writer.rollback()
            self.assertEqual(server.national_mapdb().rows(WORLD), self.old.execute(BOX, WORLD).fetchall())


if __name__ == '__main__':
    unittest.main()
