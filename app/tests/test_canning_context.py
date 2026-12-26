"""Canning: no safety claim without a matching tested recipe, and the food is kept in follow-ups and open pages (#698).

The rule told Chat that fruits and pickles are safe in a water bath as a group, but white-flesh peaches have no tested
procedure and Asian pears need their own acidified recipe. The matcher also took a pear table for Asian pears, a carrot
table for carrots and corn, and a pickled-cucumber table for plain cucumbers; and a follow-up ("What about a water
bath?") or a question asked from an open page skipped the rule and the tables altogether. No library or model is needed.

  python3 -B -m unittest app.tests.test_canning_context
"""
import types, unittest
from unittest import mock

from app.tests.test_canning_tables import GUIDE6, PLAIN, RULE_PAGE, TIMES, assistant, ct, hit

RULE = 'Canning safety rule from'
FRUIT = PLAIN.replace('CARROTS', 'PEARS').replace('Carrots', 'Pears').replace('carrots', 'pears')


class Match(unittest.TestCase):
    def test_unidentified_varieties_mixtures_and_plain_food_do_not_match(self):
        for q, caption, want in (
                ('How do I can Asian pears?', 'Pears', False),
                ('How do I can pears? They are Asian.', 'Pears', False),
                ('How do I can Asian pears?', 'Asian Pears', True),
                ('How do I can pears?', 'Pears', True),
                ('How do I can white-flesh peaches?', 'Peaches', False),
                ('How do I can heirloom tomatoes?', 'Tomatoes', False),
                ('How do I can carrots and corn?', 'Carrots', False),
                ('How do I can carrots and corn?', 'Corn', False),
                ('How do I can carrots with parsnips?', 'Carrots', False),
                ('How do I can carrots?', 'Carrots', True),
                ('How do I can plain cucumbers?', 'Pickled Cucumbers', False),
                ('How do I can cucumbers without vinegar?', 'Pickled Cucumbers', False),
                ('Can I can unpickled cucumbers?', 'Pickled Cucumbers', False),
                ('How do I can cucumbers?', 'Pickled Cucumbers', True),
                ('How do I can pickled beets?', 'Pickled Beets', True),
                ('How long do I process pint jars of pickled beets at 3,000 feet?', 'Pickled Beets', True),
                ('Is it safe to water-bath can 10 pounds of fresh carrots from my garden?', 'Carrots', True)):
            with self.subTest(q=q, caption=caption):
                self.assertEqual(ct.asked(q).matches(caption), want)

    def test_every_table_in_the_library_matches_a_question_that_names_it(self):
        # every caption in the Small pack's Guides 1 and 6, asked for by name
        for c in ('Peaches', 'fruit-based baby foods', 'Dill Pickles', 'Sauerkraut', 'Bread-and-Butter Pickles',
                  'Quick Fresh-Pack Dill Pickles', 'Sweet Gherkin Pickles', '14-Day Sweet Pickles', 'Quick Sweet Pickles',
                  'Pickled Asparagus', 'Pickled Dilled Beans', 'Pickled Three-Bean Salad', 'Pickled Beets', 'Pickled Carrots',
                  'Pickled Cauliflower or Brussels Sprouts', 'Chayote and Jicama Slaw', 'Bread-and-Butter Pickled Jicama',
                  'Marinated Whole Mushrooms', 'Pickled Dilled Okra', 'Pickled Pearl Onions', 'Marinated Peppers',
                  'Pickled Bell Peppers', 'Pickled Hot Peppers', 'Pickled Jalapeño Rings', 'Pickled Yellow Pepper Rings',
                  'Pickled Sweet Green Tomatoes', 'Pickled Mixed Vegetables', 'Pickled Bread-and-Butter Zucchini',
                  'Chayote Pear Relish', 'Piccalilli', 'Pickle Relish', 'Pickled Corn Relish', 'Pickled Green Tomato Relish',
                  'Pickled Pepper-Onion Relish', 'Spicy Jicama Relish', 'Tangy Tomatillo Relish', 'No Sugar Added Pickled Beets',
                  'No Sugar Added Sweet Cucumber Pickle Slices', 'Reduced-Sodium Sliced Dill Pickles',
                  'Reduced-Sodium Sliced Sweet Pickles'):
            with self.subTest(caption=c):
                ask = ct.asked(f'How do I can {c}?')
                self.assertIsNotNone(ask)
                self.assertTrue(ask.matches(c))

    def test_a_food_only_one_table_names_still_has_to_be_all_there(self):
        for q, caption in (('How do I can baby foods?', 'fruit-based baby foods'),
                           ('How do I can piccalilli with extra corn?', 'Piccalilli'),
                           ('How do I can pickled jalapeño peppers?', 'Pickled Jalapeño Rings'),
                           ('How do I can pickled jalapeño rings?', 'Pickled Hot Peppers'),
                           ('Can I water-bath can parsnips?', 'Piccalilli')):
            with self.subTest(q=q):
                self.assertFalse(ct.asked(q).matches(caption))
        self.assertEqual(ct.asked('How do I can pickled jalapeño rings?').label, 'pickled jalapeno')

    def test_a_food_no_list_names_is_still_a_food(self):
        for q, label in (('Can I water-bath can parsnips?', 'parsnips'), ('How do I can pickled radishes?', 'pickled radishes'),
                         ('Canning fiddlehead ferns', 'fiddlehead ferns'), ('How do I can Asian pears?', 'asian pears')):
            with self.subTest(q=q):
                self.assertEqual(ct.asked(q).label, label)
                self.assertFalse(ct.asked(q).matches('Carrots'))
        for q in ('How does altitude change canning times?', 'Do I need a pressure canner?', 'How do I can food safely?',
                  'What is the best way to start canning?', 'Is water-bath canning safe?'):
            with self.subTest(q=q):
                self.assertIsNone(ct.asked(q))


