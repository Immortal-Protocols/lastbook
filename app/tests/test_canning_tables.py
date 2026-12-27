"""A processing-time table reaches the model only when its own caption names the food asked about (#698 review).

The pickled beets recipe is on Guide 6 p15 and its table on p16, so Chat sent the recipe with the three-bean salad's
shorter times, and answers gave those for beets. The pages below are the Small pack's own text (2026-11-13-small-v2),
shortened, with U+FFFD where the PDF text has it. No library, index or model is needed.

  python3 -B -m unittest app.tests.test_canning_tables
"""
import importlib.util, re, sys, types, unittest
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from engine import canning_tables as ct   # noqa: E402

# A copy of its own: test_bridge puts a stub in place of assistant.chat for the whole run.
_spec = importlib.util.spec_from_file_location('assistant_for_canning_tables', ROOT / 'assistant.py')
assistant = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(assistant)

P14 = """
       PICKLED DILLED BEANS
       4 lbs fresh tender green or yellow beans (5 to 6 inches long)

                  Recommended~process~time~for~Pickled~Dilled~Beans~in~a~boiling-water~canner

                                             Process~Time~at~Altitudes~of
                  Style         Jar          0–           1,001–        Above
                  of~Pack       Size         1,000~ft     6,000~ft      6,000~ft
                  Raw           Pints        5~min        10            15




       PICKLED THREE-BEAN SALAD
       3/4 cup sugar
       1/4 cup oilRecommended~process~time~for~Pickled~Three-Bean~Salad~in~a~boiling-water~canner
       1/2 tsp canning or pickling salt    Process~Time~at~Altitudes~of
       1-1/4 cupsStyle
                   water       Jar         0–            1,001–       Above
                  of~Pack       Size         1,000~ft     6,000~ft      6,000~ft
                  Hot           Half-pints   15~min       20            25
                                or~Pints
6-14
""".replace('~', '\ufffd')
P15 = """
                                     Process~Time~at~Altitudes~of
          Style         Jar          0–           1,001–        Above
          of~Pack       Size         1,000~ft     6,000~ft      6,000~ft
          Raw           Pints        5~min        10            15

Yield: About 5 to 6 half-pints

Procedure: Wash and snap off ends of fresh beans. Cut or snap into 1- to 2-inch pieces. Blanch
3 minutes and cool immediately. Adjust lids and process.


          Recommended~process~time~for~Pickled~Three-Bean~Salad~in~a~boiling-water~canner

                                     Process~Time~at~Altitudes~of
          Style         Jar          0–           1,001–        Above
          of~Pack       Size         1,000~ft     6,000~ft      6,000~ft
          Hot           Half-pints   15~min       20            25
                        or~Pints



PICKLED BEETS
7 lbs of 2- to 2-1/2-inch diameter beets
4 cups vinegar (5%)

Yield: About 8 pints

Procedure: Trim off beet tops. Cover similar sizes together with boiling water and cook until
tender (about 25 to 30 minutes). Simmer 5 minutes. Adjust lids and process.
""".replace('~', '\ufffd')
P16 = """
                  Recommended~process~time~for~Pickled~Beets~in~a~boiling-water~canner

                                             Process~Time~at~Altitudes~of
                  Style         Jar          0–            1,001–       3,001–       Above
                  of~Pack       Size         1,000~ft      3,000~ft     6,000~ft     6,000~ft
                 Pickled~Beets
                 Hot        Pints~or         30~min        35           40           45
                            Quarts



       PICKLED CARROTS
       2-3/4 lbs peeled carrots (about 3-1/2 lbs as purchased)
                  Pickled~Carrots
       1 cup waterRecommended~process~time~for~Pickled~Beets~in~a~boiling-water~canner
       2 cups sugar
       2 tsp canning salt                  Process~Time~at~Altitudes~of
                  Style
       8 tsp mustard seed      Jar         0–            1,001–         3,001–      Above
                  of~Pack      Size        1,000~ft      3,000~ft       6,000~ft    6,000~ft
       4 tsp celery seed
                 Hot        Pints~or    30~min        35              40           45
                            Quarts
                Recommended~process~time~for~Pickled~Carrots~in~a~boiling-water~canner
       Yield: About 4 pints
                                             Process~Time~at~Altitudes~of
       Procedure:     Wash andJar
                  Style
                                 peel carrots.
                                            0–
                                               Cut into 1,001–
                                                        rounds thatAbove
                                                                      are approximately 1/2-inch thick.
       Combine of~Pack
                  vinegar, water,
                                Sizesugar and  canning salt
                                            1,000~ft         in an 8-quart
                                                        6,000~ft    6,000~ft Dutch oven or stockpot. Bring to a
       boil and boil
                  Hot 3 minutes.    Add carrots
                                Pints           and bring
                                            15~min      20 back to a25boil. Then reduce heat to a simmer and
       heat until half-cooked (about 10 minutes). Adjust lids and process.



                 Recommended~process~time~for~Pickled~Carrots~in~a~boiling-water~canner

                                             Process~Time~at~Altitudes~of
                 Style          Jar          0–           1,001–        Above
                 of~Pack        Size         1,000~ft     6,000~ft      6,000~ft
                 Hot            Pints        15~min       20            25
""".replace('~', '\ufffd')
# Guide 4 p10 (not in the Small pack): a plain vegetable, two pressure tables, a style that spans both rows
PLAIN = """
       CARROTS—SLICED OR DICED
       Procedure: Wash, peel, and rewash carrots. Slice or dice.

                  Recommended~process~time~for~Carrots~in~a
                  dial-gauge~pressure~canner
                                                         Canner~Pressure~(PSI)~at~Altitudes~of
                  Style       Jar          Process       0–          2,001–         4,001–       6,001–
                  of~Pack     Size         Time          2,000~ft    4,000~ft       6,000~ft     8,000~ft
                  Hot          Pints        25~min       11~lb        12~lb          13~lb       14~lb
                  and
                  Raw          Quarts       30           11           12             13          14




                  Recommended~process~time~for~Carrots~in~a
                  weighted-gauge~pressure~canner
                                                         Canner~Pressure~(PSI)~at~Altitudes~of
                  Style       Jar          Process       0–                         Above
                  of~Pack     Size         Time          1,000~ft                   1,000~ft
                  Hot         Pints        25~min        10~lb                       15~lb           4
                  and
                  Raw         Quarts       30            10                          15
""".replace('~', '\ufffd')
RULE_PAGE = 'Therefore, all low-acid foods should be sterilized at 240° to 250°F, attainable with pressure canners.'
GUIDE6 = [''] * 13 + [P14, P15, P16]
TIMES = re.compile(r'\d+\s*min\W+\d+\s+\d+')   # a table row's times, as a page prints them


