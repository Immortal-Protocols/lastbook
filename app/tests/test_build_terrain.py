"""Offline elevation checks. Run with python3 -B -m unittest app.tests.test_build_terrain."""
import hashlib
import io
import json
import math
import os
import sqlite3
import struct
import subprocess
import sys
import tempfile
import unittest
import zlib
from contextlib import closing, redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock
from urllib.error import HTTPError

try:
    import numpy as np
    import tifffile
except ImportError:
    terrain = None
else:
    from tools import build_terrain as terrain

requires_dem = unittest.skipIf(terrain is None, 'requires numpy and tifffile')


def write_dem(path, top, left, *, point=True, values=None, pad=0, nodata=None, compression=None):
    """One degree of WGS84. The default plane rises 160 m east and 640 m south."""
    if values is None:
        rows, cols = (600, 600) if pad else (32, 24)
        offset = (0 if point else .5) - pad
        x = (np.arange(cols + 2 * pad) + offset) / cols
        y = (np.arange(rows + 2 * pad) + offset) / rows
        values = 1000 + 160 * x + 640 * y[:, None]
    values = np.asarray(values, dtype=np.float32)
    sx, sy = (1 / (n - 2 * pad) for n in reversed(values.shape))
    keys = (1, 1, 0, 3, 1024, 0, 1, 2, 1025, 0, 1, 2 if point else 1, 2048, 0, 1, 4326)
    tags = [(34735, 'H', len(keys), keys, False),
            (33550, 'd', 3, (sx, sy, 0), False),
            (33922, 'd', 6, (0, 0, 0, left - pad * sx, top + pad * sy, 0), False)]
    if nodata is not None:
        tags.append((42113, 's', 0, str(nodata), False))
    path.parent.mkdir(parents=True, exist_ok=True)
    tifffile.imwrite(path, values, metadata=None, extratags=tags, compression=compression)
    return path


def decode_png(blob):
    """Decode the builder's RGB8 PNG with its single IDAT and Up row filters."""
    if (blob[:8] != b'\x89PNG\r\n\x1a\n' or struct.unpack_from('>IIBB', blob, 16) != (256, 256, 8, 2)
            or blob[37:41] != b'IDAT'):
        raise ValueError('expected a 256x256 terrain RGB PNG')
    raw = np.frombuffer(zlib.decompress(blob[41:]), np.uint8).reshape(256, 769)
    if not (raw[:, 0] == 2).all():
        raise ValueError('expected Up filters')
    rgb = np.cumsum(raw[:, 1:], axis=0, dtype=np.uint8).reshape(256, 256, 3)
    return (rgb @ np.array([65536, 256, 1])) / 10 - 10000


