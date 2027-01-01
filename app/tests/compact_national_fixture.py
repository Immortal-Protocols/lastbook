"""Tiny independent ZR01 writer for synthetic tests only."""
import hashlib
import sqlite3
import struct
import zlib
from contextlib import closing
from itertools import groupby

from engine.compact_national import Descriptor
from tools.build_map import MAP_SCHEMA, bbox, pack

BOX = ('SELECT f.id,f.layer,f.cls,f.name,f.minz,f.geom FROM feat_idx i JOIN feat f ON f.id=i.id '
       'WHERE i.maxx>=? AND i.minx<=? AND i.maxy>=? AND i.miny<=? AND i.minz<=? ORDER BY f.id')
PLACES = ("SELECT f.id,f.cls,f.name,i.minx,i.miny,i.minz FROM feat f JOIN feat_idx i ON f.id=i.id "
          "WHERE f.layer='place' AND i.minz<=10 ORDER BY f.id")


def receipt(path, pages=4):
    return Descriptor(1, path.stat().st_size, hashlib.sha256(path.read_bytes()).hexdigest(), pages)


def shuffle(data, width):
    return b''.join(data[k::width] for k in range(width))


def build(original, compact):
    # Interleaved IDs and two features on the same page far enough apart for
    # a query to touch the page but neither feature. Include an empty string.
    features = [
        (17, 'place', 'city', 'Caf\u00e9 \u5317', 5, [[10.25, 40.25]]),
        (3, 'road', 'primary', None, 5, [[10.21, 40.21, 10.26, 40.26]]),
        (2, 'place', 'town', 'West', 8, [[10.27, 40.27]]),
        (99, 'place', 'town', '', 8, [[-7.75, 12.5]]),
        (43, 'land', 'park', 'Park', 12, [[10.25, 40.25, 10.251, 40.25, 10.25, 40.251, 10.25, 40.25]]),
        (8, 'road', 'path', None, 16, [[10.25, 40.25, 10.251, 40.249], [10.251, 40.249, 10.252, 40.25]]),
    ]
    with closing(sqlite3.connect(original)) as src, closing(sqlite3.connect(compact)) as dst:
        for db in (src, dst):
            db.executescript('PRAGMA synchronous=OFF; PRAGMA journal_mode=MEMORY;')
        src.executescript(MAP_SCHEMA)
        for i, layer, cls, name, z, parts in features:
            src.execute('INSERT INTO feat VALUES (?,?,?,?,?,?)', (i, layer, cls, name, z, pack(parts)))
            src.execute('INSERT INTO feat_idx VALUES (?,?,?,?,?,?,30)', (i, *bbox(parts), z))
        dst.executescript('''
            PRAGMA page_size=4096;
            PRAGMA application_id=0x5A523031;
            CREATE TABLE poi(id INTEGER PRIMARY KEY,cls TEXT,name TEXT,lon REAL,lat REAL);
            CREATE TABLE meta(key TEXT PRIMARY KEY,value TEXT);
            CREATE TABLE rankplace(id INTEGER PRIMARY KEY,cls TEXT,name TEXT,minx REAL,miny REAL,minz REAL);
            CREATE INDEX rankplace_name ON rankplace(name);
            CREATE INDEX poi_lonlat ON poi(lon,lat);
            CREATE INDEX poi_cls ON poi(cls);
            CREATE VIEW feat AS SELECT id,'place' AS layer,cls,name FROM rankplace;
            CREATE VIEW feat_idx AS SELECT id,minx,miny,minz FROM rankplace;
            CREATE VIRTUAL TABLE boxes USING rtree(id,l,r,b,t,z,m);
            CREATE TABLE page(id INTEGER PRIMARY KEY,data BLOB NOT NULL);
            CREATE TABLE styles(id INTEGER PRIMARY KEY,layer TEXT,cls TEXT,z INTEGER);
        ''')
        for db in (src, dst):
            db.execute("INSERT INTO poi VALUES (1,'clinic','Clinic',10.25,40.25)")
            db.execute("INSERT INTO meta VALUES ('source','synthetic')")
        src.commit()
        dst.executemany('INSERT INTO rankplace VALUES (?,?,?,?,?,?)', src.execute(PLACES))
        rows = src.execute('SELECT f.minz,f.id,layer,cls,name,geom,minx,maxx,miny,maxy '
                           'FROM feat f JOIN feat_idx i ON i.id=f.id ORDER BY f.minz,f.id DESC')
        styles = {}
        for page, (z, group) in enumerate(groupby(rows, lambda row: row[0]), 1):
            records, names, coords = bytearray(), bytearray(), bytearray()
            group = list(group)
            for _, i, layer, cls, name, geom, *bounds in group:
                style = styles.setdefault((layer, cls, z), len(styles))
                label = (name or '').encode('utf-8')
                records.extend(struct.pack('<4fIHHI', *bounds, i, style, 65535 if name is None else len(label), len(geom)))
                names.extend(label)
                coords.extend(geom)
            raw = struct.pack('<HII', len(group), len(names), len(coords)) + shuffle(records, 28) + names + shuffle(coords, 4)
            dst.execute('INSERT INTO page VALUES (?,?)', (page, zlib.compress(raw)))
            l, r, b, t = zip(*(row[-4:] for row in group))
            dst.execute('INSERT INTO boxes VALUES (?,?,?,?,?,?,30)', (page, min(l), max(r), min(b), max(t), z))
        dst.executemany('INSERT INTO styles VALUES (?,?,?,?)', ((i, *key) for key, i in styles.items()))
        dst.commit()
    return receipt(compact)
