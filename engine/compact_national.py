"""Read-only ZR01 national geometry. See docs/COMPACT-NATIONAL-READER.md."""
import functools
import hashlib
import re
import sqlite3
import struct
import sys
import threading
import zlib
from contextlib import closing, contextmanager
from dataclasses import dataclass
from itertools import pairwise

from .paths import ro_uri

APPLICATION_ID = 0x5A523031  # ZR01
PREFIX = struct.Struct('<HII')
LEAF = struct.Struct('<4fIHHI')
MAX_FILE = 1 << 30
MAX_PAGES = 131072
MAX_STYLES = 4096
MAX_BLOCK = 2 << 20
MAX_PAGE = 16 << 20
MAX_TILE_PAGES = 4096
MAX_TILE_BYTES = 32 << 20
MAX_GEOMETRY = 12 << 20
MAX_HITS = 100000


class NationalError(sqlite3.DatabaseError):
    """This national layer cannot supply a complete answer."""


def _check(ok, reason):
    if not ok:
        raise NationalError('Invalid national map: ' + reason)


@dataclass(frozen=True)
class Descriptor:
    """Supplied by trusted application code, never read from the map folder."""
    version: int
    size: int
    sha256: str
    pages: int

    def __post_init__(self):
        _check(type(self.version) is int and self.version == 1, 'unsupported version')
        _check(type(self.size) is int and 0 < self.size <= MAX_FILE and self.size % 4096 == 0, 'file size')
        _check(isinstance(self.sha256, str) and re.fullmatch('[0-9a-f]{64}', self.sha256), 'digest')
        _check(type(self.pages) is int and 0 < self.pages <= MAX_PAGES, 'page count')


def _identity(path):
    s = path.stat()
    return s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns


def _connect(path, compact):
    uri = ro_uri(path) + ('&immutable=1' if compact else '')
    db = sqlite3.connect(uri, uri=True, check_same_thread=False)
    try:
        db.execute('PRAGMA query_only=ON')
        if compact:
            db.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, MAX_BLOCK + 1024)
            db.execute('PRAGMA trusted_schema=OFF')
            db.execute('PRAGMA cache_size=-2048')
        return db
    except BaseException:
        db.close()
        raise


def open_national(path, descriptor=None):
    """Keep the original SQLite connection and queries for unmarked libraries."""
    if descriptor is not None:
        _check(isinstance(descriptor, Descriptor), 'descriptor')
        try:
            return Reader(path, descriptor)
        except (OSError, sqlite3.Error) as exc:
            raise NationalError(f'Cannot open national map: {exc}') from exc
    db = _connect(path, False)
    try:
        _check(db.execute('PRAGMA application_id').fetchone() == (0,), 'unknown or untrusted format')
        # A compact file with a cleared header must not masquerade as an original.
        conflict = db.execute("SELECT 1 FROM sqlite_schema WHERE lower(name) IN ('boxes','page','styles','rankplace') "
                              "OR (type='view' AND lower(name) IN ('feat','feat_idx')) LIMIT 1").fetchone()
        _check(not conflict, 'conflicting format markers')
        return db
    except BaseException:
        db.close()
        raise


