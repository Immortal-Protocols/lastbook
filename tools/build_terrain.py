"""Build offline terrain-RGB tiles (Web Mercator, z4-12) for derived/geo/terrain.sqlite.

  python tools/build_terrain.py [--bbox W,S,E,N] [--workers N]
  python tools/build_terrain.py --fetch-copernicus --src CACHE --bbox W,S,E,N
  python tools/build_terrain.py --src CACHE --out FILE [--bbox W,S,E,N] [--finalize]

USGS 3DEP 1 arc-second by default. See docs/MAPS.md for the Copernicus
WorldDEM-30 licence, notices and cache layout. Only --fetch-copernicus uses the network.
"""
import argparse, hashlib, json, math, os, re, sqlite3, struct, sys, tempfile, time, warnings, zlib
from concurrent.futures import ProcessPoolExecutor, as_completed
from contextlib import closing
from functools import lru_cache
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import urlopen

import numpy as np
import tifffile

HERE = Path(__file__).resolve().parent.parent
SRC = HERE / 'library-data/geography/usgs/Elevation/1/TIFF/current'
OUT = HERE / 'derived/geo/terrain.sqlite'
MAXZ, SUPERZ, MINZ = 12, 8, 4
SPAN = 2 ** (MAXZ - SUPERZ)          # z12 tiles per z8 supertile edge (16)
PX = 256 * SPAN                      # 4096 px
USGS = 'USGS 3DEP 1 arc-second DEM (library-data/geography/usgs/Elevation/1)'
BUCKET = 'https://copernicus-dem-30m.s3.amazonaws.com'
COP_NAME = re.compile(r'Copernicus_DSM_COG_10_([NS])(\d{2})_00_([EW])(\d{3})_00_DEM')
LICENCE = 'https://documentation.dataspace.copernicus.eu/APIs/SentinelHub/Data/DEM/resources/license/License-COPDEM-30.pdf'
NOTICE = ('produced using Copernicus WorldDEM-30 \u00a9 DLR e.V. 2010-2014 and \u00a9 Airbus Defence and Space GmbH '
          '2014-2018 provided under COPERNICUS by the European Union and ESA; all rights reserved.')
DISCLAIMER = ('The organisations in charge of the Copernicus programme by law or by delegation do not incur any '
              'liability for any use of the Copernicus WorldDEM-30.')


def bbox(value):
    west, south, east, north = map(float, value.split(','))
    if not (-180 <= west < east <= 180 and -90 <= south < north <= 90):
        raise argparse.ArgumentTypeError('expected W,S,E,N in degrees, west < east and south < north')
    return west, south, east, north


def cop_name(south, left):
    lat = 'N' if south >= 0 else 'S'
    lon = 'E' if left >= 0 else 'W'
    return f'Copernicus_DSM_COG_10_{lat}{abs(south):02}_00_{lon}{abs(left):03}_00_DEM'


def cells(src=SRC):
    """Map NW corners to USGS subdirectories or flat/nested AWS GeoTIFFs."""
    out = {}
    for entry in src.iterdir():
        m = re.fullmatch(r'([ns])(\d+)([ew])(\d+)', entry.name)
        if m:
            top = int(m[2]) * (1 if m[1] == 'n' else -1)
            left = int(m[4]) * (1 if m[3] == 'e' else -1)
            tif = next(entry.glob('*.tif'), None)
        else:
            m = COP_NAME.fullmatch(entry.stem if entry.suffix == '.tif' else entry.name)
            if not m:
                continue
            top = int(m[2]) * (1 if m[1] == 'N' else -1) + 1  # name is SW
            left = int(m[4]) * (1 if m[3] == 'E' else -1)
            tif = entry if entry.suffix else entry / (entry.name + '.tif')
        if tif and tif.is_file():
            if not (-90 < top <= 90 and -180 <= left < 180) or (top, left) in out:
                raise ValueError(f'invalid or duplicate terrain cell: {entry}')
            out[top, left] = tif
    return out