class Asked(unittest.TestCase):
    def test_plain_or_pickled(self):
        for q, plain in (('Can I water-bath can carrots?', True), ('How do I can pickled beets?', False),
                         ('Is it safe to water-bath can fresh green beans without vinegar?', True),
                         ('Can I can carrots without pickling them?', True), ('How do I can dilly beans?', False),
                         ('How do I can beets in vinegar?', False), ('How do I can cucumbers?', False)):
            with self.subTest(q=q):
                self.assertEqual(ct.asked(q).plain, plain)

    def test_label(self):
        for q, label in (('How do I pickle radishes in a water bath?', 'pickles'), ('How do I can pickles?', 'pickles'),
                         ('How do I can pickled beets?', 'pickled beets'), ('How do I can green beans?', 'green beans')):
            with self.subTest(q=q):
                self.assertEqual(ct.asked(q).label, label)

    def test_no_food_named(self):
        for q in ('How does altitude change canning times?', 'Do I need a pressure canner?'):
            with self.subTest(q=q):
                self.assertIsNone(ct.asked(q))

    def test_a_caption_must_name_the_food_and_nothing_else(self):
        for q, caption, want in (
                ('How do I can pickled beets?', 'Pickled Beets', True),
                ('How do I can pickled beets?', 'Pickled Three-Bean Salad', False),
                ('How do I can pickled beets?', 'No Sugar Added Pickled Beets', False),
                ('How do I can beets?', 'Pickled Beets', False),
                ('How do I can beets?', 'Beets', True),
                ('How do I can pickled beets?', 'Beets', False),
                ('How do I make pickled green beans in a boiling-water bath?', 'Pickled Dilled Beans', True),
                ('How do I make pickled green beans in a boiling-water bath?', 'Pickled Three-Bean Salad', False),
                ('How do I can pickled three-bean salad?', 'Pickled Three-Bean Salad', True),
                ('How do I can pickled three-bean salad?', 'Pickled Dilled Beans', False),
                ('How do I can pickled lima beans?', 'Pickled Dilled Beans', False),
                ('How do I can green beans?', 'Snap and Italian Beans', True),
                ('How do I can green beans?', 'Beans or Peas', False),
                ('How do I can green beans?', 'Lima Beans', False),
                ('Canning zucchini', 'Tomatoes with Okra or Zucchini', False),
                ('How do I can pickled corn relish?', 'Pickled Corn Relish', True),
                ('How do I can pickled corn?', 'Pickled Corn Relish', False)):
            with self.subTest(q=q, caption=caption):
                self.assertEqual(ct.asked(q).matches(caption), want)


