#!/usr/bin/env python3
"""Tests for tools/osm_help_points.py against the shared tag cases in
app/tests/fixtures/osm_help_points.json.

  python3 -B -m unittest app.tests.test_osm_help_points

Needs nothing but Python: the classifier reads a plain mapping of tags.
"""
import json
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / 'tools'))

import osm_help_points as ohp  # noqa: E402

FIXTURE = json.loads((HERE / 'fixtures' / 'osm_help_points.json').read_text(encoding='utf-8'))
CASES = FIXTURE['cases']
WIKI = FIXTURE['wiki_values']['values']
DETAILS = FIXTURE['details']['cases']


class OnlyGet:
    """Tags offering only .get, the one method a rule may rely on (pyosmium's TagList is not a dict)."""

    def __init__(self, tags):
        self._tags = tags

    def get(self, key, default=None):
        return self._tags.get(key, default)


def case(case_id):
    return next(c for c in CASES if c['id'] == case_id)


class HelpPointRulesTest(unittest.TestCase):
    def test_cases_are_well_formed(self):
        ids = [c['id'] for c in CASES]
        self.assertEqual(len(ids), len(set(ids)), 'duplicate case ids')
        for c in CASES:
            with self.subTest(case=c['id']):
                self.assertIn(c.get('status', 'current'), ('current', 'wanted'))
                if c.get('status') == 'wanted':
                    self.assertIn('now', c)
                else:
                    # every current case names the rule that decided it, so a skip is never silent
                    self.assertTrue(c.get('rule'))

    def test_current_cases(self):
        for c in CASES:
            if c.get('status', 'current') != 'current':
                continue
            with self.subTest(case=c['id']):
                verdict = ohp.classify(c['tags'])
                self.assertEqual(verdict.cls, c['expect'])
                self.assertEqual(verdict.rule, c['rule'])
                self.assertEqual(ohp.poi_class(c['tags']), c['expect'])

    def test_wanted_cases_still_get_what_they_get_today(self):
        # When one of these changes, the gap is closed: mark the case current and drop its expectedFailure.
        for c in CASES:
            if c.get('status') != 'wanted':
                continue
            with self.subTest(case=c['id']):
                self.assertEqual(ohp.poi_class(c['tags']), c['now'])

    def test_a_feature_is_kept_or_its_rule_says_why_not(self):
        for c in CASES:
            with self.subTest(case=c['id']):
                verdict = ohp.classify(c['tags'])
                if verdict.cls is None:
                    self.assertTrue(verdict.rule == ohp.NO_RULE or verdict.rule.startswith('skip: '), verdict)
                else:
                    self.assertFalse(verdict.rule.startswith('skip: '), verdict)

    def test_wiki_values(self):
        # every value on the wiki's emergency pages, pinned to what it gets today: a new keep or skip shows here
        for v in WIKI:
            with self.subTest(tags=v['tags']):
                verdict = ohp.classify(v['tags'])
                self.assertEqual(verdict.cls, v['expect'])
                self.assertEqual(verdict.rule, v['rule'])

    def test_rules_need_only_get(self):
        for c in CASES + WIKI:
            with self.subTest(tags=c['tags']):
                self.assertEqual(ohp.classify(OnlyGet(c['tags'])), ohp.classify(c['tags']))

    def test_wiki_values_are_listed_once(self):
        seen = [json.dumps(v['tags'], sort_keys=True) for v in WIKI]
        self.assertEqual(len(seen), len(set(seen)))

    def test_details(self):
        ids = [c['id'] for c in DETAILS]
        self.assertEqual(len(ids), len(set(ids)), 'duplicate detail case ids')
        for c in DETAILS:
            with self.subTest(case=c['id']):
                self.assertEqual(ohp.details(c['tags']), c['expect'])
                self.assertEqual(ohp.details(OnlyGet(c['tags'])), c['expect'])

    def test_er_is_yes_no_or_absent(self):
        # unknown is never written as a value of its own, and emergency=no never reads as an emergency department
        for c in CASES + WIKI + DETAILS:
            with self.subTest(tags=c['tags']):
                er = ohp.details(c['tags']).get('er')
                self.assertIn(er, ohp.ER + (None,))
                if c['tags'].get('emergency') == 'no':
                    self.assertNotEqual(er, 'yes')

    def test_details_only_on_hospitals(self):
        for c in CASES + WIKI + DETAILS:
            with self.subTest(tags=c['tags']):
                if ohp.details(c['tags']):
                    self.assertEqual(ohp.poi_class(c['tags']), 'hospital')

    @unittest.expectedFailure
    def test_wanted_healthcare_clinic_only(self):
        c = case('healthcare_clinic_only')
        self.assertEqual(ohp.poi_class(c['tags']), c['expect'])

    @unittest.expectedFailure
    def test_wanted_assembly_point_only(self):
        c = case('assembly_point_only')
        self.assertEqual(ohp.poi_class(c['tags']), c['expect'])


if __name__ == '__main__':
    unittest.main(verbosity=2)