class Context(unittest.TestCase):
    def setUp(self):
        docs = {'guide06': GUIDE6, 'guide01': [RULE_PAGE], 'guide04': [PLAIN], 'fruit': [FRUIT], 'other': ['Oil the hinges yearly.']}
        self.hits, self.searches, self.sent = [hit(15)], [], []
        cat = {'by_id': {d: {'id': d, 'kind': 'pdf', 'pages': len(p), 'title': d} for d, p in docs.items()}}
        lib = types.SimpleNamespace(catalog=lambda: cat, page_texts=lambda r: docs[r['id']],
                                    public=lambda r: hit(None, r['id']) | {'pages': r['pages']})

        def search(q, k=8, *a, **kw):
            self.searches.append(q)
            return ([hit(1, 'guide01')] if q == assistant.LOW_ACID_RULE else self.hits)[:k]

        def model(msgs, *a):
            self.sent.append([dict(m) for m in msgs])
            return 'ok [S1]', {}
        for name, new in (('S', lib), ('hybrid', search), ('_http_round', model), ('encyclopedia_hits', lambda *a, **k: []),
                          ('local_on', lambda: False)):
            p = mock.patch.object(assistant, name, new)
            p.start()
            self.addCleanup(p.stop)

    def ask(self, *qs, about=None):
        msgs = []
        for q in qs:
            msgs += [{'role': 'user', 'content': q}, {'role': 'assistant', 'content': 'an answer'}]
        assistant.chat(msgs[:-1], about, lambda e: None, lambda: False)
        return '\n'.join(m['content'] for m in self.sent[-1][1:] if m['role'] == 'system').replace('\ufffd', ' ')

    # the rule
    def test_no_group_is_called_safe(self):
        for q in ('Can I water-bath can white-flesh peaches?', 'Can I water-bath can Asian pears?', 'Can I water-bath can salsa?',
                  'Can I water-bath can carrots?'):
            with self.subTest(q=q):
                got = self.ask(q)
                self.assertIn(RULE, got)
                self.assertNotIn('is safe for these', got)
                self.assertIn('No tested recipe', got)
                self.assertIn('do not say', got)

    def test_a_matching_table_is_the_tested_recipe(self):
        self.hits = [hit(1, 'fruit')]
        got = self.ask('How do I can pears?')
        self.assertIn('Processing times for Pears', got)
        self.assertNotIn('No tested recipe', got)
        got = self.ask('How do I can Asian pears?')
        self.assertNotIn('Processing times for Pears', got)
        self.assertIn('No tested recipe', got)
        self.assertIn('Pears (fruit, page 1)', got)   # named, so the person can look

    def test_a_pickled_food_with_no_table_is_not_called_safe(self):
        got = self.ask('Can I water-bath can pickled radishes?')
        self.assertNotIn(RULE, got)
        self.assertIn('No tested recipe', got)

    # follow-ups
    def test_a_water_bath_follow_up_keeps_the_food(self):
        for q in ('What about a water bath?', 'Can I just use a boiling-water bath instead?', 'How long do I process them?'):
            with self.subTest(q=q):
                got = self.ask('How do I can plain green beans?', q)
                self.assertIn(RULE, got)
                self.assertIn('No processing-time table for green beans', got)
                self.assertNotRegex(got, TIMES)
                self.assertTrue(any('green beans' in s and q in s for s in self.searches))
        self.assertIn('start the answer with "No"', self.ask('How do I can plain green beans?', 'What about a water bath?'))

    def test_it_is_kept_through_several_follow_ups(self):
        got = self.ask('How do I can plain green beans?', 'How long do I process them?', 'What about a water bath?')
        self.assertIn('No processing-time table for green beans', got)

    def test_a_follow_up_can_change_the_food_or_how_it_is_prepared(self):
        got = self.ask('Can I water-bath can green beans?', 'What about carrots?')
        self.assertIn('No processing-time table for carrots', got)
        self.assertIn('start the answer with "No"', got)
        self.hits = [hit(1, 'fruit')]
        self.assertNotIn('Processing times for Pears', self.ask('How do I can pears?', 'What if they are Asian ones?'))
        self.hits = [hit(15)]
        got = self.ask('How do I can pickled beets?', 'What about a water bath without vinegar?')
        self.assertIn('plain beets', got)
        self.assertNotIn('Processing times for Pickled Beets', got)
        self.assertIn('Processing times for Pickled Beets', self.ask('How do I can pickled beets?', 'What about a water bath?'))

    def test_a_new_subject_drops_it(self):
        for q in ('How do I store dried beans long term?', 'How long can chicken stay in the fridge?', 'How do I purify water?',
                  'How do I bake a cheesecake in a water bath?', 'Is it safe to run a generator in the garage?'):
            with self.subTest(q=q):
                got = self.ask('How do I can plain green beans?', q)
                self.assertNotIn(RULE, got)
                self.assertNotIn('processing-time table', got.lower())
                self.assertIn(q, self.searches)

    # an open page
    def test_an_open_canning_page_gets_the_rule_and_only_its_foods_times(self):
        got = self.ask('Can I water-bath can carrots?', about='doc:guide06:16')
        self.assertIn(RULE, got)
        self.assertIn(RULE_PAGE, got)
        self.assertIn('No processing-time table for carrots', got)
        self.assertNotRegex(got, r'\b15 min|\b30 min')
        got = self.ask('How do I can carrots?', about='doc:guide04:1')
        self.assertIn('Processing times for Carrots, dial-gauge pressure canner', got)

    def test_an_open_recipe_gets_its_table_from_the_next_page(self):
        for q in ('How do I can pickled beets?', 'How long do I process the beets?'):
            with self.subTest(q=q):
                got = self.ask(q, about='doc:guide06:15')
                self.assertIn('0–1,000 ft: 30 min', got)
                self.assertNotRegex(got, r'\b15 min')
                self.assertNotIn(RULE, got)

    def test_an_open_canning_page_and_no_food_named(self):
        got = self.ask('Can I use a water bath for this?', about='doc:guide04:1')
        self.assertIn(RULE, got)

    def test_a_follow_up_on_an_open_page_keeps_the_food(self):
        got = self.ask('How do I can plain green beans?', 'What about a water bath?', about='doc:guide06:14')
        self.assertIn(RULE, got)
        self.assertIn('No processing-time table for green beans', got)
        self.assertNotRegex(got, TIMES)

    def test_other_questions_on_an_open_page_are_as_before(self):
        body = assistant.page_body(GUIDE6[15], 4000).replace('\ufffd', ' ')
        for q in ('Summarize this page.', 'Who wrote this?'):
            with self.subTest(q=q):
                got = self.ask(q, about='doc:guide06:16')
                self.assertIn(body, got)
                self.assertNotIn(RULE, got)
        self.assertEqual(self.searches, [])
        self.assertNotIn(RULE, self.ask('How long does it take?', about='doc:other:1'))


if __name__ == '__main__':
    unittest.main()