def read_dem(path, key):
    """Return heights, position of sample [0,0], and independent pixel spacings."""
    top, left = key
    with tifffile.TiffFile(path) as tf:
        pg = tf.pages[0]
        tie = pg.tags['ModelTiepointTag'].value
        sx, sy, _ = pg.tags['ModelPixelScaleTag'].value
        geo = tf.geotiff_metadata or {}
        raster = geo.get('GTRasterTypeGeoKey', 1)
        if (len(pg.shape) != 2 or min(pg.shape) < 2 or len(tie) != 6 or raster not in (1, 2)
                or geo.get('GTModelTypeGeoKey', 2) != 2 or not (sx > 0 and sy > 0)):
            raise ValueError(f'expected a north-up geographic elevation grid: {path}')
        # A tiepoint need not refer to pixel (0,0). Area ties refer to corners;
        # point ties (AWS GLO-30) already refer to the sample itself.
        x = tie[3] - tie[0] * sx
        y = tie[4] + tie[1] * sy
        h, w = pg.shape
        # 3DEP can have a two- or six-pixel collar. AWS omits shared east/south
        # posts, and changes the number of columns with latitude.
        for offset, step, size in ((left - x, sx, w), (y - top, sy, h)):
            pad = round(offset / step)
            span = (size - 2 * pad) * step
            degree = abs(span - 1) < 1e-6 or (raster == 2 and abs(span - step - 1) < 1e-6)
            if not degree or not 0 <= pad <= 6 or abs(offset / step - pad) >= .01:
                raise ValueError(f'GeoTIFF does not match NW corner {key} or one-degree extent: {path}')
        if raster == 1:
            x += sx / 2
            y -= sy / 2
        a = pg.asarray().astype(np.float32, copy=False)
        if 42113 in pg.tags:  # GDAL_NODATA (an untagged zero is valid sea level)
            a[a == float(pg.tags[42113].value)] = np.nan
    a[(a < -1000) | ~np.isfinite(a)] = np.nan
    return a, x, y, sx, sy


def receipt(path, url):
    with path.open('rb') as f:
        digest = hashlib.file_digest(f, 'sha256').hexdigest()
    return {'url': url, 'bytes': path.stat().st_size, 'sha256': digest}


def verify_cache(path):
    sidecar = path.with_suffix('.tif.json')
    if sidecar.exists():
        url = f'{BUCKET}/{path.stem}/{path.name}'
        actual = receipt(path, url)
        if json.loads(sidecar.read_text(encoding='utf-8')) != actual:
            raise ValueError(f'cache receipt mismatch: {path}')
        return actual['sha256']
    return None


def fetch_copernicus(src, bounds):
    """Download only. A 404 is absent coverage, other errors must surface."""
    src.mkdir(parents=True, exist_ok=True)
    west, south, east, north = bounds
    for lat in range(math.floor(south), math.ceil(north)):
        for lon in range(math.floor(west), math.ceil(east)):
            name = cop_name(lat, lon)
            path = src / (name + '.tif')
            if path.exists():
                if not verify_cache(path):
                    raise ValueError(f'no receipt for existing file: {path}')
                print(f'cached {name}', flush=True)
                continue
            url = f'{BUCKET}/{name}/{path.name}'
            try:
                response = urlopen(url, timeout=90)
            except HTTPError as exc:
                if exc.code != 404:
                    raise
                exc.close()
                print(f'absent {name} (404)', flush=True)
                continue
            with response, tempfile.TemporaryDirectory(dir=src) as tmp:
                staged = Path(tmp) / path.name
                expected = int(response.headers['Content-Length'])
                with staged.open('wb') as f:
                    while chunk := response.read(1024 * 1024):
                        f.write(chunk)
                if response.status != 200 or staged.stat().st_size != expected:
                    raise ValueError(f'incomplete download: {name}')
                read_dem(staged, (lat + 1, lon))
                info = receipt(staged, url)
                record = staged.with_suffix('.tif.json')
                record.write_text(json.dumps(info, indent=2) + '\n', encoding='utf-8')
                os.replace(record, src / record.name)
                os.replace(staged, path)
                print(f"{name}: {expected} bytes sha256={info['sha256']}", flush=True)


CELLS = None


def init(mapping):
    global CELLS
    CELLS = mapping
    dem.cache_clear()


@lru_cache(maxsize=10)
def dem(key):
    return read_dem(CELLS[key], key)


def point_edges(a, top, left, east, south):
    """Restore shared AWS posts where available before bilinear interpolation."""
    h, w = a.shape
    right = -180 if left == 179 else left + 1
    east = east and (top, right) in CELLS
    south = south and (top - 1, left) in CELLS
    if not (east or south):
        return a
    result = np.pad(a, ((0, int(south)), (0, int(east))), mode='edge')
    if east:
        result[:h, w] = dem((top, right))[0][:, 0]
    if south:
        # Spacing in longitude can change across a latitude band.
        below, _, _, step, _ = dem((top - 1, left))
        row = below[0]
        if (top - 1, right) in CELLS:
            row = np.append(row, dem((top - 1, right))[0][0, 0])
        result[h] = np.interp(np.arange(result.shape[1]) / w, np.arange(row.size) * step, row)
    return result


