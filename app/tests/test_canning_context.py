"""Canning: no safety claim without a matching tested recipe, and the food is kept in follow-ups and open pages (#698).

The rule told Chat that fruits and pickles are safe in a water bath as a group, but white-flesh peaches have no tested
procedure and Asian pears need their own acidified recipe. The matcher also took a pear table for Asian pears, a carrot
table for carrots and corn, and a pickled-cucumber table for plain cucumbers; and a follow-up ("What about a water
bath?") or a question asked from an open page skipped the rule and the tables altogether. A change to the recipe said
another way ("low-vinegar", "two-quart jars", "Can I use an Instant Pot?") still got the tested recipe's table, and was
forgotten when the food was asked about again; a search excerpt or article could still give a processing time. Then a
question on another subject that named a method or an amount ("reheat soup in the microwave", "more water in my
radiator") stayed a canning question; a video's time a sentence after the jars, or abbreviated, still got through; and a
listed jar or the canner's size was called a change; and a cooking word in the same span kept a labelled processing time
or pressure, in any kind of outside text. No library or model is needed.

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

    def test_a_changed_recipe_does_not_match_the_tested_one(self):
        for q in ('How do I can pickled beets with water instead of vinegar?', 'Can I use half the vinegar in pickled beets?',
                  'How do I can pickled beets without vinegar?', 'Can I make pickled beets with less sugar?',
                  'Can I substitute apple cider vinegar in pickled beets?', 'Can I can pickled beets in half-gallon jars?',
                  'Can I can pickled beets in bigger jars?', 'Can I process pickled beets in the oven?',
                  'Can I add onions to pickled beets?',
                  'Can I double the spices in pickled beets?', 'Can I skip the salt in pickled beets?',
                  # an amount, an addition or a jar size said another way (#698, third review)
                  'Can I make low-vinegar pickled beets?', 'Can I use 1/2 the vinegar in pickled beets?',
                  'Can I add more water to pickled beets?', 'Can I can pickled beets in two-quart jars?',
                  'Can I make pickled beets with a lower amount of vinegar?', 'Can I add parsnips to pickled beets?'):
            with self.subTest(q=q):
                self.assertFalse(ct.asked(q).matches('Pickled Beets'))
        for q in ('How do I can pickled beets?', 'How do I can pickled beets in quarts?',
                  'How long do I process pint jars of pickled beets at 3,000 feet?', 'How much vinegar goes in pickled beets?',
                  'Do I add vinegar to pickled beets?', 'I have two quart jars of pickled beets. How long do I process them?',
                  'How do I can pickled beets exactly as written?'):
            with self.subTest(q=q):
                self.assertTrue(ct.asked(q).matches('Pickled Beets'))

    def test_a_jar_size_the_table_does_not_list_gets_no_table(self):
        for q, n in (('Can I can pickled beets in half-pint jars?', 0), ('How do I can pickled beets in quarts?', 1),
                     ('Can I can pickled beets in two-quart jars?', 0), ('Can I can pickled beets in 2-quart jars?', 0),
                     ('How do I can pickled beets in pints or quarts?', 1)):
            with self.subTest(q=q):
                self.assertEqual(len(ct.matching(ct.asked(q), GUIDE6[15])), n)

    def test_a_listed_jar_or_the_canners_size_is_not_a_change(self):
        for q, n, described in (
                ('How do I can pickled beets in quart jars?', 1, 'pickled beets in quart jars'),
                ('How do I can pickled beets?', 1, 'pickled beets'),
                ('I have a 16-quart canner. How do I can pickled beets?', 1, 'pickled beets'),
                ('I have a 23 quart pressure canner. How do I can pickled beets in quart jars?', 1, 'pickled beets in quart jars'),
                ('Can I can pickled beets in half-pint jars?', 0, 'pickled beets in half-pint jars'),
                ('Can I can pickled beets in 2-quart jars?', 0, 'pickled beets as changed in the question')):
            with self.subTest(q=q):
                ask = ct.asked(q)
                self.assertEqual(len(ct.matching(ask, GUIDE6[15])), n)
                self.assertEqual(ask.described, described)
        self.assertEqual(ct.asked('I have a 16-quart canner. How do I can pickled beets?').changes, [])

    def test_the_canners_size_does_not_hide_a_change_next_to_it(self):
        # a sized appliance is still a change of method, and a jar named just before the canner is still a jar (#698)
        for q in ('Can I can pickled beets in my 6-quart Instant Pot?', 'Can I can pickled beets in an 8 quart slow cooker?',
                  'Can I can pickled beets in 2-quart jars in my canner?', 'Can I put pickled beets in 2-quart jars canner style?',
                  'Can I can pickled beets in half-gallon jars in a 21-quart canner?',
                  'Can I can pickled beets in 2-quart jars in my 23-quart pressure canner?'):
            with self.subTest(q=q):
                ask = ct.asked(q)
                self.assertTrue(ask.changes)
                self.assertEqual(ct.matching(ask, GUIDE6[15]), [])
                if 'gallon' not in q:   # a half-gallon is a change (above), not a size changes_recipe() reads
                    self.assertTrue(ct.changes_recipe(q))

    def test_leaving_an_ingredient_out_is_a_change_unless_it_makes_the_food_plain(self):
        for q, caption, want in (('How do I can salsa without vinegar?', 'Salsa', False),
                                 ('How do I can tomatoes without lemon juice?', 'Tomatoes', False),
                                 ('How do I can tomatoes with no citric acid?', 'Tomatoes', False),
                                 ('How do I can salsa?', 'Salsa', True),
                                 ('How do I can green beans without vinegar?', 'Snap and Italian Beans', True),
                                 ('How do I can green beans without salt?', 'Snap and Italian Beans', True)):
            with self.subTest(q=q):
                self.assertEqual(ct.asked(q).matches(caption), want)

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

    def test_a_short_follow_up_keeps_the_safeguards(self):
        for q in ('Is that safe?', 'Is 10 minutes enough?', 'Are you sure?', 'Really?', 'Why not?'):
            with self.subTest(q=q):
                got = self.ask('Can I water-bath can white-flesh peaches?', q)
                self.assertIn(RULE, got)
                self.assertIn('No tested recipe for white flesh peaches', got)

    def test_an_added_ingredient_keeps_the_first_food(self):
        self.hits = [hit(1, 'guide04')]
        got = self.ask('How do I can carrots?', 'What if I add corn to them?')
        self.assertNotIn('Processing times for Carrots', got)
        self.assertIn('No processing-time table for carrots and corn', got)
        self.assertIn('No processing-time table for carrots and corn', self.ask('How do I can carrots?', 'Can I add corn?'))
        self.assertIn('Processing times for Carrots', self.ask('How do I can corn?', 'What about carrots?'))

    def test_a_changed_recipe_is_not_given_the_tested_ones_times(self):
        for qs in (['How do I can pickled beets without vinegar?'], ['How do I can pickled beets?', 'Can I use half the vinegar?'],
                   ['How do I can pickled beets?', 'Can I use half the vinegar?', 'How long do I process them?'],
                   ['How do I can pickled beets?', 'What if I use water instead of vinegar?'],
                   ['How do I can pickled beets?', 'Can I put them in half-gallon jars?']):
            with self.subTest(qs=qs):
                got = self.ask(*qs)
                self.assertNotIn('Processing times for Pickled Beets', got)
                self.assertNotIn('0–1,000 ft: 30 min', got)
                self.assertIn('changes the tested recipe', got)
                self.assertIn('No processing-time table for pickled beets as changed in the question', got)
                self.assertIn('Pickled Beets (guide06, page 16)', got)   # named, as the recipe it was changed from

    def test_a_change_asked_without_saying_canning_is_still_a_canning_question(self):
        for q in ('Can I use half the vinegar in pickled beets?', 'Is it OK to put less vinegar in pickled beets?'):
            with self.subTest(q=q):
                got = self.ask(q)
                self.assertIn('changes the tested recipe', got)
                self.assertNotRegex(got, TIMES)
        for q in ('How do I clean jars with vinegar?', 'How long do pickled beets last in the fridge?'):
            with self.subTest(q=q):
                self.assertNotIn('processing-time table', self.ask(q).lower())

    def test_a_change_is_kept_when_the_food_is_asked_about_again(self):
        for qs in (['Can I make low-vinegar pickled beets?', 'How long do I process pickled beets?'],
                   ['How do I can pickled beets?', 'Can I use half the vinegar?', 'How long do I process pickled beets?'],
                   ['Can I use half the vinegar in pickled beets?', 'Is that safe?', 'How do I can pickled beets?']):
            with self.subTest(qs=qs):
                got = self.ask(*qs)
                self.assertNotIn('Processing times for Pickled Beets', got)
                self.assertNotIn('0–1,000 ft: 30 min', got)
                self.assertIn('changes the tested recipe', got)

    def test_a_fresh_food_or_the_recipe_as_written_starts_over(self):
        got = self.ask('Can I make low-vinegar pickled beets?', 'How do I can pickled beets exactly as written?')
        self.assertIn('Processing times for Pickled Beets', got)
        self.assertNotIn('changes the tested recipe', got)
        self.hits = [hit(1, 'guide04')]
        got = self.ask('Can I make low-vinegar pickled beets?', 'How do I can carrots?')
        self.assertIn('Processing times for Carrots', got)
        self.assertNotIn('changes the tested recipe', got)

    def test_a_changed_method_or_an_unlisted_addition_keeps_the_safeguards(self):
        got = self.ask('How do I can pickled beets?', 'Can I use an Instant Pot?')
        self.assertNotIn('Processing times for Pickled Beets', got)
        self.assertNotIn('0–1,000 ft: 30 min', got)
        self.assertIn('changes the tested recipe', got)
        self.assertIn('pickled beets as changed in the question', got)
        self.hits = [hit(1, 'guide04')]
        got = self.ask('How do I can carrots?', 'Can I add parsnips?')
        self.assertIn(RULE, got)
        self.assertNotIn('Processing times for Carrots', got)
        self.assertIn('changes the tested recipe', got)
        got = self.ask('How do I can carrots?', 'Can I add parsnips to them?')
        self.assertNotIn('Processing times for Carrots', got)

    def test_a_change_to_the_food_so_far_still_carries_on(self):
        for q in ('Can I use an Instant Pot?', 'Can I use an Instant Pot for the beets?', 'What about the microwave?',
                  'Can I use less vinegar?', 'Can I use two-quart jars?', 'Can I process them in the oven?'):
            with self.subTest(q=q):
                got = self.ask('How do I can pickled beets?', q)
                self.assertIn('changes the tested recipe', got)
                self.assertNotIn('Processing times for Pickled Beets', got)

    def test_raw_text_keeps_no_processing_time_even_a_sentence_later(self):
        # generated values, not real processing times: only where they end up is tested
        m, p, c = 41, 13, 37
        for said in (f'Pack the carrots into the jars. Process them {m} minutes at {p} pounds pressure.',
                     f'Fill jars to the line.\nProc. {m}\nmin. at {p} lb.',
                     f'Put on the lids. Then process {m} min at {p} psi.',
                     f'Wipe the rims. Processing time is {m} minutes; use {p} lbs pressure.'):
            with self.subTest(said=said):
                self.hits = [hit(None, 'guide04', kind='video', excerpt=f'{said} Simmer the soup {c} minutes before serving.')]
                got = self.ask('How do I can carrots?')
                self.assertNotIn(str(m), got)
                self.assertNotIn(f'{p} p', got)
                self.assertNotIn(f'{p} l', got)
                self.assertIn(f'Simmer the soup {c} minutes before serving.', got)   # cooking, not processing
        self.hits = [hit(None, 'guide04', kind='video', excerpt=f'Fill the jars. Process {m} minutes.')]
        self.assertIn(f'{m} minutes', self.ask('How do I treat a burn?'))   # only canning questions

    def test_raw_text_at_its_structural_edges(self):
        # generated values: a decimal, a capitalised caption with abbreviations, and the time a sentence after the
        # instruction; cooking and other facts keep theirs (#698)
        m, p, c = 47.5, 11.5, 33
        for said in (f'Pack the jars. Process them {m} minutes at {p} pounds pressure.',
                     f'PROCESSING TIMES FOR CARROTS\nPROC. {m} MIN. AT {p} LB.',
                     f'Proc. Time: {m} Min. Pressure: {p} PSI.',
                     f'Process the jars in a pressure canner. Allow {m} minutes at {p} psi.',
                     f'Process in a pressure canner.\n\n{m} minutes.'):
            with self.subTest(said=said):
                self.hits = [hit(None, 'guide04', kind='video',
                                 excerpt=f'{said} Simmer the soup {c} minutes before serving. Store the jars for 18 months.')]
                got = self.ask('How do I can carrots?')
                for v in (m, p, int(m), int(p)):
                    self.assertNotIn(f' {v} ', got.replace('\n', ' ').replace('.', ' . ').replace(' . 5', '.5'))
                self.assertIn(f'Simmer the soup {c} minutes before serving.', got)
                self.assertIn('Store the jars for 18 months.', got)

    def test_raw_text_does_not_depend_on_the_order_of_its_fields(self):
        # generated values: a heading or another field between processing fields, a time before its instruction, and a
        # hyphenated time; cooking, other facts and other subjects keep theirs (#698)
        m, n, p = 53, 59, 17
        for said in (f'PROCESSING\nPints: {m} minutes\nHEADSPACE\nLeave 1 inch.\nQuarts: {n} minutes at {p} pounds pressure.',
                     f'Process the jars.\n\nNote: wipe the rims.\n\nTime: {m} min. Pressure: {p} psi.',
                     f'{m} minutes at {p} pounds pressure. That is how long to process pint jars.',
                     f'Allow {m} minutes. Wipe the rims. Then process the jars at {p} psi.',
                     f'Give pints a {m}-minute process at {p}-pound pressure, quarts {n}-min.'):
            with self.subTest(said=said):
                self.hits = [hit(None, 'guide04', kind='video',
                                 excerpt=f'{said} Simmer the soup 33 minutes before serving. Store the jars for 18 months.')]
                got = self.ask('How do I can carrots?')
                for v in (m, n, p):
                    self.assertNotIn(str(v), got)
                self.assertIn('Simmer the soup 33 minutes before serving.', got)
                self.assertIn('Store the jars for 18 months.', got)
                self.assertIn(f'{m}', self.ask('How do I treat a burn?'))   # only canning questions
        self.hits = [hit(None, 'guide04', kind='video', excerpt=f'Roast the carrots {m} minutes. Rest them {n}-minutes.')]
        got = self.ask('How do I can carrots?')
        self.assertIn(f'{m} minutes', got)   # nothing here says to process
        self.assertIn(f'{n}-minutes', got)

    def test_other_sources_do_not_bring_times_back(self):
        said = 'Process pint jars for 25 minutes at 10 pounds pressure. Wash the jars first.'
        self.hits = [hit(None, 'guide04', kind='video', excerpt=said)]
        wiki = [{'zim': 'wiki', 'zim_key': 'wiki/A/Canning', 'title': 'Canning', 'excerpt': said, 'path': '/x'}]
        with mock.patch.object(assistant, 'encyclopedia_hits', lambda *a, **k: wiki):
            got = self.ask('How do I can carrots?')
            self.assertNotIn('25 minutes', got)
            self.assertNotIn('10 pounds', got)
            self.assertIn('Wash the jars first.', got)
            self.assertIn('25 minutes', self.ask('How do I treat a burn?'))   # only canning questions

    def test_a_third_turn_does_not_undo_a_change(self):
        got = self.ask('How do I can pickled beets?', 'What about a water bath without vinegar?', 'How long do I process them?')
        self.assertNotIn('Processing times for Pickled Beets', got)
        self.assertIn('plain beets', got)

    def test_no_tested_procedure_means_no_method_is_called_safe(self):
        for q in ('Can I water-bath can carrots?', 'How do I can carrots?', 'How do I can pork?'):
            with self.subTest(q=q):
                got = self.ask(q)
                self.assertIn('a tested pressure-canning procedure for this exact food, and that none was found here', got)
                self.assertIn('a pressure canner included', got)
        self.hits = [hit(1, 'guide04')]
        got = self.ask('How do I can carrots?')
        self.assertIn('start by saying it needs a pressure canner', got)
        self.assertNotIn('none was found here', got)
        self.assertNotIn('a pressure canner included', got)

    def test_a_new_subject_drops_it(self):
        for q in ('How do I store dried beans long term?', 'How long can chicken stay in the fridge?', 'How do I purify water?',
                  'How do I treat a burn?', 'What is the best way to start a fire?', 'How do I mix concrete?',
                  'Can I add sand to concrete?', 'Can I use a different router?', 'Should I add more air to my tires?',
                  'Is it safe to drink pond water?',
                  # a method or an amount, but of something else (#698, fourth review)
                  'Should I reheat soup in the microwave?', 'Can I dry apples in the oven?', 'How do I oven-dry apples?',
                  'Can I use more water in my radiator?', 'Should I use less water in my radiator?',
                  'Can I cook rice in an Instant Pot?', 'How long do I microwave popcorn?',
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



class RawSources(unittest.TestCase):
    """Each kind of outside text (not the library's canning pages), as chat() and its tools hand it to the model."""
    def setUp(self):
        self.said, self.calls, self.sent = '', [], []
        cat = {'by_id': {'guide01': {'id': 'guide01', 'kind': 'pdf', 'pages': 1, 'title': 'guide01'},
                         'web1': {'id': 'web1', 'kind': 'html', 'pages': 1, 'title': 'web1'},
                         'vid1': {'id': 'vid1', 'kind': 'video', 'pages': None, 'title': 'vid1'}}}
        lib = types.SimpleNamespace(catalog=lambda: cat, public=lambda r: hit(None, r['id']) | {'pages': r['pages']},
                                    page_texts=lambda r: [RULE_PAGE] if r['id'] == 'guide01' else [self.said],
                                    transcript=lambda v: {'cues': [{'t': 0, 'text': self.said}]})
        self.wiki = lambda: [{'zim': 'wiki', 'zim_key': 'wiki/A/Canning', 'title': 'Canning', 'excerpt': self.said,
                              'path': '/x'}]
        self.hits = []

        def search(q, k=8, *a, **kw):
            return ([hit(1, 'guide01')] if q == assistant.LOW_ACID_RULE else self.hits)[:k]

        def model(msgs, *a):
            self.sent.append([dict(m) for m in msgs])
            return self.calls.pop(0) if self.calls else ('ok [S1]', {})
        for name, new in (('S', lib), ('hybrid', search), ('_http_round', model), ('local_on', lambda: False),
                          ('INDEX', None), ('encyclopedia_hits', lambda *a, **k: self.wiki())):
            p = mock.patch.object(assistant, name, new)
            p.start()
            self.addCleanup(p.stop)
        p = mock.patch.object(assistant.encyclopedias, 'read', lambda *a, **k: self.wiki()[0] | {'text': self.said})
        p.start()
        self.addCleanup(p.stop)

    def through_each(self, q, said):
        """What the model is handed for q, with said as each kind of outside text in turn."""
        self.said, out = said, {}
        for name, about, tool in (
                ('video excerpt', None, None), ('web page excerpt', None, None), ('encyclopedia', None, None),
                ('search_encyclopedia', 'doc:guide01:1', ('search_encyclopedia', '{"query": "canning"}')),
                ('read_encyclopedia', 'doc:guide01:1', ('read_encyclopedia', '{"article": "wiki/A/Canning"}')),
                ('read_pages', 'doc:guide01:1', ('read_pages', '{"doc_id": "web1", "pages": [1]}')),
                ('get_timed_transcript', 'doc:guide01:1', ('get_timed_transcript', '{"video_id": "vid1"}')),
                ('open web page', 'doc:web1:1', None), ('open video', 'video:vid1:0', None)):
            self.hits = {'video excerpt': [hit(None, 'vid1', kind='video', excerpt=said)],
                         'web page excerpt': [hit(None, 'web1', kind='html', excerpt=said)]}.get(name, [])
            self.calls = [('', {0: {'id': 'c', 'name': tool[0], 'args': tool[1]}})] if tool else []
            assistant.chat([{'role': 'user', 'content': q}], about, lambda e: None, lambda: False)
            got = '\n'.join(m['content'] for m in self.sent[-1][1:] if m['role'] in ('system', 'tool'))
            self.assertIn(said.split()[0], got, name)   # the text did get there
            out[name] = got
        return out

    def test_a_cooking_word_does_not_keep_the_processing_fields_next_to_it(self):
        # generated values, not real processing times or pressures: only where they end up is tested
        m, p, c = 67, 23, 29
        for said in (f'PROCESSING\n\nHeat the lids; Time: {m} min; Pressure: {p} psi.',
                     f'Process the jars.\nBring to a simmer, Time {m} min, Gauge {p}.',
                     f'Process in a canner. Duration: {m} min / Gauge: {p}',
                     f'Process the jars.\nHeat the lids \u2014 {m} mins @ {p} lbs.',
                     f'Process the jars.\nCook the lids. Proc. Time {m} Min. Wt. Gauge {p} Lb.',
                     f'Processing:\nGauge {p}, {m} minutes.',
                     f'Process pints.\nSimmer the brine {c} minutes, then let stand {m} minutes at {p}.'):
            for name, got in self.through_each('How do I can carrots?', said).items():
                with self.subTest(said=said, source=name):
                    self.assertNotRegex(got, rf'\b({m}|{p})\b')
        said = f'Process pints.\nSimmer the brine {c} minutes, then let stand {m} minutes.'
        for name, got in self.through_each('How do I can carrots?', said).items():
            with self.subTest(source=name):
                self.assertIn(f'Simmer the brine {c} minutes', got)   # the cooking clause's own time
                self.assertNotRegex(got, rf'\b{m}\b')

    def test_cooking_and_other_facts_keep_theirs_in_every_source(self):
        said = 'Process the jars. Simmer the soup 33 minutes before serving. Store the jars for 18 months.'
        for name, got in self.through_each('How do I can carrots?', said).items():
            with self.subTest(source=name):
                self.assertIn('Simmer the soup 33 minutes before serving.', got)
                self.assertIn('Store the jars for 18 months.', got)
        said = 'Process the jars. Time: 67 min. Pressure: 23 psi.'
        for name, got in self.through_each('How do I treat a burn?', said).items():
            with self.subTest(source=name):
                self.assertIn('Time: 67 min. Pressure: 23 psi.', got)   # only canning questions


if __name__ == '__main__':
    unittest.main()
