#!/usr/bin/env python3
"""Offline Stuttgart builder regressions: python3 -B -m unittest app.tests.test_build_region_de_stg."""
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

import tools.build_region_de_stg as builder
from engine.address_search import find_addresses
from engine.address_search import normalize_de as engine_normalize_de
from tools.build_region_de_stg import NORM, REGION, house_numbers, map_poi, normalize_de

ROOT = Path(__file__).resolve().parents[2]
FIXTURE = json.loads((ROOT / 'app' / 'tests' / 'fixtures' / 'de_stg_queries.json').read_text(encoding='utf-8'))


def detail_of(row):
    place = f"{row['city']}-{row['district']}" if row['district'] else row['city']
    return ' '.join(part for part in (row['zip'], place) if part)


class SchemeTests(unittest.TestCase):
    def test_fixture_and_builder_name_the_same_scheme(self):
        """The index records meta norm = de-1; a runtime reads that key to choose the rule, so both must agree."""
        self.assertEqual((FIXTURE['norm'], FIXTURE['region']), (NORM, REGION))
        self.assertEqual(FIXTURE['index_filename'], f'{REGION}.sqlite')
        self.assertEqual(FIXTURE['index_contract']['meta']['norm'], NORM)

    def test_spellings_people_type_meet_in_one_key(self):
        """ß, ss, ü, ue, upper case and 'Str.' are typed interchangeably; each must fold to the key the index stores."""
        for example in FIXTURE['normalization_examples']:
            with self.subTest(text=example['input']):
                self.assertEqual(normalize_de(example['input']), example['expected'])
        self.assertEqual(normalize_de('Königstraße'), 'koenigstr')        # the compound folds its -strasse to -str
        self.assertEqual(normalize_de('Müllerstraße'), 'muellerstr')      # a decomposed ü, as macOS can give it

    def test_builder_and_engine_fold_the_same_way(self):
        """tools/build_region_de_stg.py keeps its own copy of normalize_de so the data half needs nothing from
        engine/; the copies must stay equal, or stored keys would not meet folded queries."""
        texts = [example['input'] for example in FIXTURE['normalization_examples']]
        texts += [row['street'] for row in FIXTURE['address_rows']]
        texts += ['Straße des 17. Juni', 'MÜLLERSTRASSE', 'Karl-Marx-Str.', 'Äußere Straße 5']
        for text in texts:
            with self.subTest(text=text):
                self.assertEqual(normalize_de(text), engine_normalize_de(text))


class HouseNumberTests(unittest.TestCase):
    def test_house_numbers_are_stored_one_way(self):
        """'12a' and '12 A' must meet one stored form, or an exact search would miss the house."""
        self.assertEqual(house_numbers('27a'), (['27A'], 0))
        self.assertEqual(house_numbers('27 A'), (['27A'], 0))
        self.assertEqual(house_numbers(' 5 '), (['5'], 0))

    def test_ranges_lists_and_the_house_behind_the_house(self):
        """A range is one building at its first number; '51/1' is a different house and must never become 51."""
        self.assertEqual(house_numbers('2-4'), (['2'], 0))
        self.assertEqual(house_numbers('5–7'), (['5'], 0))                # an en dash, as typed in editors
        self.assertEqual(house_numbers('2;4'), (['2', '4'], 0))
        self.assertEqual(house_numbers('51/1'), ([], 1))
        self.assertEqual(house_numbers('51/1;52'), (['52'], 1))           # the valid list entry survives


class FixtureContractTests(unittest.TestCase):
    """Each expected answer must follow from the fixture rows by the rule the fixture states, so a runtime that fails
    one of them has a real gap, not an impossible expectation."""

    rows = {row['id']: row for row in FIXTURE['address_rows']}

    @staticmethod
    def place_matches(prefix, row):
        places = (normalize_de(row['city']), normalize_de(row['district']),
                  normalize_de(f"{row['city']} {row['district']}"))
        return any(place.startswith(prefix) for place in places)

    def answer(self, case):
        lookup, wanted = case['lookup'], case.get('filter', {})
        return [key for key, row in self.rows.items()
                if row['norm'] == lookup['norm'] and row['num'] == lookup['num']
                and row['zip'] == wanted.get('zip', row['zip'])
                and (not wanted.get('place_prefix') or self.place_matches(wanted['place_prefix'], row))]

    def test_rows_follow_the_index_contract(self):
        for row in self.rows.values():
            with self.subTest(row=row['id']):
                self.assertEqual(row['norm'], normalize_de(row['street']))
                self.assertEqual((row['state'], row['city']), (REGION, 'Stuttgart'))
                self.assertRegex(row['num'], r'^[1-9][0-9]*[A-Z]?$')       # the form house_numbers() stores
                self.assertRegex(row['zip'], r'^([0-9]{5})?$')             # a mapped postcode, or none mapped

    def test_lookups_name_the_query_in_the_index_spelling(self):
        """A query's street folds to its lookup key, so the expectation is reachable through normalize_de."""
        for case in FIXTURE['address_queries']:
            with self.subTest(query=case['query']):
                self.assertIn(case['lookup']['norm'], normalize_de(case['query']))

    def test_expected_houses_follow_from_the_rows(self):
        for case in FIXTURE['address_queries'] + FIXTURE['no_house_queries']:
            with self.subTest(query=case['query']):
                self.assertEqual(self.answer(case), case['expected_fixture_ids'])
                for key in case['expected_fixture_ids']:
                    row = self.rows[key]
                    if 'expected_name' in case:
                        self.assertEqual(case['expected_name'], f"{row['street']} {row['num']}")
                    if 'expected_detail' in case:
                        self.assertEqual(case['expected_detail'], detail_of(row))


