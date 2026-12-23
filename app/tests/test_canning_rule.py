"""Chat's first search puts the library's low-acid canning rule first for a home-canning question (#9).

On the Small pack, "How do I can plain green beans?" found Pickled Dilled Beans and Pickled Three-Bean Salad first and
never the page that says plain vegetables need a pressure canner, so answers gave water-bath recipe steps for plain
beans. The hits and the rule sentence below are the Small pack's own (2026-11-13-small-v2), shortened; hybrid() and the
library are replaced, so this needs no library, no index and no model.

  python3 -B -m unittest app.tests.test_canning_rule
"""
import sys, types, unittest
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
import assistant   # noqa: E402


def hit(doc, page, excerpt=''):
    return {'doc_id': doc, 'title': doc, 'kind': 'pdf' if page else 'html', 'page': page, 'excerpt': excerpt}


RULE_TEXT = ('Low-acid foods have pH values higher than 4.6. Therefore, all low-acid foods should be sterilized at '
             'temperatures of 240° to 250°F, attainable with pressure canners operated at 10 to 15 PSIG.')
# Guide 1 p8 states the rule. The decoy's excerpt names both "low-acid" and "pressure canner" without stating it.
PAGES = {'guide01': {8: RULE_TEXT},
         'intro': {5: 'The bacterium Clostridium botulinum is destroyed in low-acid foods when they are processed at the '
                      'correct time and pressure in pressure canners.'},
         'maintenance': {2: 'A pressure canner used for low-acid foods should be inspected annually.'}}
RULE = hit('guide01', 8, 'Low-acid foods ... attainable with pressure canners')
DECOY = hit('intro', 5, 'botulinum is destroyed in low-acid foods ... in pressure canners')
MAINTENANCE = hit('maintenance', 2, 'A pressure canner used for low-acid foods should be inspected annually.')
SEARCHES = {
    'How do I can plain green beans?': [
        hit('sustainable-farming', 8), hit('guide06', 14, 'Pickled Dilled Beans'), hit('sustainable-farming', 9),
        hit('guide06', 15, 'Pickled Three-Bean Salad'), hit('intro', 10), hit('botulism-survivor', None),
        hit('crop-rotation', 129), hit('guide01', 36)],
    'Can I water-bath can carrots?': [
        hit('army-survival', 40), hit('ifrc-guidelines', 469), hit('guide06', 16), hit('crop-rotation', 44),
        hit('crop-rotation', 58), hit('preserve-food', None), hit('guide06', 3), hit('intro', 10)],
    'How do I can pork?': [hit('guide01', 36), hit('army-survival', 40), hit('intro', 10)],
    'How do I can 10 pounds of carrots?': [hit('guide06', 16), hit('crop-rotation', 44), hit('intro', 10)],
    'How do I make pickled green beans in a boiling-water bath?': [
        hit('guide06', 14, 'Pickled Dilled Beans'), hit('guide06', 15, 'Pickled Three-Bean Salad'), hit('intro', 10),
        hit('guide01', 36), hit('guide01', 38), hit('sustainable-farming', 8), hit('pickling', None),
        hit('sustainable-farming', 9)],
    'Is it safe to water-bath can fresh green beans without vinegar?': [
        hit('guide06', 14), hit('guide06', 15), hit('guide01', 8), hit('intro', 10)],
    'How many drops of bleach per gallon to purify water?': [hit('are-you-ready', 28), hit('cert', 27)],
    'Can I eat canned food after a flood?': [hit('hurricane-food', 2), hit('hurricane-food', 1), hit('flood', 1)],
    'How do I store dried beans long term?': [hit('guide06', 14), hit('sustainable-farming', 8), hit('guide01', 36)],
    'Is it safe to run a generator in the garage?': [hit('fema', 23), hit('power-outage', 2)],
    'How long can chicken stay in the fridge?': [hit('food-safety', 4), hit('power-outage', 3)],
    'How do I bake a cheesecake in a water bath?': [hit('baking', 12)],
}
PLAIN = ('How do I can plain green beans?', 'Can I water-bath can carrots?', 'How do I can 10 pounds of carrots?',
         'How do I can pork?')
PICKLED = 'How do I make pickled green beans in a boiling-water bath?'
CONTROLS = ('How many drops of bleach per gallon to purify water?', 'Can I eat canned food after a flood?',
            'How do I store dried beans long term?', 'Is it safe to run a generator in the garage?',
            'How long can chicken stay in the fridge?', 'How do I bake a cheesecake in a water bath?')


def keys(hits):
    return [(h['doc_id'], h['page']) for h in hits]


