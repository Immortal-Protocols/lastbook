"""Small shared water fixture and desktop tests. See docs/WATER-GEOMETRY.md."""

from contextlib import closing
import json
import math
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

from engine import water_geometry as codec
from tools import build_water


ROOT = Path(__file__).resolve().parents[2]
LON, LAT = -71.3664, 41.8388
NAME = 'Fixture Pond'


def create_fixture(root):
    roots = [root / name for name in ('legacy', 'compact')]
    geo = roots[0] / 'derived/geo'
    geo.mkdir(parents=True)
    source = geo / 'water.sqlite'
    with patch.object(build_water, 'DB', source), closing(build_water.open_db()) as db, db:
        ring = [(LON, LAT), (LON + .006, LAT), (LON + .005, LAT + .005), (LON, LAT)]
        db.execute("INSERT INTO feat VALUES (1,'water','water',?,4,?,'fixture')", (NAME, build_water.pack([ring])))
        db.execute('INSERT INTO feat_idx VALUES (1,?,?,?,?,4,18)', (LON, LON + .006, LAT, LAT + .005))
        build_water.add_point(db, 'fixture', 'one', 'lake', NAME, LAT + .001, LON + .002,
                              {'area_acres': 33.1, 'state': 'RI'}, 'Fixture')
        db.execute("CREATE VIRTUAL TABLE water_fts USING fts5(name, other, tokenize='unicode61')")
        db.execute("INSERT INTO water_fts VALUES (?, '')", (NAME,))
    with closing(sqlite3.connect(geo / 'map.sqlite')) as db:
        db.executescript('''
            CREATE TABLE feat(id INTEGER PRIMARY KEY, layer TEXT, cls TEXT, name TEXT, minz INTEGER, geom BLOB);
            CREATE VIRTUAL TABLE feat_idx USING rtree(id,minx,maxx,miny,maxy,minz,maxz);
        ''')
    with closing(sqlite3.connect(geo / 'places.sqlite')) as db:
        db.executescript('''
            CREATE TABLE place(id INTEGER PRIMARY KEY, name TEXT, kind TEXT, detail TEXT, lat REAL, lon REAL, rank INT, source TEXT);
            CREATE VIRTUAL TABLE place_fts USING fts5(name);
        ''')
    for lib in roots:
        (lib / 'library-data').mkdir(parents=True)
        (lib / 'library-data/catalog.json').write_text('[]\n', encoding='utf-8')
    target = roots[1] / 'derived/geo'
    target.mkdir(parents=True)
    for name in ('map.sqlite', 'places.sqlite'):
        (target / name).write_bytes((geo / name).read_bytes())
    build_water.compact_water(source, target / 'water.sqlite')
    return roots


def tile():
    z = 12
    n = 2 ** z
    return z, int((LON + 180) * n / 360), int((1 - math.asinh(math.tan(math.radians(LAT))) / math.pi) * n / 2)


def check_ipad(root, tool):
    """Use Lastbook's Mac parity tool, which builds the iPad app's own routing code."""
    z, x, y = tile()
    requests = [f'GET /api/map/tile/{z}/{x}/{y}', 'GET /api/places?q=Fixture%20Pond']
    runs = []
    for lib in create_fixture(root):
        lines = subprocess.check_output([tool, lib, ROOT, *requests], text=True, encoding='utf-8').splitlines()
        assert len(lines) == 4 and lines[0].startswith('200 ') and lines[2].startswith('200 '), lines
        data, places = (json.loads(lines[i]) for i in (1, 3))
        assert data['layers']['water'][0][1] == NAME and places[0]['name'] == NAME, lines
        runs.append((data, places))
    assert runs[0] == runs[1], 'The iPad renderer or Find differed between encodings.'
    print('iPad engine: matching tile and named-water Find results')


class WaterGeometry(unittest.TestCase):
    def test_exact_tile_and_named_water_find(self):
        import server

        with tempfile.TemporaryDirectory() as temp:
            runs = []
            for lib, expected in zip(create_fixture(Path(temp)), (codec.LEGACY, codec.COMPACT)):
                geo = lib / 'derived/geo'
                path = geo / 'water.sqlite'
                with closing(sqlite3.connect(path)) as db:
                    self.assertEqual(codec.encoding(db), expected)
                local = threading.local()
                with patch.multiple(server, HERE=lib, MAPDB=geo / 'map.sqlite', PLACEDB=geo / 'places.sqlite',
                                    WATERDB=path, _tls=local):
                    try:
                        payload = server._map_tile.__wrapped__(*tile(), 'fixture')
                        self.assertEqual(json.loads(payload)['layers']['water'][0][1], NAME)
                        places = server.places(NAME)
                        self.assertEqual(places[0]['name'], NAME)
                        self.assertEqual(places[0]['source'], 'water')
                        runs.append((payload, places))
                    finally:
                        if getattr(local, 'water', None):
                            local.water[0].close()
                        if getattr(local, 'map', None):
                            local.map.close()
            self.assertEqual(runs[0], runs[1])

    def test_corrupt_rows_are_skipped_and_legacy_lookup_stays_distinct(self):
        good = build_water.pack([[(LON, LAT), (LON + .001, LAT + .001)]])
        compact = codec.pack(good)
        self.assertEqual(codec.unpack(compact), good)
        bad = (b'\x80', b'\x80\x80\x80\x80\x10', b'\x02\x02', compact + b'\x00')
        for value in bad:
            with self.subTest(value=value), self.assertRaises(ValueError):
                codec.unpack(value)
        self.assertEqual(list(codec.rows_as_legacy([('bad', bad[0]), ('missing', None), ('good', compact)])),
                         [('good', good)])
        with closing(sqlite3.connect(':memory:')) as legacy, closing(sqlite3.connect(':memory:')) as encoded:
            encoded.execute('CREATE TABLE meta(key, value)')
            encoded.execute('INSERT INTO meta VALUES (?, ?)', (codec.KEY, codec.COMPACT))
            self.assertEqual([codec.encoding(db) for db in (legacy, encoded, legacy)],
                             [codec.LEGACY, codec.COMPACT, codec.LEGACY])
            encoded.execute("UPDATE meta SET value='future-unknown'")
            with self.assertRaisesRegex(ValueError, 'Unsupported water geometry'):
                codec.encoding(encoded)


if __name__ == '__main__':
    if len(sys.argv) == 3 and sys.argv[1] == '--apidump':
        with tempfile.TemporaryDirectory() as temp:
            check_ipad(Path(temp), sys.argv[2])
    else:
        unittest.main()
