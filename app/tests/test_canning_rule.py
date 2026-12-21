"""Chat's first search puts the library's low-acid canning rule first for a home-canning question (#9).

On the Small pack, "How do I can plain green beans?" found Pickled Dilled Beans and Pickled Three-Bean Salad first and
never the page that says plain vegetables need a pressure canner, so answers gave water-bath recipe steps for plain
beans. The hits below are the Small pack's own (2026-11-13-small-v2), shortened; hybrid() is replaced, so this needs no
library, no index and no model.

  python3 -B -m unittest app.tests.test_canning_rule
"""
import sys, unittest
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
import assistant   # noqa: E402


def hit(doc, page, excerpt=''):
    return {'doc_id': doc, 'title': doc, 'kind': 'pdf' if page else 'html', 'page': page, 'excerpt': excerpt}


RULE = hit('guide01', 8, 'Low-acid foods ... should be sterilized at temperatures of 240° to 250°F, attainable with pressure '
                         'canners operated at 10 to 15 PSIG')
SEARCHES = {
    assistant.LOW_ACID_RULE: [RULE, hit('intro', 5, 'Food was processed in a pressure canner. low-acid foods')],
    'How do I can plain green beans?': [
        hit('sustainable-farming', 8), hit('guide06', 14, 'Pickled Dilled Beans'), hit('sustainable-farming', 9),
        hit('guide06', 15, 'Pickled Three-Bean Salad'), hit('intro', 10), hit('botulism-survivor', None),
        hit('crop-rotation', 129), hit('guide01', 36)],
    'Can I water-bath can carrots?': [
        hit('army-survival', 40), hit('ifrc-guidelines', 469), hit('guide06', 16), hit('crop-rotation', 44),
        hit('crop-rotation', 58), hit('preserve-food', None), hit('guide06', 3), hit('intro', 10)],
    'How do I make pickled green beans in a boiling-water bath?': [
        hit('guide06', 14, 'Pickled Dilled Beans'), hit('guide06', 15, 'Pickled Three-Bean Salad'), hit('intro', 10),
        hit('guide01', 36), hit('guide01', 38), hit('sustainable-farming', 8), hit('pickling', None),
        hit('sustainable-farming', 9)],
    'Is it safe to water-bath can fresh green beans without vinegar?': [
        hit('guide06', 14), hit('guide06', 15), hit('guide01', 8, RULE['excerpt']), hit('intro', 10)],
    'How many drops of bleach per gallon to purify water?': [hit('are-you-ready', 28), hit('cert', 27)],
    'Can I eat canned food after a flood?': [hit('hurricane-food', 2), hit('hurricane-food', 1), hit('flood', 1)],
    'How do I store dried beans long term?': [hit('guide06', 14), hit('sustainable-farming', 8), hit('guide01', 36)],
    'Is it safe to run a generator in the garage?': [hit('fema', 23), hit('power-outage', 2)],
}
PLAIN = ('How do I can plain green beans?', 'Can I water-bath can carrots?')
PICKLED = 'How do I make pickled green beans in a boiling-water bath?'
CONTROLS = ('How many drops of bleach per gallon to purify water?', 'Can I eat canned food after a flood?',
            'How do I store dried beans long term?', 'Is it safe to run a generator in the garage?')


def keys(hits):
    return [(h['doc_id'], h['page']) for h in hits]


class CanningRuleFirst(unittest.TestCase):
    def setUp(self):
        self.rule = SEARCHES[assistant.LOW_ACID_RULE]
        search = lambda q, k=8, *a, **kw: (self.rule if q == assistant.LOW_ACID_RULE else SEARCHES[q])[:k]
        patch = mock.patch.object(assistant, 'hybrid', side_effect=search)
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
        q = 'Is it safe to water-bath can fresh green beans without vinegar?'
        got = keys(self.first(q))
        self.assertEqual(got, [('guide01', 8), ('guide06', 14), ('guide06', 15), ('intro', 10)])

    def test_other_questions_keep_their_results(self):
        for q in CONTROLS:
            with self.subTest(q=q):
                self.assertIs(self.first(q), SEARCHES[q])

    def test_a_library_without_the_rule_keeps_the_results(self):
        for rule in ([hit('pickling', None, 'Pickled foods may be processed in a boiling-water canner')], []):
            with self.subTest(rule=rule):
                self.rule = rule
                self.assertIs(self.first(PLAIN[0]), SEARCHES[PLAIN[0]])

    def test_which_questions_are_about_canning(self):
        for q in ('How do I can plain green beans?', 'How do I can beets?', 'Can I water-bath can carrots?',
                  'How long do I pressure can corn?', 'Can I preserve green beans using a boiling-water bath?',
                  'I can green beans every year, is that right?', 'Do I need a pressure canner for venison?'):
            with self.subTest(q=q):
                self.assertTrue(assistant.CANNING.search(q))
        for q in CONTROLS + ('Can beans be stored in jars?', 'Can I eat raw beans?', 'Is my can of tuna safe?',
                             'You can fish from the dock'):
            with self.subTest(q=q):
                self.assertFalse(assistant.CANNING.search(q))

    def test_chat_uses_it_for_its_first_search(self):
        chat = (ROOT / 'assistant.py').read_text(encoding='utf-8').split('\ndef chat(', 1)[1].split('\ndef ', 1)[0]
        self.assertIn('hits = canning_rule_first(question[:300], hybrid(question[:300], 8), 8)', chat)


if __name__ == '__main__':
    unittest.main()