class Read(unittest.TestCase):
    def test_a_table_keeps_its_food_method_and_altitudes(self):
        t = ct.read(P16)
        self.assertEqual([(x['food'], x['method']) for x in t],
                         [('Pickled Beets', 'boiling-water canner'), ('Pickled Carrots', 'boiling-water canner')])
        self.assertEqual(t[0]['lines'], ['Hot pack, Pints or Quarts: 0–1,000 ft: 30 min; 1,001–3,000 ft: 35 min; '
                                         '3,001–6,000 ft: 40 min; Above 6,000 ft: 45 min'])
        self.assertEqual(t[1]['lines'], ['Hot pack, Pints: 0–1,000 ft: 15 min; 1,001–6,000 ft: 20 min; Above 6,000 ft: 25 min'])

    def test_a_table_with_no_caption_belongs_to_no_food(self):
        self.assertEqual([x['food'] for x in ct.read(P15)], ['Pickled Three-Bean Salad'])

    def test_pressure_tables(self):
        dial, weighted = ct.read(PLAIN)
        self.assertEqual((dial['food'], dial['method']), ('Carrots', 'dial-gauge pressure canner'))
        self.assertEqual(dial['lines'], [
            'Hot and Raw pack, Pints: 25 min at 0–2,000 ft: 11 lb; 2,001–4,000 ft: 12 lb; 4,001–6,000 ft: 13 lb; 6,001–8,000 ft: 14 lb',
            'Hot and Raw pack, Quarts: 30 min at 0–2,000 ft: 11 lb; 2,001–4,000 ft: 12 lb; 4,001–6,000 ft: 13 lb; 6,001–8,000 ft: 14 lb'])
        self.assertEqual(weighted['method'], 'weighted-gauge pressure canner')
        self.assertEqual(weighted['lines'][0], 'Hot and Raw pack, Pints: 25 min at 0–1,000 ft: 10 lb; Above 1,000 ft: 15 lb')

    def test_a_table_ends_where_the_next_recipe_starts(self):   # Guide 6 p33: one blank line, then a photo's label
        text = P16.split('PICKLED CARROTS')[0].rstrip() + ('\n\n          No Sugar Added\nSWEET PICKLE SLICES\n'
                                                           '1 tbsp canning    salt             4 cups cider vinegar\n')
        self.assertEqual([x['food'] for x in ct.read(text)], ['Pickled Beets'])

    def test_a_table_that_cannot_be_read_is_not_guessed(self):
        for bad in (P16.replace('35           40           45', '35           40'),          # a time missing
                    P16.replace('3,001–       Above', '3,001–', 1),                           # a heading missing
                    P16.replace('35           40           45', '35           20           45')):   # less time higher up
            with self.subTest(bad=bad[380:560]):
                self.assertNotIn('Pickled Beets', [x['food'] for x in ct.read(bad)])

    def test_two_copies_that_disagree_are_not_used(self):
        other = P16.split('PICKLED CARROTS')[0]
        self.assertEqual(ct.read(other + other.replace('30\ufffdmin', '10\ufffdmin')), [])
        self.assertEqual(len(ct.read(other + other)), 1)