def _schema(db, descriptor):
    _check(db.execute('PRAGMA application_id').fetchone() == (APPLICATION_ID,) and
           db.execute('PRAGMA user_version').fetchone() == (0,), 'format markers')
    _check(db.execute('PRAGMA page_size').fetchone() == (4096,) and
           db.execute('PRAGMA page_count').fetchone() == (descriptor.size // 4096,), 'SQLite page layout')
    # ZR01 fixes the SQL definitions, including the two ranking views. Ignore
    # SQLite's own autoindex and RTree shadow tables.
    expected = {
        'CREATE TABLE page(id INTEGER PRIMARY KEY,data BLOB NOT NULL)',
        'CREATE TABLE styles(id INTEGER PRIMARY KEY,layer TEXT,cls TEXT,z INTEGER)',
        'CREATE VIRTUAL TABLE boxes USING rtree(id,l,r,b,t,z,m)',
        'CREATE TABLE poi(id INTEGER PRIMARY KEY,cls TEXT,name TEXT,lon REAL,lat REAL)',
        'CREATE TABLE meta(key TEXT PRIMARY KEY,value TEXT)',
        'CREATE TABLE rankplace(id INTEGER PRIMARY KEY,cls TEXT,name TEXT,minx REAL,miny REAL,minz REAL)',
        'CREATE INDEX poi_lonlat ON poi(lon,lat)',
        'CREATE INDEX poi_cls ON poi(cls)',
        'CREATE INDEX rankplace_name ON rankplace(name)',
        "CREATE VIEW feat AS SELECT id,'place' AS layer,cls,name FROM rankplace",
        'CREATE VIEW feat_idx AS SELECT id,minx,miny,minz FROM rankplace',
    }
    for sql, in db.execute("SELECT sql FROM sqlite_schema WHERE sql IS NOT NULL AND "
                           "name NOT IN ('boxes_node','boxes_parent','boxes_rowid')"):
        _check(sql in expected, 'unexpected schema')
        expected.remove(sql)
    _check(not expected, 'incomplete schema')


def _bounds(l, r, b, t):
    # SQLite RTree rounds outwards to float32 at the world edges.
    return -180.0001 <= l <= r <= 180.0001 and -90.0001 <= b <= t <= 90.0001


_verify_lock = threading.Lock()


@functools.lru_cache(maxsize=1)
def _verify(path, descriptor, identity):
    """Authenticate before SQLite parses the file. Cache only immutable verification data."""
    _check(identity[2] == descriptor.size, 'length')
    digest = hashlib.sha256()
    remaining = descriptor.size
    with path.open('rb') as f:
        while remaining:
            chunk = f.read(min(remaining, 1 << 20))
            _check(chunk, 'short read')
            digest.update(chunk)
            remaining -= len(chunk)
    _check(digest.hexdigest() == descriptor.sha256 and _identity(path) == identity, 'file checksum')
    with closing(_connect(path, True)) as db:
        db.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 4096)
        _schema(db, descriptor)
        styles = []
        for i, layer, cls, z in db.execute('SELECT id,layer,cls,z FROM styles ORDER BY id'):
            _check(i == len(styles) < MAX_STYLES and type(z) is int and 0 <= z <= 30 and
                   all(isinstance(s, str) and 0 < len(s) <= 128 for s in (layer, cls)), 'style')
            styles.append((layer, cls, z))
        _check(styles, 'missing styles')
        count = 0
        for i, l, r, b, t, z, m in db.execute('SELECT * FROM boxes'):
            count += 1
            _check(count <= descriptor.pages and 1 <= i <= descriptor.pages and _bounds(l, r, b, t)
                   and 0 <= z <= 30 and z == int(z) and m == 30, 'page bounds')
        _check(count == descriptor.pages, 'missing box')
        _check(db.execute("SELECT rtreecheck('boxes')").fetchone() == ('ok',), 'spatial index')
        # Stream the authenticated blobs once. A tile can now check each page
        # independently, including swaps of two otherwise valid zlib streams.
        db.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, MAX_BLOCK + 1024)
        hashes = bytearray()
        total = 0
        for i, block in db.execute('SELECT id,data FROM page ORDER BY id'):
            _check(i == len(hashes) // 32 + 1 and i <= descriptor.pages, 'page id')
            _check(isinstance(block, bytes) and 0 < len(block) <= MAX_BLOCK, 'page size')
            total += len(block)
            _check(total <= descriptor.size, 'page data')
            hashes.extend(hashlib.sha256(block).digest())
        _check(len(hashes) == 32 * descriptor.pages, 'missing page')
    _check(_identity(path) == identity, 'file changed during verification')
    return tuple(styles), bytes(hashes)


def _restore(data, stride):
    """Undo byte shuffling of fixed-width records or int32 coordinates."""
    size, remainder = divmod(len(data), stride)
    _check(not remainder, 'unaligned data')
    restored = bytearray(len(data))
    for k in range(stride):
        restored[k::stride] = data[k * size:(k + 1) * size]
    return restored


def _geometry(blob):
    """Check all part lengths before handing bytes to the existing projector."""
    _check(16 <= len(blob) <= 1 << 20 and len(blob) % 4 == 0, 'geometry size')
    words = memoryview(blob).cast('i')
    _check(0 < words[0] <= (len(words) - 1) // 3, 'part count')
    offset = 1
    for _ in range(words[0]):
        _check(offset < len(words) and words[offset] > 0, 'point count')
        offset += 1 + 2 * words[offset]
    _check(offset == len(words), 'geometry length')


def _decode(raw, box, styles, args, hits, geometry_left):
    _check(len(raw) >= PREFIX.size, 'short prefix')
    count, names, size = PREFIX.unpack_from(raw)
    start = PREFIX.size + count * LEAF.size
    end = start + names
    _check(1 <= count <= 128 and end + size == len(raw), 'page layout')
    records = _restore(memoryview(raw)[PREFIX.size:start], LEAF.size)
    coords = _restore(memoryview(raw)[end:], 4)
    west, east, south, north, zoom = args
    left, right, bottom, top, z = box
    pos = 0
    for l, r, b, t, ident, style, length, n in LEAF.iter_unpack(records):
        _check(ident and style < len(styles), 'feature id or style')
        layer, cls, minz = styles[style]
        _check(minz == z and left <= l <= r <= right and bottom <= b <= t <= top, 'feature bounds')
        name = None
        if length != 65535:
            _check(start + length <= end, 'name length')
            name = raw[start:start + length].decode('utf-8')
            start += length
        _check(pos + n <= size, 'coordinate length')
        geom = memoryview(coords)[pos:pos + n]
        _geometry(geom)
        pos += n
        if r >= west and l <= east and t >= south and b <= north and minz <= zoom:
            _check(len(hits) < MAX_HITS, 'too many features')
            geometry_left -= n
            _check(geometry_left >= 0, 'tile geometry limit')
            hits.append((ident, layer, cls, name, minz, bytes(geom)))
    _check(start == end and pos == size, 'unused page data')
    return geometry_left


class _SupportCursor(sqlite3.Cursor):
    """SQLite can fail during iteration as well as during execute()."""
    def __init__(self, reader):
        super().__init__(reader.db)
        self.reader = reader

    def __iter__(self):
        with self.reader._read():
            yield from iter(super().fetchone, None)

    def fetchone(self):
        with self.reader._read():
            return super().fetchone()

    def fetchall(self):
        with self.reader._read():
            return super().fetchall()


class Reader:
    """One immutable SQLite handle per server thread. No decoded-page cache."""
    def __init__(self, path, descriptor):
        _check(sys.byteorder == 'little', 'unsupported coordinate byte order')
        self.path, self.descriptor = path, descriptor
        self.identity = _identity(path)
        with _verify_lock:
            self.styles, self.hashes = _verify(path, descriptor, self.identity)
        self.db = _connect(path, True)
        if not self.current(path, descriptor):
            self.close()
            raise NationalError('National map changed while opening')

    def current(self, path, descriptor):
        try:
            return (self.db is not None and self.path == path and self.descriptor == descriptor
                    and self.identity == _identity(path))
        except OSError:
            return False

    def close(self):
        db, self.db = self.db, None
        if db is not None:
            db.close()

    def execute(self, *args):
        with self._read():
            return _SupportCursor(self).execute(*args)

    def create_function(self, *args, **kwargs):
        return self.db.create_function(*args, **kwargs)

    @contextmanager
    def _read(self):
        _check(self.db is not None, 'closed reader')
        try:
            _check(_identity(self.path) == self.identity, 'file changed')
            yield self.db
            _check(_identity(self.path) == self.identity, 'file changed during read')
        except GeneratorExit:  # the caller stopped iterating a support query
            raise
        except BaseException as exc:
            self.close()
            if isinstance(exc, (OSError, UnicodeError, zlib.error, sqlite3.Error)):
                raise NationalError(f'National map read failed: {exc}') from exc
            raise

    def rows(self, args):
        """Return the complete ordered result, or retire the failed handle."""
        with self._read() as db:
            try:
                db.execute('BEGIN')
                return self._rows(args)
            finally:
                # Even an interrupted BEGIN can have opened a transaction.
                if db.in_transaction:
                    db.rollback()

    def _rows(self, args):
        hits = []
        budget = MAX_TILE_BYTES
        geometry_left = MAX_GEOMETRY
        # LEFT JOIN is deliberate. A missing page must fail even after earlier hits.
        pages = self.db.execute('SELECT i.id,l,r,b,t,z,p.data FROM boxes i LEFT JOIN page p ON p.id=i.id '
                                'WHERE r>=? AND l<=? AND t>=? AND b<=? AND z<=?', args)
        with closing(pages):
            for count, (i, l, r, b, t, z, block) in enumerate(pages, 1):
                _check(count <= MAX_TILE_PAGES and 1 <= i <= self.descriptor.pages, 'tile page count or id')
                _check(isinstance(block, bytes) and len(block) <= MAX_BLOCK and
                       hashlib.sha256(block).digest() == self.hashes[(i - 1) * 32:i * 32], 'page checksum')
                budget -= len(block)
                _check(budget > 0, 'tile byte limit')
                stream = zlib.decompressobj()
                limit = min(MAX_PAGE, budget)
                raw = stream.decompress(block, limit + 1)
                _check(len(raw) <= limit and stream.eof and not stream.unused_data, 'invalid or oversized stream')
                budget -= len(raw)
                geometry_left = _decode(raw, (l, r, b, t, z), self.styles, args, hits, geometry_left)
        hits.sort(key=lambda row: row[0])
        _check(all(a[0] != b[0] for a, b in pairwise(hits)), 'duplicate feature')
        return hits