@requires_dem
class RasterTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(terrain.init, {})
        self.src = Path(tmp.name)

    def test_xyz_pixel_heights_for_both_naming_conventions_in_every_quadrant(self):
        for top, left, usgs, sw in [(52, 5, 'n52e005', 'N51_00_E005'),
                                    (52, -79, 'n52w079', 'N51_00_W079'),
                                    (-3, 5, 's03e005', 'S04_00_E005'),
                                    (0, -79, 'n00w079', 'S01_00_W079')]:
            cog = f'Copernicus_DSM_COG_10_{sw}_00_DEM'
            for point in (False, True):
                with self.subTest(top=top, left=left, point=point):
                    src = self.src / f'box-{usgs}-{point}'
                    rel = Path(usgs) / 'dem.tif'
                    if point:
                        rel = Path(cog if left < 0 else '.') / f'{cog}.tif'
                    path = write_dem(src / rel, top, left, point=point)
                    cells = terrain.cells(src)
                    self.assertEqual(cells, {(top, left): path})
                    terrain.init(cells)
                    # Check actual z12 pixel centres against the analytic plane.
                    x = int((180 + left + .5) / 360 * 4096)
                    y = int((1 - math.asinh(math.tan(math.radians(top - .5))) / math.pi) * 2048)
                    h = terrain.sample(*terrain.tile_lonlat(12, x, y, 256))
                    decoded = decode_png(terrain.png(h))
                    for row, col in [(0, 0), (93, 161), (255, 255)]:
                        lon = (x + (col + .5) / 256) * 360 / 4096 - 180
                        lat = math.degrees(math.atan(math.sinh(math.pi * (1 - (y + (row + .5) / 256) / 2048))))
                        expected = 1000 + 160 * (lon - left) + 640 * (top - lat)
                        self.assertAlmostEqual(decoded[row, col], expected, delta=.2)

    def test_usgs_pixel_collars(self):
        for pad in (2, 6):
            write_dem(self.src / 'n52e005/dem.tif', 52, 5, point=False, pad=pad)
            terrain.init(terrain.cells(self.src))
            h = terrain.sample(np.array([5.25]), np.array([51.75]))
            self.assertAlmostEqual(h[0, 0], 1200, delta=.02)

    def test_point_interpolation_across_degree_edges_and_change_of_spacing(self):
        for top, width in [(51, 8), (50, 12)]:
            for left in (5, 6):
                name = terrain.cop_name(top - 1, left)
                x = left - 5 + np.arange(width) / width
                y = 51 - top + np.arange(12) / 12
                write_dem(self.src / f'{name}.tif', top, left, values=160 * x + 640 * y[:, None])
        terrain.init(terrain.cells(self.src))
        lon = np.array([5.375, 5.98, 6., 6.01])
        lat = np.array([50.5, 50.01, 50., 49.99])
        expected = 160 * (lon - 5) + 640 * (51 - lat[:, None])
        np.testing.assert_allclose(terrain.sample(lon, lat), expected, atol=.01)

    def test_global_mercator_limits(self):
        self.assertEqual(terrain.tile_box(8, (-180, -90, 180, 90)), (0, 0, 256, 256))
        for top, left, key in [(86, -180, (0, 0)), (-85, 179, (255, 255))]:
            _, keys = terrain.plan({(top, left): 'file'}, None, False)
            self.assertIn(key, keys)
            self.assertTrue(all(0 <= x < 256 and 0 <= y < 256 for x, y in keys))

    def test_missing_data_sea_level_and_below_sea_level(self):
        values = np.repeat([[0, -25, -32768, np.nan, 9999]], 4, axis=1)
        write_dem(self.src / 'Copernicus_DSM_COG_10_N51_00_E005_00_DEM.tif',
                  52, 5, values=np.tile(values, (20, 1)), nodata=9999)
        terrain.init(terrain.cells(self.src))
        h = terrain.sample(np.array([5.1, 5.3, 5.5, 5.7, 5.9, 6.1]), np.array([51.5]))
        np.testing.assert_allclose(h[0], [0, -25, np.nan, np.nan, np.nan, np.nan])
        decoded = decode_png(terrain.png(np.pad(h, ((0, 255), (0, 250)))))
        np.testing.assert_allclose(decoded[0, :6], [0, -25, 0, 0, 0, 0])

    def test_reject_one_degree_georeferencing_errors(self):
        for top, left in [(51, 5), (53, 5), (52, 4), (52, 6)]:
            with self.subTest(top=top, left=left):
                write_dem(self.src / 'Copernicus_DSM_COG_10_N51_00_E005_00_DEM.tif', top, left)
                with self.assertRaises(ValueError):
                    terrain.init(terrain.cells(self.src))
                    terrain.sample(np.array([5.5]), np.array([51.5]))

    def test_exact_equator_and_western_boundary(self):
        write_dem(self.src / 'Copernicus_DSM_COG_10_S01_00_W079_00_DEM.tif', 0, -79)
        terrain.init(terrain.cells(self.src))
        self.assertEqual(terrain.sample(np.array([-79.]), np.array([0.]))[0, 0], 1000)


