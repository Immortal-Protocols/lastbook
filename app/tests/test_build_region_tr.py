"""Türkiye map builder checks that need no download: python3 -B -m unittest app.tests.test_build_region_tr."""
import ast
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from engine.setup import install
from tools import build_map, build_region_es, build_region_tr


def state_codes():
    """US state codes from engine/address_search.py, read, not imported:
    importing it loads engine.paths, which changes what test_what_ships sees."""
    tree = ast.parse((build_region_tr.ROOT / 'engine' / 'address_search.py').read_text(encoding='utf-8'))
    for node in tree.body:
        if isinstance(node, ast.Assign) and getattr(node.targets[0], 'id', None) == 'STATE_CODES':
            return node.value.func.value.value.split()
    raise AssertionError('STATE_CODES not found')


class BuildControl:
    def check(self):
        pass


class TurkeyMap(unittest.TestCase):
    def test_id_is_the_country_list_entry_and_never_a_state(self):
        countries = json.loads((build_region_tr.ROOT / 'packaging' / 'europe-countries.json')
                               .read_text(encoding='utf-8'))['countries']
        self.assertEqual(countries[build_region_tr.CODE]['iso'], 'TR')
        self.assertEqual(countries[build_region_tr.CODE]['extract'], build_region_tr.EXTRACT.rsplit('/', 1)[-1])
        self.assertIn('CA', state_codes())
        self.assertNotIn(build_region_tr.CODE.upper(), state_codes())

    def test_box_holds_the_extreme_points_with_the_margin(self):
        west, south, east, north = build_region_tr.country_box()
        # Gökçeada (west), the Iranian border near Aralık (east), Hatay's Yayladağı (south), İnceburun at Sinop (north).
        for lon, lat in ((25.67, 40.15), (44.82, 39.65), (36.16, 35.81), (34.94, 42.10)):
            self.assertTrue(west + 0.15 <= lon <= east - 0.15 and south + 0.15 <= lat <= north - 0.15, (lon, lat))
        box = json.loads((build_region_tr.ROOT / 'packaging' / 'europe-countries.json')
                         .read_text(encoding='utf-8'))['countries']['eu-tr']['box']
        self.assertAlmostEqual(west, box[0] - 0.15, delta=0.01)
        self.assertAlmostEqual(north, box[3] + 0.15, delta=0.01)

    def test_url_is_the_dated_snapshot(self):
        self.assertEqual(build_region_tr.source_url(),
                         'https://download.geofabrik.de/europe/turkey/turkey-261101-free.gpkg.zip')

    def test_packed_set_installs_and_finds_places_by_their_turkish_names(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data = root / 'data'
            geo = data / build_region_tr.GEO
            geo.mkdir(parents=True)
            with closing(sqlite3.connect(geo / 'national.sqlite')) as db, db:
                db.executescript(build_map.MAP_SCHEMA)
                for fid, (name, lon, lat) in enumerate((('Kadıköy', 29.03, 40.99), ('Şanlıurfa', 38.79, 37.16)), 1):
                    db.execute('INSERT INTO feat VALUES (?, ?, ?, ?, ?, ?)',
                               (fid, 'place', 'town', name, 9, build_map.pack([[lon, lat]])))
                    db.execute('INSERT INTO feat_idx VALUES (?, ?, ?, ?, ?, ?, ?)', (fid, lon, lon, lat, lat, 9, 30))
                db.execute("INSERT INTO poi VALUES (1, 'pharmacy', 'Merkez Eczanesi', 32.85, 39.92)")
                build_region_es.build_places(db, geo / 'places.sqlite', build_region_tr.TITLE)
            build_region_tr.index_dotless_i(geo / 'places.sqlite')
            build_region_es.finish_databases(geo, {'credit': build_region_tr.CREDIT}, 2)

            info = build_region_tr.map_set(data, build_region_tr.country_box())
            self.assertEqual(info['name'], 'eu-tr')
            entry = build_region_tr.pack(data, root / 'Lastbook-Map-eu-tr.zip')
            self.assertEqual(entry['id'], 'eu-tr')
            self.assertFalse((root / 'Lastbook-Map-eu-tr.zip.partial').exists())

            lib = install.unpack(root / 'Lastbook-Map-eu-tr.zip', root / 'unpacked', entry['installed_bytes'],
                                 BuildControl(), lambda *_: None, allowed=install.map_member)
            self.assertEqual(install.map_name(lib), 'eu-tr')
            install.check_map(lib)
            with closing(sqlite3.connect(lib / build_region_tr.GEO / 'places.sqlite')) as db:
                query = ('SELECT p.name, p.kind FROM place_fts JOIN place p ON p.id=place_fts.rowid '
                         'WHERE place_fts MATCH ? ORDER BY p.name')
                self.assertEqual(db.execute(query, ('Kadıköy',)).fetchall(), [('Kadıköy', 'town')])
                self.assertEqual(db.execute(query, ('Şanlıurfa',)).fetchall(), [('Şanlıurfa', 'town')])
                # The dotless ı typed as i, as on a keyboard without Turkish letters; the name stays as written.
                self.assertEqual(db.execute(query, ('Sanliurfa',)).fetchall(), [('Şanlıurfa', 'town')])
                self.assertEqual(db.execute(query, ('"kadiko"*',)).fetchall(), [('Kadıköy', 'town')])
                self.assertEqual(db.execute(query, ('Eczanesi',)).fetchall(), [('Merkez Eczanesi', 'pharmacy')])


if __name__ == '__main__':
    unittest.main()