def tile_lonlat(z, x, y, n):
    """Pixel-centre longitudes (n,) and latitudes (n,) for an n-px square covering tile z/x/y."""
    t = (np.arange(n) + 0.5) / n
    lon = (x + t) / 2 ** z * 360 - 180
    merc = math.pi * (1 - 2 * (y + t) / 2 ** z)
    lat = np.degrees(np.arctan(np.sinh(merc)))
    return lon, lat


def sample(lon, lat):
    """Bilinear heights (m) on the lon x lat grid; NaN where there is no source data."""
    H = np.full((lat.size, lon.size), np.nan, np.float32)
    for top in range(math.ceil(lat.max()), math.ceil(lat.min()) - 1, -1):
        for left in range(math.floor(lon.min()), math.floor(lon.max()) + 1):
            if (top, left) not in CELLS:
                continue
            rows = np.nonzero((lat <= top) & (lat > top - 1))[0]
            cols = np.nonzero((lon >= left) & (lon < left + 1))[0]
            if not rows.size or not cols.size:
                continue
            a, ox, oy, sx, sy = dem((top, left))
            fr = (oy - lat[rows]) / sy
            fc = (lon[cols] - ox) / sx
            if ox == left and oy == top:
                a = point_edges(a, top, left, fc.max() > a.shape[1] - 1, fr.max() > a.shape[0] - 1)
            r0 = np.clip(np.floor(fr).astype(int), 0, a.shape[0] - 2); c0 = np.clip(np.floor(fc).astype(int), 0, a.shape[1] - 2)
            wr = np.clip(fr - r0, 0, 1)[:, None].astype(np.float32); wc = np.clip(fc - c0, 0, 1)[None, :].astype(np.float32)
            v = (a[np.ix_(r0, c0)] * (1 - wr) * (1 - wc) + a[np.ix_(r0 + 1, c0)] * wr * (1 - wc)
                 + a[np.ix_(r0, c0 + 1)] * (1 - wr) * wc + a[np.ix_(r0 + 1, c0 + 1)] * wr * wc)
            H[np.ix_(rows, cols)] = v
    return H


def png(h):
    """256x256 heights (m, NaN = sea level) -> terrain-RGB PNG bytes (filter 'Up' per row for compression)."""
    v = np.clip(np.round((np.nan_to_num(h, nan=0.0) + 10000) * 10), 0, 2 ** 24 - 1).astype(np.uint32)
    rgb = np.stack([(v >> 16) & 255, (v >> 8) & 255, v & 255], -1).astype(np.uint8).reshape(h.shape[0], -1)
    up = rgb.copy(); up[1:] = rgb[1:] - rgb[:-1]
    raw = np.hstack([np.full((h.shape[0], 1), 2, np.uint8), up]).tobytes()
    chunk = lambda t, d: struct.pack('>I', len(d)) + t + d + struct.pack('>I', zlib.crc32(t + d) & 0xffffffff)
    return (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', h.shape[1], h.shape[0], 8, 2, 0, 0, 0))
            + chunk(b'IDAT', zlib.compress(raw, 6)) + chunk(b'IEND', b''))