@requires_dem
class BuildTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.src = self.root / 'H\u00f6hen'
        self.out = self.root / 'derived/geo/terrain.sqlite'
        self.args = ['--src', str(self.src), '--out', str(self.out), '--workers', '1',
                     '--bbox=5.50,51.50,5.51,51.51']
        self.cog = self.src / 'Copernicus_DSM_COG_10_N51_00_E005_00_DEM.tif'

    def cli(self, *args):
        env = dict(os.environ, PYTHONIOENCODING='ascii:strict')
        p = subprocess.run([sys.executable, '-B', terrain.__file__, *self.args, *args],
                           env=env, capture_output=True, timeout=120)
        p.stdout.decode('ascii')
        p.stderr.decode('ascii')
        return p

    def test_ascii_cli_bbox_metadata_and_finalize(self):
        write_dem(self.cog, 52, 5)
        # Another cached cell outside the requested box must not be opened.
        (self.src / self.cog.name.replace('E005', 'E008')).write_bytes(b'bad')
        label = 'H\u00f6hen \u2603'
        p = self.cli('--source', label, '--finalize')
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn(b'done:', p.stdout)
        with closing(sqlite3.connect(self.out)) as db:
            self.assertEqual(db.execute('PRAGMA integrity_check').fetchall(), [('ok',)])
            self.assertEqual(set(db.execute('SELECT DISTINCT z FROM tile')), {(z,) for z in range(4, 13)})
            self.assertFalse(db.execute("SELECT 1 FROM sqlite_master WHERE name='done'").fetchone())
            meta = dict(db.execute('SELECT key,value FROM meta'))
            self.assertTrue(meta['built'])
            self.assertEqual(meta['bbox'], '5.5,51.5,5.51,51.51')
            for credit in [terrain.NOTICE, terrain.LICENCE, terrain.DISCLAIMER, label]:
                self.assertIn(credit, meta['source'])
            tiles = db.execute('SELECT x,y,png FROM tile WHERE z=12').fetchall()
            self.assertLessEqual(len(tiles), 4)
            x, y, blob = tiles[0]
            lon, lat = terrain.tile_lonlat(12, x, y, 256)
            expected = 1000 + 160 * (lon[128] - 5) + 640 * (52 - lat[128])
            self.assertAlmostEqual(decode_png(blob)[128, 128], expected, delta=.2)
        previous = self.out.read_bytes()
        self.cog.write_bytes(b'broken TIFF')
        self.assertNotEqual(self.cli().returncode, 0)
        self.assertEqual(self.out.read_bytes(), previous)

    def test_swap_failure_preserves_previous_file_and_retry_resumes(self):
        write_dem(self.src / 'n52e005/dem.tif', 52, 5, point=False)
        self.out.parent.mkdir(parents=True)
        with closing(sqlite3.connect(self.out)) as previous:
            previous.execute('CREATE TABLE original(x)')
        before = self.out.read_bytes()
        args = self.args + ['--source', 'local survey']
        with mock.patch.object(terrain, 'urlopen', side_effect=AssertionError('unexpected network')), \
                mock.patch.object(terrain.os, 'replace', side_effect=PermissionError('locked')), \
                self.assertRaises(PermissionError):
            terrain.main(args)
        self.assertEqual(self.out.read_bytes(), before)
        log = io.StringIO()
        with redirect_stdout(log):
            terrain.main(args)
        self.assertIn('0 to go', log.getvalue())
        with closing(sqlite3.connect(self.out)) as db:
            self.assertEqual(dict(db.execute('SELECT * FROM meta'))['source'], 'local survey')
            self.assertTrue(db.execute('SELECT 1 FROM done').fetchone())
        self.assertEqual(list(self.out.parent.iterdir()), [self.out])

    def test_empty_or_invalid_input_never_publishes(self):
        write_dem(self.cog, 52, 5, values=np.full((4, 5), np.nan))
        with self.assertRaisesRegex(ValueError, 'no valid terrain'):
            terrain.main(self.args)
        self.assertFalse(self.out.exists())
        for value in ['1,2,1,3', '-181,1,0,2', '1,nan,3,4', '0,1,2,91', '1,5,3,4', 'bad']:
            with self.subTest(value=value), self.assertRaises((ValueError, terrain.argparse.ArgumentTypeError)):
                terrain.bbox(value)

    def test_original_cli_defaults_and_legacy_wal_checkpoint(self):
        write_dem(self.src / 'n01e000/dem.tif', 1, 0, point=False)
        self.out.parent.mkdir(parents=True)
        with closing(sqlite3.connect(self.out)) as db:
            db.executescript('PRAGMA journal_mode=WAL; CREATE TABLE done(x INT,y INT,h8 BLOB,PRIMARY KEY(x,y)) WITHOUT ROWID;'
                             'CREATE TABLE meta(key TEXT PRIMARY KEY,value TEXT);')
        # The old script writes in place. Simulate completed z8..12 and a
        # crash before it writes the low zooms or credits.
        with closing(sqlite3.connect(self.out)) as db:
            db.execute('CREATE TABLE tile(z INT,x INT,y INT,png BLOB,PRIMARY KEY(z,x,y)) WITHOUT ROWID')
            h = np.full((256, 256), 45, np.float32)
            db.execute('INSERT INTO done VALUES (128,127,?)', (h.tobytes(),))
            for z in range(8, 13):
                n = 2 ** (z - 8)
                db.execute('INSERT INTO tile VALUES (?,?,?,?)', (z, 128*n, 127*n, terrain.png(h)))
            db.commit()
        log = io.StringIO()
        with mock.patch.multiple(terrain, SRC=self.src, OUT=self.out), redirect_stdout(log):
            terrain.main(['--bbox=0.1,0.2,0.3,0.4', '--workers', '1'])
        self.assertIn('1 supertiles already built', log.getvalue())
        with closing(sqlite3.connect(self.out)) as db:
            terrain.verify(db, 'USGS 3DEP 1 arc-second DEM (library-data/geography/usgs/Elevation/1)')
            self.assertEqual(decode_png(db.execute('SELECT png FROM tile WHERE z=8').fetchone()[0])[0, 0], 45)

    def test_custom_src_requires_explicit_out(self):
        write_dem(self.cog, 52, 5)
        err = io.StringIO()
        with mock.patch.object(terrain, 'OUT', self.out), redirect_stderr(err), self.assertRaises(SystemExit) as cm:
            terrain.main(['--src', str(self.src), '--workers', '1'])
        self.assertEqual(cm.exception.code, 2)
        self.assertIn('--out', err.getvalue())
        self.assertFalse(self.out.exists())

    def test_timestamp_only_change_reuses_stage_and_content_change_cleans_stale_stage(self):
        write_dem(self.cog, 52, 5, values=np.full((32, 24), 250.0, np.float32))
        with mock.patch.object(terrain.os, 'replace', side_effect=PermissionError('locked')), \
                redirect_stdout(io.StringIO()), self.assertRaises(PermissionError):
            terrain.main(self.args)
        stages = list(self.out.parent.glob('*.building'))
        self.assertEqual(len(stages), 1)
        st = self.cog.stat()
        os.utime(self.cog, ns=(st.st_atime_ns, st.st_mtime_ns + 60_000_000_000))
        log = io.StringIO()
        with redirect_stdout(log):
            terrain.main(self.args)
        self.assertIn('0 to go', log.getvalue())
        self.assertEqual(list(self.out.parent.iterdir()), [self.out])

        # Genuine content change uses a fresh stage and cleans up any older stage after publication.
        with mock.patch.object(terrain.os, 'replace', side_effect=PermissionError('locked')), \
                redirect_stdout(io.StringIO()), self.assertRaises(PermissionError):
            terrain.main(self.args)
        old_stage, = self.out.parent.glob('*.building')
        write_dem(self.cog, 52, 5, values=np.full((32, 24), 410.0, np.float32))
        with redirect_stdout(io.StringIO()):
            terrain.main(self.args)
        self.assertFalse(old_stage.exists())
        self.assertEqual(list(self.out.parent.iterdir()), [self.out])
        with closing(sqlite3.connect(self.out)) as db:
            self.assertAlmostEqual(decode_png(db.execute('SELECT png FROM tile WHERE z=12 LIMIT 1').fetchone()[0])[0, 0], 410.0, places=1)

    def test_ordinary_usgs_resume_matches_fresh_build(self):
        write_dem(self.src / 'n01e000/dem.tif', 1, 0, point=False)
        write_dem(self.src / 'n01e001/dem.tif', 1, 1, point=False)
        # First build just the western cell under the ordinary default CLI.
        with mock.patch.multiple(terrain, SRC=self.src, OUT=self.out), redirect_stdout(io.StringIO()):
            terrain.main(['--bbox=0.1,0.1,0.9,0.9', '--workers', '1'])
        # Resuming the full default build reuses the completed western supertile and finishes the eastern one.
        log = io.StringIO()
        with mock.patch.multiple(terrain, SRC=self.src, OUT=self.out), redirect_stdout(log):
            terrain.main(['--workers', '1'])
        self.assertIn('2 supertiles already built, 2 to go', log.getvalue())
        fresh = self.out.with_name('fresh.sqlite')
        with mock.patch.multiple(terrain, SRC=self.src, OUT=fresh), redirect_stdout(io.StringIO()):
            terrain.main(['--workers', '1'])
        with closing(sqlite3.connect(self.out)) as resumed, closing(sqlite3.connect(fresh)) as clean:
            self.assertEqual(resumed.execute('SELECT z,x,y,png FROM tile ORDER BY z,x,y').fetchall(),
                             clean.execute('SELECT z,x,y,png FROM tile ORDER BY z,x,y').fetchall())

    def test_deflate_compressed_copernicus_geotiff(self):
        write_dem(self.cog, 52, 5, point=True, compression='deflate')
        with redirect_stdout(io.StringIO()):
            terrain.main(self.args)
        with closing(sqlite3.connect(self.out)) as db:
            z, x, y, blob = db.execute('SELECT z,x,y,png FROM tile WHERE z=12 LIMIT 1').fetchone()
        lon, lat = terrain.tile_lonlat(z, x, y, 256)
        grid = decode_png(blob)
        expected = 1000 + 160 * (lon[128] - 5) + 640 * (52 - lat[128])
        self.assertAlmostEqual(float(grid[128, 128]), float(expected), delta=0.2)

    def test_unrelated_sibling_building_file_is_preserved(self):
        write_dem(self.cog, 52, 5, values=np.full((32, 24), 300.0, np.float32))
        self.out.parent.mkdir(parents=True, exist_ok=True)
        unrelated_text = self.out.with_name(f'{self.out.name}.0123456789abcdef.building')
        unrelated_text.write_text('do not delete\n', encoding='utf-8')
        unrelated_db = self.out.with_name(f'{self.out.name}.fedcba9876543210.building')
        with closing(sqlite3.connect(unrelated_db)) as db:
            db.execute('CREATE TABLE notes(x TEXT)')
            db.execute("INSERT INTO notes VALUES ('keep')")
            db.commit()
        with redirect_stdout(io.StringIO()):
            terrain.main(self.args)
        self.assertEqual(unrelated_text.read_text(encoding='utf-8'), 'do not delete\n')
        with closing(sqlite3.connect(unrelated_db)) as db:
            self.assertEqual(db.execute('SELECT x FROM notes').fetchall(), [('keep',)])
        with closing(sqlite3.connect(self.out)) as db:
            tables = {name for name, in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            self.assertNotIn(terrain.STAGE_TABLE, tables)

    def test_concurrent_build_same_output_is_refused(self):
        write_dem(self.cog, 52, 5)
        self.out.parent.mkdir(parents=True, exist_ok=True)
        lock = self.out.with_name(f'{self.out.name}.lock')
        lock.write_text('99999\n', encoding='ascii')
        with self.assertRaisesRegex(ValueError, 'another build is active'):
            terrain.main(self.args)
        self.assertTrue(lock.exists())
        self.assertFalse(self.out.exists())
        lock.unlink()
        with redirect_stdout(io.StringIO()):
            terrain.main(self.args)
        self.assertTrue(self.out.exists())
        self.assertFalse(lock.exists())


@requires_dem
class FetchTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.src = root / 'cache'
        self.data = write_dem(root / 'data.tif', 0, -79).read_bytes()
        self.args = ['--fetch-copernicus', '--src', str(self.src), '--bbox=-79,-1,-78,0']
        self.path = self.src / 'Copernicus_DSM_COG_10_S01_00_W079_00_DEM.tif'

    def response(self, data):
        response = io.BytesIO(data)
        response.status = 200
        response.headers = {'Content-Length': str(len(self.data))}
        return response

    def test_one_cell_verified_receipt_and_offline_cache_check(self):
        with mock.patch.object(terrain, 'urlopen', return_value=self.response(self.data)) as fetch:
            terrain.main(self.args)
            terrain.main(self.args)
            self.assertEqual(fetch.call_count, 1)
        self.assertEqual(self.path.read_bytes(), self.data)
        info = json.loads(self.path.with_suffix('.tif.json').read_text(encoding='utf-8'))
        self.assertEqual(info, {'url': f'{terrain.BUCKET}/{self.path.stem}/{self.path.name}',
                                'bytes': len(self.data), 'sha256': hashlib.sha256(self.data).hexdigest()})
        self.path.write_bytes(self.data[:-1] + bytes([self.data[-1] ^ 1]))
        with self.assertRaisesRegex(ValueError, 'receipt mismatch'):
            terrain.main(['--src', str(self.src), '--out', str(self.src / 'test.sqlite')])

    def test_missing_is_absent_other_failures_leave_no_tif(self):
        with mock.patch.object(terrain, 'urlopen', side_effect=HTTPError('url', 404, 'missing', {}, None)):
            terrain.main(self.args)
        with mock.patch.object(terrain, 'urlopen', side_effect=HTTPError('url', 503, 'busy', {}, None)), \
                self.assertRaises(HTTPError):
            terrain.main(self.args)
        for data in (self.data[:-1], b'x' * len(self.data)):
            with mock.patch.object(terrain, 'urlopen', return_value=self.response(data)), \
                    self.assertRaises(ValueError):
                terrain.main(self.args)
        self.assertEqual(list(self.src.iterdir()), [])


if __name__ == '__main__':
    unittest.main()