class RuntimeIntegrationTests(unittest.TestCase):
    """The fixture rows in a real (synthetic) DE-STG.sqlite, searched by the de-1 runtime merged in #79.

    This is the compatibility claim of the data half: an index this builder writes is answered by the
    engine that is already on main, with no runtime change."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        geo = Path(cls.tmp.name) / 'geo'
        (geo / 'addresses').mkdir(parents=True)
        db = sqlite3.connect(geo / 'addresses' / f'{REGION}.sqlite')
        try:
            db.executescript(
                'CREATE TABLE addr(num TEXT, street TEXT, norm TEXT, city TEXT, state TEXT, zip TEXT,'
                ' lat REAL, lon REAL, district TEXT);'
                'CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT);')
            db.executemany('INSERT INTO addr VALUES (?,?,?,?,?,?,?,?,?)', [
                (row['num'], row['street'], normalize_de(row['street']), row['city'], row['state'],
                 row['zip'], row['lat'], row['lon'], row['district']) for row in FIXTURE['address_rows']])
            db.executemany('INSERT INTO meta VALUES (?,?)', [
                ('region', REGION), ('norm', NORM), ('count', str(len(FIXTURE['address_rows']))),
                ('source', FIXTURE['index_contract']['meta']['source'])])
            db.commit()
        finally:
            db.close()
        cls.geo = geo

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_each_address_query_finds_its_house(self):
        rows = {row['id']: row for row in FIXTURE['address_rows']}
        for case in FIXTURE['address_queries']:
            with self.subTest(query=case['query']):
                wanted = [rows[key] for key in case['expected_fixture_ids']]
                found = find_addresses(case['query'], self.geo)
                self.assertEqual(sorted(hit['name'] for hit in found),
                                 sorted(f"{row['street']} {row['num']}" for row in wanted))
                self.assertEqual(sorted(hit['detail'] for hit in found),
                                 sorted(detail_of(row) for row in wanted))
                self.assertTrue(all(hit['source'] == FIXTURE['index_contract']['meta']['source'] for hit in found))

    def test_no_house_and_place_queries_find_no_address(self):
        for case in FIXTURE['no_house_queries'] + FIXTURE['place_queries']:
            with self.subTest(query=case['query']):
                self.assertEqual(find_addresses(case['query'], self.geo), [])


class HelpPointClassTests(unittest.TestCase):
    def test_every_emitted_class_but_three_is_one_the_app_can_show(self):
        """A poi class with no server.HELP entry never reaches a help layer. Stuttgart's data carries three such
        classes (assembly points and two water points OpenStreetMap tags its own way): named ones stay in the
        place finder, and the rows wait for a runtime layer in #31. A fourth unknown class must be deliberate."""
        import server
        emitted = {map_poi({'amenity': value}) for value in builder.POI_AMENITY}
        emitted |= {map_poi({'amenity': alias}) for alias in builder.POI_AMENITY_ALIAS}
        emitted |= {map_poi({'shop': value}) for value in builder.POI_SHOP}
        emitted |= {map_poi({'tourism': 'camp_site'}), map_poi({'natural': 'spring'}),
                    map_poi({'emergency': 'assembly_point'})}
        emitted |= {map_poi({'man_made': value}) for value in builder.POI_MAN_MADE}
        emitted.discard(None)
        self.assertEqual(emitted - set(server.HELP), {'assembly_point', 'water_point', 'water_tank'})

    def test_unkept_tags_place_no_help_point(self):
        self.assertIsNone(map_poi({'amenity': 'cafe'}))
        self.assertIsNone(map_poi({'shop': 'bakery'}))
        self.assertIsNone(map_poi({}))


if __name__ == '__main__':
    unittest.main()