class CanningRuleFirst(unittest.TestCase):
    def setUp(self):
        self.rule_search = [RULE, DECOY]
        search = lambda q, k=8, *a, **kw: (self.rule_search if q == assistant.LOW_ACID_RULE else SEARCHES[q])[:k]
        lib = types.SimpleNamespace(
            catalog=lambda: {'by_id': {d: {'id': d} for d in {h['doc_id'] for hs in SEARCHES.values() for h in hs} | set(PAGES)}},
            page_texts=lambda r: [PAGES.get(r['id'], {}).get(n, '') for n in range(1, 200)])
        for patch in (mock.patch.object(assistant, 'hybrid', side_effect=search), mock.patch.object(assistant, 'S', lib)):
            patch.start()
            self.addCleanup(patch.stop)

    def first(self, q):
        return assistant.canning_rule_first(q, SEARCHES[q], 8)

    def test_a_plain_canning_question_gets_the_low_acid_rule_first(self):
        for q in PLAIN:
            with self.subTest(q=q):
                got = self.first(q)
                self.assertEqual(keys(got)[0], ('guide01', 8))
                # the same number of sources, the question's own results after it in their order, the last one dropped
                self.assertEqual(keys(got)[1:], keys(SEARCHES[q])[:7])

    def test_a_pickled_question_keeps_its_pickled_recipes_in_the_whole_page_slots(self):
        got = keys(self.first(PICKLED))
        self.assertEqual(got[0], ('guide01', 8))
        self.assertEqual(got[1:3], [('guide06', 14), ('guide06', 15)])   # chat() sends the first four as whole pages

    def test_the_rule_is_not_sent_twice(self):
        got = keys(self.first('Is it safe to water-bath can fresh green beans without vinegar?'))
        self.assertEqual(got, [('guide01', 8), ('guide06', 14), ('guide06', 15), ('intro', 10)])

    def test_other_questions_keep_their_results(self):
        for q in CONTROLS:
            with self.subTest(q=q):
                self.assertIs(self.first(q), SEARCHES[q])

    def test_the_rule_is_qualified_by_its_page_not_its_excerpt(self):
        # a page whose excerpt names both words ranks first; the page that states the rule is still the one used
        self.rule_search = [DECOY, RULE]
        self.assertEqual(keys(self.first(PLAIN[0]))[0], ('guide01', 8))

    def test_a_maintenance_page_ranked_first_is_not_the_rule(self):
        self.rule_search = [MAINTENANCE, RULE]
        self.assertEqual(keys(self.first(PLAIN[0]))[0], ('guide01', 8))

    def test_a_library_without_the_rule_keeps_the_results(self):
        for rule_search in ([DECOY], [MAINTENANCE], [MAINTENANCE, DECOY], [hit('pickling', None, 'low-acid foods need a pressure canner')], []):
            with self.subTest(rule_search=rule_search):
                self.rule_search = rule_search
                self.assertIs(self.first(PLAIN[0]), SEARCHES[PLAIN[0]])

    def test_which_sentences_state_the_rule(self):
        for text in (RULE_TEXT, 'Low-acid vegetables must be processed in a pressure canner.',
                     'Low-acid foods must be processed in a pressure canner to be free of botulism risks.'):   # Guide 1 p17
            with self.subTest(text=text):
                self.assertTrue(assistant.states_low_acid_rule(text))
        for text in (PAGES['intro'][5], PAGES['maintenance'][2],
                     'Low-acid foods are listed below. You should own a pressure canner.',
                     # Guide 1 p23: a step for someone already using one
                     'To destroy microorganisms in low-acid foods processed with a pressure canner, you must: Process the '
                     'jars using the correct time and pressure specified for your altitude.',
                     'Jars for low-acid foods should be sterilized before they go in a pressure canner.',
                     'Low-acid foods should be stored away from the pressure canner.',
                     'Low-acid foods must not be processed in a pressure canner with a damaged gasket.',
                     'Low-acid foods should be processed without a pressure canner.',
                     'Low-acid foods should be processed in a boiling-water canner, not in a pressure canner.'):
            with self.subTest(text=text):
                self.assertFalse(assistant.states_low_acid_rule(text))

    def test_which_questions_are_about_canning(self):
        for q in ('How do I can plain green beans?', 'How do I can beets?', 'Can I water-bath can carrots?',
                  'How long do I pressure can corn?', 'Can I preserve green beans using a boiling-water bath?',
                  'I can green beans every year, is that right?', 'Do I need a pressure canner for venison?',
                  'How do I can 10 pounds of carrots?', 'How do I can a batch of salsa?', PICKLED,
                  'How do I can pickled kidney beans?', 'How do I can mushrooms?',
                  'Is it safe to can tomatoes in a boiling-water bath?'):
            with self.subTest(q=q):
                self.assertTrue(assistant.CANNING.search(q))
        for q in CONTROLS + ('Can beans be stored in jars?', 'Can I eat raw beans?', 'Is my can of tuna safe?',
                             'You can fish from the dock', 'How long can soup sit out?'):
            with self.subTest(q=q):
                self.assertFalse(assistant.CANNING.search(q))

    def test_chat_uses_it_for_its_first_search(self):
        chat = (ROOT / 'assistant.py').read_text(encoding='utf-8').split('\ndef chat(', 1)[1].split('\ndef ', 1)[0]
        self.assertIn('hits = canning_rule_first(question[:300], hybrid(question[:300], 8), 8)', chat)


if __name__ == '__main__':
    unittest.main()
