"""Library search snippets, including the saved-page reader and SQLite unicode61 path."""
import html
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.parse import urlencode

import server


class SnippetHighlights(unittest.TestCase):
    def check(self, raw, expected):
        # Brackets show where SQLite put its markers, even between a base and its vowel.
        self.assertEqual(server.clean_snip(raw.replace('[', '\x01').replace(']', '\x02')), expected)

    def test_fragmented_tokens(self):
        for raw, word in (
            ('[द]ि[ल]्[ल]ी', 'दिल्ली'), ('[प]ु[ल]', 'पुल'), ('[द]े[श]', 'देश'),
            ('[ঢ]া[ক]া', 'ঢাকা'), ('[কলক]া[ত]া', 'কলকাতা'),
            ('[กร]ุ[งเทพมหานคร]', 'กรุงเทพมหานคร'), ('[ភ]្[ន]ំ[ព]េ[ញ]', 'ភ្នំពេញ'),
            ('[ရန]်[က]ု[န]်', 'ရန်ကုန်'), ('[މ]ާ[ލ]ެ', 'މާލެ'),
            ('[ش]َ[ار]ِ[ع]ُ', 'شَارِعُ'), ('[Cafe]\u0301', 'Cafe\u0301'),
            ('[Киі]\u0308[в]', 'Киі\u0308в'), ('[α]\u0301', 'α\u0301'),
        ):
            with self.subTest(word=word):
                self.check(raw, f'<mark>{word}</mark>')
        self.check('[नई] [द]ि[ल]्[ल]ी', '<mark>नई</mark> <mark>दिल्ली</mark>')
        self.check('[ལ]ྷ་[ས]', '<mark>ལྷ</mark>་<mark>ས</mark>')
        self.check('[ת]ֵּ[ל] [א]ָ[ב]ִ[יב]', '<mark>תֵּל</mark> <mark>אָבִיב</mark>')

    def test_conjunct_from_either_side(self):
        for cluster in ('क्षि', 'ক্ক', 'ક્ક', 'ਕ੍ਕ', 'କ୍କ', 'க்க', 'క్క', 'ಕ್ಕ', 'ക്ക',
                        'ක්ක', 'ភ្នំ', 'က္က', 'क्\u200dष'):
            with self.subTest(cluster=cluster):
                expected = f'x<mark>{cluster}</mark>y'
                self.check(f'x[{cluster[0]}]{cluster[1:]}y', expected)
                self.check(f'x{cluster[:-1]}[{cluster[-1]}]y', expected)
        self.check('[क]्\u200cष', '<mark>क्\u200c</mark>ष')
        self.check('ရ[န]်ကုန်', 'ရ<mark>န်</mark>ကုန်')

    def test_partial_and_overlapping_clusters(self):
        self.check('a[e]\u0301[\u0323]z', 'a<mark>e\u0301\u0323</mark>z')
        self.check('a[\u20dd]b', '<mark>a\u20dd</mark>b')
        self.check('[น]้ำ', '<mark>น้ำ</mark>')
        self.check('[ນ]້ຳ', '<mark>ນ້ຳ</mark>')
        self.check('\u1109[\u1165]\u110b\u116e\u11af', '<mark>\u1109\u1165</mark>\u110b\u116e\u11af')
        self.check('\u1109\u1165\u110b[\u116e]\u11af', '\u1109\u1165<mark>\u110b\u116e\u11af</mark>')
        self.check('[가]\u11a8나', '<mark>가\u11a8</mark>나')
        self.check('🇮[🇳]🇧🇩', '<mark>🇮🇳</mark>🇧🇩')
        self.check('[✈]\ufe0f 👩🏾\u200d[🔬]!', '<mark>✈️</mark> <mark>👩🏾\u200d🔬</mark>!')
        self.check('[🙂]\u200d↔️!', '<mark>🙂\u200d↔️</mark>!')
        self.check('[a]\u200db', '<mark>a\u200d</mark>b')

    def test_ascii_and_spaces(self):
        self.check('  [first aid],\r\n[ice]-[cold]!\t ', ' <mark>first aid</mark>, <mark>ice</mark>-<mark>cold</mark>! ')
        self.check('[red][wood] tree', '<mark>redwood</mark> tree')
        self.check('plain   text', 'plain text')
        self.assertEqual(server.clean_snip(None), '')

    def test_escaped_inside_and_out(self):
        source = """<script>&"test"</script>'"""
        escaped = '&lt;script&gt;&amp;&quot;test&quot;&lt;/script&gt;&#x27;'
        self.check(f'{source} [{source}]', f'{escaped} <mark>{escaped}</mark>')
        self.check('<mark>[&amp;]</mark>', '&lt;mark&gt;<mark>&amp;amp;</mark>&lt;/mark&gt;')

    def test_unbalanced_nested_and_empty(self):
        self.check(']abc[def', 'abcdef')
        self.check('[]a []  b[]', 'a b')
        self.check('[[a]b]c[]]', '<mark>ab</mark>c')
        self.check('[a]b[c', '<mark>a</mark>bc')


class SavedPageSearch(unittest.TestCase):
    def get(self, path):
        # Run the real HTTP handler over in-memory streams without opening a listening socket.
        request, response = Mock(), io.BytesIO()
        request.makefile.return_value = io.BytesIO(f'GET {path} HTTP/1.0\r\n\r\n'.encode('ascii'))
        request.sendall.side_effect = response.write
        server.Handler(request, ('127.0.0.1', 0), None)
        head, body = response.getvalue().split(b'\r\n\r\n', 1)
        self.assertIn(b' 200 ', head)
        return json.loads(body)

    def test_reader_and_search_round_trip(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (root / 'manifests').mkdir()
        (root / 'pages').mkdir()
        text = """नई दिल्ली & <script>"test"</script> 'A'"""
        (root / 'pages/a.html').write_text(f'<p>{html.escape(text)}</p>', encoding='utf-8')
        (root / 'pages/b.txt').write_text(text, encoding='utf-8')
        records = [{'id': 'a', 'path': 'pages/a.html', 'title': 'Saved page'},
                   {'id': 'b', 'path': 'pages/b.txt', 'title': 'Text file'}]
        (root / 'manifests/sample.json').write_text(json.dumps(records), encoding='utf-8')
        self.enterContext(patch.object(server.library, 'ROOT', root))
        self.enterContext(patch.object(server.library, 'DB', root / 'search.sqlite'))
        self.enterContext(patch.object(server, 'LIB', root))
        self.enterContext(patch.dict(server._cat, mtime=None))
        server.find.cache_clear()
        self.addCleanup(server.find.cache_clear)
        with redirect_stdout(io.StringIO()):
            server.library.build()

        self.assertEqual(self.get('/api/page/a/1')['text'].strip(), text)
        expected = '<mark>नई</mark> <mark>दिल्ली</mark> &amp; &lt;script&gt;&quot;test&quot;&lt;/script&gt; &#x27;A&#x27;'
        for kind, ids in [('read', {'a'}), ('all', {'a', 'b'})]:
            results = self.get('/api/find?' + urlencode({'kind': kind, 'q': 'नई दिल्ली'}))['results']
            self.assertEqual({r['id'] for r in results}, ids)
            for r in results:
                self.assertEqual(r['hits'][0]['snippet'].strip(), expected)


if __name__ == '__main__':
    unittest.main()