class Page(unittest.TestCase):
    def body(self, q, text):
        return ct.page(ct.asked(q), text)

    def test_beets_do_not_get_the_bean_salads_times(self):
        got = self.body('How do I can pickled beets?', P15)
        self.assertNotRegex(got.replace('\ufffd', ' '), TIMES)
        self.assertNotRegex(got.replace('\ufffd', ' '), r'15 min|5 min\b')
        for kept in ('PICKLED BEETS', '4 cups vinegar (5%)', 'about 25 to 30 minutes', 'Yield: About 8 pints'):
            self.assertIn(kept, got)

    def test_the_matching_table_comes_first_and_the_garbled_copies_go(self):
        got = self.body('How do I can pickled carrots?', P16)
        self.assertTrue(got.startswith('Processing times for Pickled Carrots, boiling-water canner'))
        rest = got.split('Above 6,000 ft: 25 min', 1)[1].replace('\ufffd', ' ')
        self.assertNotRegex(rest, r'\b(?:15|30) min\b|\b[34]5\b|\b40\b|a25')
        for kept in ('2-3/4 lbs peeled carrots', '2 tsp canning salt', 'Add carrots', 'about 10 minutes'):
            self.assertIn(kept, rest)

    def test_a_plain_question_does_not_get_a_pickled_recipe(self):
        got = self.body('Can I water-bath can carrots?', P16)
        self.assertIn('Pickled Carrots', got)   # named, so an answer can say it is another product
        for gone in ('15', '2-3/4 lbs', 'celery seed', 'Dutch oven'):
            self.assertNotIn(gone, got)

    def test_a_plain_question_keeps_its_plain_page(self):
        got = self.body('How do I can carrots?', PLAIN)
        self.assertIn('Hot and Raw pack, Quarts: 30 min', got)
        self.assertIn('Wash, peel, and rewash carrots', got)

    def test_ingredients_printed_among_the_rows_keep_their_amounts(self):
        got = ct.without_tables(P16.replace('4 tsp celery seed', '1 lb onions, sliced'))
        self.assertIn('1 lb onions, sliced', got)

    def test_a_page_without_tables_or_pickles_is_unchanged(self):
        for q in ('How do I can pickled beets?', 'Can I water-bath can carrots?'):
            self.assertEqual(self.body(q, RULE_PAGE), RULE_PAGE)


def hit(page, doc='guide06', kind='pdf', excerpt='excerpt'):
    return {'doc_id': doc, 'title': doc, 'publisher': 'USDA', 'year': '2015', 'trust': 'x', 'kind': kind, 'page': page,
            't': None, 'excerpt': excerpt}


