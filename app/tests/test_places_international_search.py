"""Offline map place search, with and without the optional regional character index."""
from contextlib import closing
from pathlib import Path
import runpy
import sqlite3
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import server


# Exercise the real tag and SQLite code without the optional PBF reader.
with patch.dict(sys.modules, osmium=SimpleNamespace(SimpleHandler=object)):
    builder = runpy.run_path(str(Path(__file__).resolve().parents[2] / 'tools' / 'build_places_region.py'))


class Places(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.root = Path(tmp.name)
        cls.legacy = cls.root / 'places.sqlite'
        cls.indexed = cls.root / 'regional.sqlite'
        rows = [
            ('Springfield', 'town', 'Illinois', 39.8, -89.6, 3, 'USGS GNIS'),
            ('Springfield', 'town', 'Oregon', 44.05, -123.02, 3, 'USGS GNIS'),
            ('Springfield', 'town', 'Oregon', 44.051, -123.02, 3, 'duplicate'),
            ('Springfield Heights', 'city', 'Oregon', 44.06, -123, 1, 'test'),
            ('90210', 'ZIP code area', 'California', 34.1, -118.4, 2, 'US Census Bureau'),
            ('München', 'city', 'Bayern', 48, 11, 1, 'test'),
            ('Orléans', 'city', 'France', 47, 1, 1, 'test'),
            ('København', 'city', 'Denmark', 55, 12, 1, 'test'),
            ('渋谷町', 'town', 'Other', 36, 140, 2, 'test'),
            ('臺北市信義區', 'suburb', 'Taiwan', 25, 121, 5, 'test'),
            ('서울특별시강남구', 'suburb', 'Gangnam', 37, 127, 5, 'test'),
            ('서울 도심', 'quarter', 'Seoul Downtown', 37.5, 127, 5, 'test'),
            ('Boundary', 'town', '東 · 京', 35, 139, 2, 'test'),
            ('Αθηναϊκό', 'village', 'Greece', 38, 23, 3, 'test'),
            ('Αγιος Παύλος', 'village', 'Greece', 36, 24, 3, 'test'),
        ]
        rows.extend((f'山田{i}', 'town', 'Japan', 35, 139, 2, 'test') for i in range(210))
        rows.append(('山', 'village', 'Japan', 35, 139, 3, 'test'))
        for region, name, tags in [
            ('Japan', '東京都渋谷区', {'name:ja': '東京都渋谷区', 'name:ja-Hira': 'とうきょうとしぶやく',
                                'name:ja_rm': 'Tōkyō', 'name:en': 'Shibuya', 'name:zh': '澀谷區'}),
            ('Taiwan', '臺北市', {'name:zh': '臺北市', 'name:en': 'Taipei'}),
            ('Taiwan', '高雄市', {'name:zh-Hant': '高雄市', 'int_name': 'Kaohsiung'}),
            ('South Korea', '서울특별시', {'name:ko': '서울', 'name:zh': '首爾', 'name:en': 'Seoul',
                                    'int_name': 'Seoul', 'alt_name': '서울시; Seoul'}),
            ('South Korea', '부산광역시', {'name:ko-Latn': 'Busan', 'alt_name': 'Pusan'}),
            ('Greece', 'Αθήνα', {'name:el': 'Αθήνα', 'int_name': 'Athina', 'name:en': 'Athens', 'name:zh': '雅典'}),
        ]:
            osm = builder['Extract'](region, None)
            osm.add_place(dict(tags, name=name, place='city'), 35, 20)
            rows.extend(osm.places)
        with closing(sqlite3.connect(cls.legacy)) as db:
            db.executescript("""
                CREATE TABLE place(id INTEGER PRIMARY KEY,name TEXT,kind TEXT,detail TEXT,lat REAL,lon REAL,
                                   rank INTEGER,source TEXT);
                CREATE VIRTUAL TABLE place_fts USING fts5(name,detail,content='place',content_rowid='id',
                                                         tokenize='unicode61');
            """)
            db.executemany('INSERT INTO place(name,kind,detail,lat,lon,rank,source) VALUES(?,?,?,?,?,?,?)', rows)
            db.execute("INSERT INTO place_fts(place_fts) VALUES('rebuild')")
            db.commit()
            with closing(sqlite3.connect(cls.indexed)) as new:
                db.backup(new)
                builder['index_place_chars'](new)
                builder['index_place_chars'](new)  # a second build must still find the same rows
                new.commit()

    def setUp(self):
        patches = patch.multiple(server, HERE=self.root, PLACEDB=self.legacy, WATERDB=self.root / 'absent',
                                 national_mapdb=lambda: None, home_area=lambda: None, pack_info=lambda: None)
        patches.start()
        self.addCleanup(patches.stop)

    def test_legacy_finder(self):
        before = self.legacy.read_bytes()
        for query, name in [('90210', '90210'), ('Munch', 'München'), ('Orleans', 'Orléans'),
                            ('Køben', 'København'), ('Bayern', 'München'), ('Orléans extra', 'Orléans')]:
            self.assertEqual([r['name'] for r in server.places(query)], [name])
        hits = server.places('Springfield', near=(44, -123))
        self.assertEqual([h['detail'] for h in hits], ['Oregon', 'Illinois', 'Oregon'])
        self.assertEqual(hits[0], dict(name='Springfield', kind='town', detail='Oregon', lat=44.05,
                                       lon=-123.02, source='USGS GNIS', onMap=False))
        self.assertEqual(self.legacy.read_bytes(), before)

    def test_local_and_english_aliases_survive(self):
        seoul, quarter = server.places('Seoul')
        self.assertEqual((seoul['name'], quarter['name']), ('서울특별시', '서울 도심'))
        aliases = seoul['detail'].split(' · ')
        self.assertEqual(aliases.count('Seoul'), 1)
        self.assertTrue({'서울', '서울시', '首爾'} <= set(aliases))
        self.assertLess(aliases.index('Seoul'), aliases.index('首爾'))
        self.assertEqual(builder['place_names']({'name:ko': '서울', 'name:zh': '首爾', 'name:en': 'Seoul'})[0], '서울')

    def test_alternate_spellings_keep_distinct_search_terms(self):
        names = builder['place_names']({'name': 'Hauptstraße', 'alt_name': 'Hauptstrasse; Hauptstraße',
                                        'name:zh': '大街;主街', 'name:zh-Hant': '大街'})
        self.assertEqual(names, ['Hauptstraße', 'Hauptstrasse', '大街', '主街'])

    def test_greek_prefix_and_tonos(self):
        for q in ['Αθήνα', 'Αθηνα', 'ΑΘΗΝΑ', 'Αθη\u0301να', 'Αθην', 'Athens', 'Athina']:
            self.assertEqual(server.places(q)[0]['name'], 'Αθήνα', q)
        self.assertEqual(server.places('Αθηναικο'), [])  # keep diaeresis
        self.assertEqual(server.places('Άγιος Παυλος')[0]['name'], 'Αγιος Παύλος')

    def test_exact_name_survives_candidate_limit(self):
        for path in (self.legacy, self.indexed):
            with patch.object(server, 'PLACEDB', path):
                hits = server.places('山', limit=3)
                self.assertEqual(len(hits), 3)
                self.assertEqual(hits[0]['name'], '山')

    def test_international_on_both_schemas(self):
        for path in (self.legacy, self.indexed):
            with patch.object(server, 'PLACEDB', path):
                for name, queries in [
                    ('東京都渋谷区', ['東京', '谷', '東京都渋谷区', '京都渋谷', 'とうきょう', 'トウキョウ', 'しぶや', 'Tokyo',
                                'Shibuya', '渋谷 Tokyo', 'tok渋谷', '東京 渋谷', '澀谷']),
                    ('臺北市', ['台北', '臺北市', 'Taipei']),
                    ('臺北市信義區', ['信義', '台北市信義', '北市信']),
                    ('高雄市', ['高雄', 'Kaohsiung']),
                    ('서울특별시', ['서울', '서울특별시', '首爾']),
                    ('서울특별시강남구', ['강남', '강남 Gangnam']),
                    ('부산광역시', ['부산', 'Busan', 'Pusan']),
                ]:
                    for q in queries:
                        with self.subTest(path=path.name, q=q):
                            self.assertEqual(server.places(q)[0]['name'], name)
                self.assertEqual([r['name'] for r in server.places('渋谷')], ['渋谷町', '東京都渋谷区'])
                self.assertEqual(len(server.places('東京')), 1)  # never join separate aliases
                self.assertEqual(server.places('Busan 渋谷'), [])
                self.assertEqual(server.places('渋谷 강남'), [])

    def test_search_text_is_literal_and_bounded(self):
        for path in (self.legacy, self.indexed):
            with patch.object(server, 'PLACEDB', path):
                for q in ['', ' \t ', '"()*%!?', '_', '漢' * 10000, 'a' * 10000,
                          '渋谷" OR "강남', "不存在'; DROP TABLE place; --"]:
                    self.assertEqual(server.places(q), [], q)
                self.assertEqual(server.places('"" OR *'), server.places('Or'))  # a literal prefix of Orléans
                self.assertEqual(server.places('"%信義*"'), server.places('信義'))
                self.assertEqual(server.places('Tokyo')[0]['name'], '東京都渋谷区')


if __name__ == '__main__':
    unittest.main()