def down(H):
    """Halve resolution, ignoring NaN (mean of available samples)."""
    s = H.reshape(H.shape[0] // 2, 2, H.shape[1] // 2, 2)
    with warnings.catch_warnings(), np.errstate(invalid='ignore'):
        warnings.filterwarnings('ignore', 'Mean of empty slice', RuntimeWarning)
        return np.nanmean(s, axis=(1, 3)).astype(np.float32) if np.isnan(s).any() else s.mean(axis=(1, 3))


def supertile(args, clip=None):
    """Build every z8..z12 tile inside one z8 tile. Returns (tiles, z8 heights)."""
    x8, y8 = args
    lon, lat = tile_lonlat(SUPERZ, x8, y8, PX)
    if clip:
        x0, y0, x1, y1 = clip
        cols = slice(max(0, x0 - x8 * SPAN) * 256, (x1 - x8 * SPAN) * 256)
        rows = slice(max(0, y0 - y8 * SPAN) * 256, (y1 - y8 * SPAN) * 256)
        H = np.full((PX, PX), np.nan, np.float32)
        H[rows, cols] = sample(lon[cols], lat[rows])
    else:
        H = sample(lon, lat)
    if np.isnan(H).all():
        return [], None
    out = []
    for z in range(MAXZ, SUPERZ - 1, -1):
        n = 2 ** (z - SUPERZ)
        for j in range(n):
            for i in range(n):
                h = H[j * 256:(j + 1) * 256, i * 256:(i + 1) * 256]
                if not np.isnan(h).all():
                    out.append((z, x8 * n + i, y8 * n + j, png(h)))
        if z > SUPERZ:
            H = down(H)
    return out, H


def tile_box(z, bounds):
    """XYZ ranges (exclusive ends), clipped at the Web Mercator poles."""
    west, south, east, north = bounds
    n = 2 ** z

    def y(lat):
        lat = max(-85.05112878, min(85.05112878, lat))
        return min(n, max(0, (1 - math.asinh(math.tan(math.radians(lat))) / math.pi) * n / 2))

    return (math.floor((west + 180) * n / 360), math.floor(y(north)),
            math.ceil((east + 180) * n / 360), math.ceil(y(south)))


def plan(mapping, bounds, legacy):
    """The original USGS CLI selects whole supertiles, including adjacent cells."""
    selected, keys = {}, set()
    for (top, left), path in mapping.items():
        w, s, e, n = left, top - 1, left + 1, top
        if bounds:
            w, s, e, n = max(w, bounds[0]), max(s, bounds[1]), min(e, bounds[2]), min(n, bounds[3])
            if w > e or s > n or (not legacy and (w == e or s == n)):
                continue
        if legacy:
            w, s, e, n = left, max(-84, top - 1), left + 1, min(84, top)
        x0, y0, x1, y1 = tile_box(SUPERZ, (w, s, e, n))
        if legacy and s == 0:  # the old inclusive southern limit at the equator
            y1 += 1
        if x0 < x1 and y0 < y1:
            selected[top, left] = path
            keys.update((x, y) for x in range(x0, x1) for y in range(y0, y1))
    if not keys:
        raise ValueError('no source cells in the requested Web Mercator area')
    return mapping if legacy else selected, sorted(keys, key=lambda k: (k[1] // 2, k[0], k[1]))


def lower_zooms(db):
    """Reduce z8 checkpoints four at a time instead of loading every z8 into RAM."""
    keys = set(db.execute('SELECT x,y FROM done WHERE h8 IS NOT NULL'))
    level = {}
    for z in range(SUPERZ - 1, MINZ - 1, -1):
        nxt = {}
        for x, y in {(x // 2, y // 2) for x, y in keys}:
            q = np.full((512, 512), np.nan, np.float32)
            for dy in (0, 1):
                for dx in (0, 1):
                    child = 2 * x + dx, 2 * y + dy
                    if child not in keys:
                        continue
                    if z == SUPERZ - 1:
                        blob, = db.execute('SELECT h8 FROM done WHERE x=? AND y=?', child).fetchone()
                        h = np.frombuffer(blob, np.float32).reshape(256, 256)
                    else:
                        h = level[child]
                    q[dy * 256:(dy + 1) * 256, dx * 256:(dx + 1) * 256] = h
            h = down(q)
            nxt[x, y] = h
            db.execute('INSERT OR REPLACE INTO tile VALUES (?,?,?,?)', (z, x, y, png(h)))
        level, keys = nxt, nxt.keys()


def build_tiles(db, mapping, keys, clip, workers, source):
    db.executescript('''
        PRAGMA journal_mode=DELETE;
        CREATE TABLE IF NOT EXISTS tile(z INT, x INT, y INT, png BLOB, PRIMARY KEY(z,x,y)) WITHOUT ROWID;
        CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT);
        CREATE TABLE IF NOT EXISTS done(x INT, y INT, h8 BLOB, PRIMARY KEY(x,y)) WITHOUT ROWID;
    ''')
    finished = set(db.execute('SELECT x,y FROM done'))
    todo = [k for k in keys if k not in finished]
    print(f'{len(finished)} supertiles already built, {len(todo)} to go', flush=True)
    t0, ntiles = time.time(), 0
    with ProcessPoolExecutor(workers, initializer=init, initargs=(mapping,)) as pool:
        # Let completed futures release their PNGs as soon as SQLite has them.
        jobs = (pool.submit(_job, key, clip) for key in todo)
        for i, f in enumerate(as_completed(jobs), 1):
            tiles, h8, key = f.result()
            db.executemany('INSERT OR REPLACE INTO tile VALUES (?,?,?,?)', tiles)
            db.execute('INSERT OR REPLACE INTO done VALUES (?,?,?)',
                       (*key, None if h8 is None else h8.astype(np.float32).tobytes()))
            ntiles += len(tiles)
            db.commit()
            if i % 50 == 0:
                print(f'{i}/{len(todo)} supertiles, {ntiles:,} tiles, {time.time() - t0:.0f}s', flush=True)
    lower_zooms(db)
    db.executemany('INSERT OR REPLACE INTO meta VALUES (?,?)',
                   [('built', time.strftime('%Y-%m-%dT%H:%M:%S')), ('source', source)])
    db.commit()


def _job(key, clip):
    tiles, h = supertile(key, clip)
    return tiles, h, key


def verify(db, source):
    if db.execute('PRAGMA integrity_check').fetchall() != [('ok',)]:
        raise ValueError('terrain database failed integrity_check')
    meta = dict(db.execute('SELECT key,value FROM meta'))
    if not meta.get('built') or meta.get('source') != source:
        raise ValueError('missing or incorrect terrain metadata')
    for z in range(MINZ, MAXZ + 1):
        row = db.execute('SELECT png FROM tile WHERE z=? LIMIT 1', (z,)).fetchone()
        if not row or not row[0] or not row[0].startswith(b'\x89PNG\r\n\x1a\n'):
            raise ValueError(f'no valid terrain at zoom {z}')


def has_journal(path):
    return any(Path(str(path) + ext).exists() for ext in ('-wal', '-shm', '-journal'))


def resume_usgs(out, db):
    # Older builds used WAL. Opening a clean WAL database read-only can itself
    # create -shm/-wal files. If an interrupted build left a journal, let SQLite
    # recover it and close the connection before checking for active readers.
    uri = out.resolve().as_uri() + ('?mode=rw' if has_journal(out) else '?immutable=1')
    with closing(sqlite3.connect(uri, uri=True)) as old:
        if old.execute("SELECT 1 FROM sqlite_master WHERE name='done'").fetchone():
            meta = dict(old.execute('SELECT key,value FROM meta'))
            if meta.get('source', USGS) == USGS and 'bbox' not in meta:
                old.backup(db)


STAGE_TABLE = '_build_terrain_stage'
STAGE_TOKEN = re.compile(r'^[0-9a-f]{16}$')


def mark_stage(db, out_name):
    db.execute(f'CREATE TABLE IF NOT EXISTS {STAGE_TABLE}(target TEXT PRIMARY KEY)')
    db.execute(f'INSERT OR REPLACE INTO {STAGE_TABLE} VALUES (?)', (out_name,))
    db.commit()


def is_owned_stage(path, out):
    """True only for an inactive stage database created by build_terrain for out."""
    prefix, suffix = f'{out.name}.', '.building'
    if not (path.is_file() and not path.is_symlink()
            and path.name.startswith(prefix) and path.name.endswith(suffix)):
        return False
    token = path.name[len(prefix):-len(suffix)]
    if not STAGE_TOKEN.fullmatch(token):
        return False
    try:
        uri = path.resolve().as_uri() + '?mode=ro'
        with closing(sqlite3.connect(uri, uri=True, timeout=0)) as db:
            row = db.execute(f"SELECT target FROM {STAGE_TABLE} WHERE target=? LIMIT 1", (out.name,)).fetchone()
            return bool(row)
    except (OSError, sqlite3.Error):
        return False


def build(src, out, bounds, workers, label, finalize, legacy):
    mapping, keys = plan(cells(src), bounds, legacy)
    copernicus = [p for p in mapping.values() if COP_NAME.fullmatch(p.stem)]
    if copernicus and len(copernicus) != len(mapping):
        raise ValueError('use separate source folders for Copernicus and USGS')
    clip = tile_box(MAXZ, bounds) if bounds and not legacy else None
    source = label or USGS
    digests = {}
    if copernicus:
        source = f'{NOTICE} {DISCLAIMER} {LICENCE}'
        if label:
            source += ' ' + label
        for path in copernicus:
            verified = verify_cache(path)
            if verified:
                digests[path] = verified

    # Scope resumable work to input content (not mtime) so touching a file does
    # not abandon a completed stage, while genuine content changes rebuild cleanly.
    inputs = []
    for path in sorted(mapping.values()):
        digest = digests.get(path)
        if digest is None:
            with path.open('rb') as stream:
                digest = hashlib.file_digest(stream, 'sha256').hexdigest()
        inputs.append((str(path.resolve()), path.stat().st_size, digest))
    token = hashlib.sha256(repr((inputs, bounds, legacy, source)).encode()).hexdigest()[:16]
    out.parent.mkdir(parents=True, exist_ok=True)
    lock = out.with_name(f'{out.name}.lock')
    try:
        fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError as exc:
        raise ValueError(f'another build is active for {out} (remove stale {lock.name} only if no build is running)') from exc
    try:
        with os.fdopen(fd, 'w', encoding='ascii') as handle:
            handle.write(f'{os.getpid()}\n')
        stage = out.with_name(f'{out.name}.{token}.building')
        t0 = time.time()
        with closing(sqlite3.connect(stage)) as db:
            tables = {name for name, in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if tables and STAGE_TABLE not in tables and not (tables <= {'tile', 'meta', 'done'}):
                raise ValueError(f'refusing to use unrelated file as stage: {stage}')
            mark_stage(db, out.name)
            data_tables = tables - {STAGE_TABLE}
            if legacy and out.exists() and not data_tables:
                resume_usgs(out, db)
            # A failed Windows replace can leave an already compacted stage.
            if not (finalize and data_tables == {'tile', 'meta'}):
                build_tiles(db, mapping, keys, clip, workers, source)
                if clip:
                    db.execute("INSERT OR REPLACE INTO meta VALUES ('bbox', ?)", (','.join(map(str, bounds)),))
                    db.commit()
                if finalize:
                    db.execute('DROP TABLE done')
                    db.commit()
            db.execute(f'DROP TABLE IF EXISTS {STAGE_TABLE}')
            db.commit()
            if finalize and db.execute('PRAGMA freelist_count').fetchone()[0]:
                db.execute('VACUUM')
            verify(db, source)
            count, = db.execute('SELECT count(*) FROM tile').fetchone()
        # Do not let SQLite replay another database's journal on the new file.
        if has_journal(out):
            with closing(sqlite3.connect(stage)) as db:
                mark_stage(db, out.name)
            raise ValueError('close the existing terrain database and checkpoint its journal first')
        try:
            os.replace(stage, out)  # same directory, old output remains in place on failure
        except BaseException:
            if stage.exists():
                with closing(sqlite3.connect(stage)) as db:
                    mark_stage(db, out.name)
            raise
        for stale in out.parent.glob(f'{out.name}.*.building'):
            if is_owned_stage(stale, out):
                try:
                    stale.unlink()
                except OSError:
                    pass
        print(f'done: {len(keys)} supertiles, {count:,} tiles in {time.time() - t0:.1f}s', flush=True)
    finally:
        try:
            lock.unlink()
        except OSError:
            pass


def main(argv=None):
    ap = argparse.ArgumentParser(description='Build offline terrain-RGB tiles from USGS 3DEP or Copernicus GLO-30.')
    ap.add_argument('--bbox', type=bbox, metavar='W,S,E,N', help='limit in degrees (default: everything)')
    ap.add_argument('--workers', type=int, default=24)
    ap.add_argument('--src', type=Path, help='local GeoTIFF folder (default: USGS 3DEP; requires --out)')
    ap.add_argument('--out', type=Path, help='output SQLite file (default: derived/geo/terrain.sqlite)')
    ap.add_argument('--source', help='source label (added to mandatory notices for Copernicus)')
    ap.add_argument('--fetch-copernicus', action='store_true', help='only cache S3 tiles for --bbox in --src')
    ap.add_argument('--finalize', action='store_true', help='remove build checkpoints and compact before publication')
    a = ap.parse_args(argv)
    if a.workers < 1:
        ap.error('--workers must be positive')
    if a.fetch_copernicus:
        if not a.src or not a.bbox or a.out or a.source or a.finalize:
            ap.error('--fetch-copernicus requires --src and --bbox only')
        return fetch_copernicus(a.src, a.bbox)
    if a.src and not a.out:
        ap.error('--src requires an explicit --out so the default US terrain database is not overwritten')
    legacy = not (a.src or a.out or a.source or a.finalize)
    build(a.src or SRC, a.out or OUT, a.bbox, a.workers, a.source, a.finalize, legacy)


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        sys.exit(str(exc).encode('ascii', 'backslashreplace').decode('ascii'))