class InChat(unittest.TestCase):
    """What chat() and its tools hand the model."""
    def setUp(self):
        docs = {'guide06': GUIDE6, 'guide01': [RULE_PAGE], 'guide04': [PLAIN]}
        self.hits = [hit(1, 'guide01'), hit(15)]
        cat = {'by_id': {d: {'id': d, 'kind': 'pdf', 'pages': len(p), 'title': d} for d, p in docs.items()}}
        lib = types.SimpleNamespace(catalog=lambda: cat, page_texts=lambda r: docs[r['id']], public=lambda r: hit(None, r['id'])
                                    | {'pages': r['pages']})
        self.sent = []

        def model(msgs, tools, cancelled, wrote, set_state):
            self.sent.append([dict(m) for m in msgs])
            return self.calls.pop(0) if self.calls else ('ok [S1]', {})
        self.calls = []
        for name, new in (('S', lib), ('hybrid', lambda q, k=8, *a, **kw: self.hits[:k]), ('_http_round', model),
                          ('encyclopedia_hits', lambda *a, **k: []), ('local_on', lambda: False)):
            p = mock.patch.object(assistant, name, new)
            p.start()
            self.addCleanup(p.stop)

    def ask(self, q):
        self.events = []
        assistant.chat([{'role': 'user', 'content': q}], None, self.events.append, lambda: False)
        return '\n'.join(m['content'] for m in self.sent[-1][1:] if m['role'] in ('system', 'tool'))

    def test_beets_get_their_own_table_cited_to_its_own_page(self):
        got = self.ask('How do I can pickled beets?')
        block = next(b for b in got.split('<<SOURCE ') if 'Processing times for Pickled Beets' in b)
        self.assertIn('page 16', block.split('\n')[1])
        self.assertIn('0–1,000 ft: 30 min', block)
        self.assertNotIn('Three-Bean Salad,', got)
        self.assertNotIn('15 min', got)
        shown = next(e for e in self.events if e['type'] == 'sources')['sources']
        self.assertIn(16, [s['page'] for s in shown])

    def test_no_matching_table_is_said(self):
        got = self.ask('How do I can carrots?')
        self.assertIn('No processing-time table for carrots was found', got)
        self.assertNotRegex(got.replace('\ufffd', ' '), TIMES)

    def test_related_tables_are_named_without_their_times(self):
        got = self.ask('How do I can pickled kidney beans?')
        self.assertIn('Pickled Dilled Beans (guide06, page 14)', got)
        self.assertNotRegex(got.replace('\ufffd', ' '), TIMES)

    def test_a_table_that_cannot_be_read_is_pointed_to(self):
        bad = GUIDE6[:15] + [P16.replace('35           40           45', '35           40')]
        with mock.patch.object(assistant.S, 'page_texts', lambda r: bad if r['id'] == 'guide06' else [RULE_PAGE]):
            got = self.ask('How do I can pickled beets?')
        self.assertIn('tell the person to open that page: Pickled Beets (guide06, page 16)', got)
        self.assertNotRegex(got.replace('\ufffd', ' '), r'30 min\b')

    def test_a_plain_food_with_a_table_gets_it(self):
        self.hits = [hit(1, 'guide01'), hit(16), hit(1, 'guide04')]
        got = self.ask('How do I can carrots?')
        self.assertIn('Processing times for Carrots, dial-gauge pressure canner', got)
        self.assertNotIn('No processing-time table', got)
        self.assertNotIn('Dutch oven', got)

    def test_an_excerpt_cannot_bring_the_table_back(self):
        bad = 'Pickled Three-Bean Salad in a boiling-water canner Process Time at Altitudes of Hot Half-pints 15 min 20 25'
        self.hits = [hit(1, 'guide01')] * 4 + [hit(15, excerpt=bad)]
        self.assertNotIn('15 min', self.ask('How do I can pickled beets?'))

    def test_the_tools_follow_the_same_rule(self):
        bad = 'Process Time at Altitudes of Hot Half-pints 15 min 20 25'
        self.hits = [hit(1, 'guide01'), hit(15, excerpt=bad)]
        for name, args in (('read_pages', '{"doc_id": "guide06", "pages": [14, 15]}'), ('search_library', '{"query": "beets"}')):
            with self.subTest(tool=name):
                self.calls = [('', {0: {'id': 'c', 'name': name, 'args': args}})]
                self.assertNotRegex(self.ask('How do I can pickled beets?').replace('\ufffd', ' '), r'15 min|min\W+\d+ +\d')

    def test_a_question_about_plain_food_gets_the_low_acid_rule(self):
        # stated by kind of food, so it also covers foods that no list here names (parsnips)
        for q in ('Can I water-bath can carrots?', 'Can I water-bath can parsnips?', 'How do I can chicken?',
                  'Can I water-bath can peaches?', 'Is it safe to can tomatoes in a boiling-water bath?'):
            with self.subTest(q=q):
                got = self.ask(q)
                self.assertIn('Low-acid foods are plain vegetables, meat, poultry, seafood', got)
                self.assertIn('only by a tested recipe for that exact food and variety', got)
                self.assertIn('Tomatoes and figs', got)
                self.assertIn('[S1]', got.split('Low-acid foods are plain')[1])   # the page that states it
                self.assertLess(got.index('Low-acid foods are plain'), (got + 'No processing-time').index('No processing-time'))

    def test_only_a_question_about_a_water_bath_is_told_to_start_with_no(self):
        for q, no in (('Can I water-bath can carrots?', True), ('Is it safe to can carrots in a boiling-water bath?', True),
                      ('Can I can green beans in boiling water?', True), ('How do I can chicken?', False),
                      ('How long do I pressure can corn?', False)):
            with self.subTest(q=q):
                got = self.ask(q)
                self.assertEqual('start the answer with "No"' in got, no)
                self.assertEqual('start by saying' in got, not no)
                self.assertIn('needs a pressure canner', got)

    def test_the_rule_allows_mixtures_with_enough_acid(self):
        got = self.ask('Can I water-bath can salsa?')
        self.assertIn('Mixtures such as salsa', got)
        self.assertIn('tested recipe', got)

    def test_a_pickled_question_does_not_get_the_low_acid_rule(self):
        for q in ('How do I can pickled beets?', 'Can I water-bath can dilly beans (pickled green beans with vinegar)?',
                  'How do I can pickled radishes?'):
            with self.subTest(q=q):
                self.assertNotIn('Low-acid foods are plain', self.ask(q))

    def test_the_rule_is_only_given_with_a_page_that_states_it(self):
        self.hits = [hit(15)]
        self.assertNotIn('Low-acid foods are plain', self.ask('Can I water-bath can carrots?'))

    def test_other_questions_do_not_get_the_rule(self):
        self.hits = [hit(1, 'guide01'), hit(15)]
        for q in ('How do I store dried beans long term?', 'How do I bake a cheesecake in a water bath?',
                  'Can I eat canned food after a flood?'):
            with self.subTest(q=q):
                self.assertNotIn('Low-acid foods are plain', self.ask(q))

    def test_other_questions_get_the_page_as_before(self):
        self.hits = [hit(15)]
        for q in ('How do I store dried beans long term?', 'How does altitude change canning times?'):
            with self.subTest(q=q):
                self.assertIn(assistant.page_body(P15, 3200), self.ask(q))


if __name__ == '__main__':
    unittest.main()
