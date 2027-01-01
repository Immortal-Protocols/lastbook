"""The guide's prefix pairs (#333) must all be in the reviewed list: a guide change that adds a new one (gas|gash)
fails here until someone reviews it with review.html.

Run: python -m unittest tools/compound_pairs/test_compound_pairs.py   (from the repo root)
The parity test needs Node on PATH; it is skipped without it."""
import contextlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unicodedata
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import check  # noqa: E402

TOPICS = check.ROOT / 'content' / 'topics'
NODE = shutil.which('node')


def run(tmp, *args):
    """check.main with pending.json and review.html written into tmp; (exit code, output, pending doc)."""
    out = io.StringIO()
    pending = Path(tmp) / 'pending.json'
    with contextlib.redirect_stdout(out):
        code = check.main(['--pending', str(pending), '--page', str(Path(tmp) / 'review.html'), *args])
    doc = json.loads(pending.read_text(encoding='utf-8')) if pending.exists() else None
    return code, out.getvalue(), doc


class ReviewedListIsCurrent(unittest.TestCase):
    def test_no_new_or_moved_pairs(self):
        """content/topics in this checkout against the committed compounds.en.json: no pair to review, and the
        hash agrees with the diff."""
        with tempfile.TemporaryDirectory() as tmp:
            code, out, doc = run(tmp, '--topics-dir', str(TOPICS))
        todo = [f'{p["bucket"]} {p["key"]}  in {", ".join(p["in"])}' for p in doc['pairs']
                if p['bucket'] in ('new', 'moved')]
        self.assertFalse(todo, '\nGuide prefix pairs not in tools/compound_pairs/compounds.en.json; run check.py and '
                               'review them in review.html (see tools/compound_pairs/README.md):\n  ' +
                               '\n  '.join(todo))
        self.assertNotIn('DISAGREE', out, out)
        self.assertEqual(code, 0, out)

    def test_reviewed_file_matches_generator(self):
        reviewed = json.loads((HERE / 'compounds.en.json').read_text(encoding='utf-8'))
        self.assertEqual(reviewed['generator'], check.GENERATOR,
                         'GENERATOR changed: rerun check.py and review what moved')

    def test_all_reviewed(self):
        reviewed = json.loads((HERE / 'compounds.en.json').read_text(encoding='utf-8'))
        left = [k for k, v in reviewed['pairs'].items() if v['decision'] not in check.DECIDED]
        if left:
            self.skipTest(f'{len(left)} of {len(reviewed["pairs"])} pairs still "pending" review')


class Generator(unittest.TestCase):
    def topics(self, tmp, keywords, label='Gas leak'):
        d = Path(tmp) / 'topics'
        d.mkdir(exist_ok=True)
        (d / 't.json').write_text(json.dumps({'id': 't', 'title': 'Test', 'keywords': keywords,
                                              'choices': [{'id': 'c', 'label': label, 'href': 'gasworks'}]}),
                                  encoding='utf-8')
        return d

    def test_new_trap_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = self.topics(tmp, ['burns', 'burning'])
            reviewed = Path(tmp) / 'compounds.en.json'
            self.assertEqual(run(tmp, '--topics-dir', str(d), '--reviewed', str(reviewed), '--seed')[0], 0)
            # Only endings so far: no pairs; hash and diff both say nothing changed.
            self.assertEqual(json.loads(reviewed.read_text(encoding='utf-8'))['pairs'], {})
            code, out, doc = run(tmp, '--topics-dir', str(d), '--reviewed', str(reviewed))
            self.assertEqual(code, 0, out)
            self.assertIn('hash changed: no', out)
            self.assertEqual(doc['pairs'], [])

            self.topics(tmp, ['burns', 'gash'])
            code, out, doc = run(tmp, '--topics-dir', str(d), '--reviewed', str(reviewed))
            self.assertEqual(code, 1, out)
            self.assertIn('hash changed: yes', out)
            self.assertEqual([(p['key'], p['bucket'], p['in']) for p in doc['pairs']], [('gas|gash', 'new', ['t'])])
            self.assertIn('gas|gash', out)
            # The page is written every run, with the pending pair in it.
            page = (Path(tmp) / 'review.html').read_text(encoding='utf-8')
            self.assertIn('"gas|gash"', page)
            self.assertNotIn(check.DATA_SLOT, page)

    def test_moved_and_gone(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = self.topics(tmp, ['ash', 'ashfall'])
            reviewed = Path(tmp) / 'r.json'
            reviewed.write_text(json.dumps({'generator': check.GENERATOR, 'vocab_sha256': 'x', 'pairs': {
                'ash|ashfall': {'decision': 'same', 'in': ['other']},
                'war|warm': {'decision': 'coincidence', 'in': ['t']}}}), encoding='utf-8')
            code, out, doc = run(tmp, '--topics-dir', str(d), '--reviewed', str(reviewed))
            self.assertEqual(code, 1, out)
            self.assertEqual(doc['gone'], ['war|warm'])
            [p] = doc['pairs']
            self.assertEqual((p['key'], p['bucket'], p['old_decision'], p['old_in'], p['in']),
                             ('ash|ashfall', 'moved', 'same', ['other'], ['t']))

    def test_hash_and_diff_disagree(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = self.topics(tmp, ['ash', 'ashfall'])
            reviewed = Path(tmp) / 'r.json'
            run(tmp, '--topics-dir', str(d), '--reviewed', str(reviewed), '--seed')
            # A new word that makes no pair: the hash changes, the diff doesn't.
            self.topics(tmp, ['ash', 'ashfall', 'lahar'])
            code, out, _ = run(tmp, '--topics-dir', str(d), '--reviewed', str(reviewed))
            self.assertEqual(code, 2, out)
            self.assertIn('DISAGREE: the hash changed', out)
            # --stamp records it; then both agree again.
            self.assertEqual(run(tmp, '--topics-dir', str(d), '--reviewed', str(reviewed), '--stamp')[0], 0)
            code, out, _ = run(tmp, '--topics-dir', str(d), '--reviewed', str(reviewed))
            self.assertEqual(code, 0, out)

            # The long word moves to a choice: same vocabulary, so the hash stays, but the pair moved.
            self.topics(tmp, ['ash', 'lahar'], label='Gas leak ashfall')
            code, out, doc = run(tmp, '--topics-dir', str(d), '--reviewed', str(reviewed))
            self.assertEqual(code, 2, out)
            self.assertIn('hash changed: no', out)
            self.assertIn('DISAGREE: the hash is the same', out)
            self.assertEqual([(p['key'], p['bucket']) for p in doc['pairs']], [('ash|ashfall', 'moved')])
            # --stamp won't paper over a moved pair.
            with self.assertRaises(SystemExit):
                run(tmp, '--topics-dir', str(d), '--reviewed', str(reviewed), '--stamp')

    def test_web_addresses_are_not_words(self):
        """"Ready.gov" and "Weld.com" are names, not the words gov and com (com|community was a pair)."""
        self.assertEqual(check.words_of('See Ready.gov or Weld.com, then https://www.redcross.org/first-aid.'),
                         ['see', 'ready', 'or', 'weld', 'then', 'redcross', 'first', 'aid'])
        self.assertEqual(check.words_of('shop.co.uk and site.com.au'), ['shop', 'and', 'site'])
        # Not addresses: abbreviations, numbers, words that only start like an ending.
        self.assertEqual(check.words_of('e.g. the U.S. guide, version 1.1.19, Mr.Comfort'),
                         ['e', 'g', 'the', 'u', 's', 'guide', 'version', '1', '1', '19', 'mr', 'comfort'])
        words = check.index([('t.json', {'id': 't', 'title': 'Weld.com and Ready.gov',
                                         'keywords': ['community', 'government', 'ready']})])
        self.assertNotIn('com', words)
        self.assertEqual(check.pairs(words), {})
        self.assertEqual(words['weld']['example'], 'Weld.com and Ready.gov')

    def test_examples_prefer_real_sentences(self):
        """A word's example is a prose sentence of reasonable length when there is one, not the first fragment."""
        topic = {'id': 't', 'title': 'Text over radio', 'keywords': ['heat stroke', 'sunstroke', 'overheated', 'rash'],
                 'choices': [{'id': 'c', 'label': 'Mesh: text over LoRa',
                              'read': [{'note': 'Short. A compass points north and the difference changes over time '
                                                'in most places.'}]}]}
        words = check.index([('t.json', topic)])
        self.assertEqual(words['over']['example'],
                         'A compass points north and the difference changes over time in most places.')
        self.assertEqual(words['overheated']['example'], 'keywords: heat stroke, sunstroke, overheated, rash')
        self.assertEqual(words['over']['in'], {'t', 't/c'})

    def test_skips_ids_and_links(self):
        words = check.index([('t.json', {'id': 'gasworks', 'icon': 'gashicon',
                                         'choices': [{'id': 'c', 'label': 'gas', 'href': 'gash'}]})])
        self.assertEqual(sorted(words), ['gas'])

    def test_endings_and_forms(self):
        words = {w: {'in': {'t'}, 'example': w} for w in
                 ['burn', 'burns', 'stop', 'stopped', 'electric', 'electricity', 'war', 'warm', 'ash', 'ashfall',
                  'fall']}
        found = check.pairs(words)
        self.assertEqual(sorted(found), ['ash|ashfall', 'war|warm'])
        self.assertTrue(found['ash|ashfall']['split'])
        self.assertFalse(found['war|warm']['split'])


class BuiltFrom(unittest.TestCase):
    """The page and the exported file say which Lastbook the list was built from."""
    args = staticmethod(lambda d=None, ref='HEAD': type('A', (), {'topics_dir': d, 'ref': ref})())

    def git(self, *a):
        return subprocess.run(['git', '-C', str(check.ROOT), *a], capture_output=True, text=True,
                              encoding='utf-8').stdout.strip()

    def test_from_a_ref(self):
        b = check.built_from(self.args(ref='HEAD'))
        if not b['commit']:
            self.skipTest('no git history here')
        self.assertEqual(b['commit'], self.git('rev-parse', 'HEAD'))
        text = (check.ROOT / check.VERSION_FILE).read_text(encoding='utf-8')
        self.assertEqual(b['version'], check.VERSION_LINE.search(text).group(1))
        self.assertRegex(b['version'], r'^\d+\.\d+\.\d+')
        self.assertIn(b['commit'][:12], check.built_label(b))
        self.assertIn('Lastbook ' + b['version'], check.built_label(b))

    def test_from_the_repo_folder(self):
        b = check.built_from(self.args(str(TOPICS)))
        if not b['commit']:
            self.skipTest('no git history here')
        self.assertEqual(b['commit'], self.git('rev-parse', 'HEAD'))
        self.assertEqual(b['dirty'], bool(self.git('status', '--porcelain', '--', 'content/topics')))

    def test_from_elsewhere_or_unknown_ref(self):
        with tempfile.TemporaryDirectory() as tmp:
            b = check.built_from(self.args(tmp))
        self.assertEqual(b, {'version': None, 'describe': None, 'commit': None, 'dirty': False})
        self.assertIn('unknown', check.built_label(b))
        b = check.built_from(self.args(ref='no-such-ref-xyz'))
        self.assertIsNone(b['commit'])

    def test_written_to_seed_pending_and_page(self):
        with tempfile.TemporaryDirectory() as tmp:
            reviewed = Path(tmp) / 'r.json'
            run(tmp, '--topics-dir', str(TOPICS), '--reviewed', str(reviewed), '--seed')
            seed = json.loads(reviewed.read_text(encoding='utf-8'))
            _, out, doc = run(tmp, '--topics-dir', str(TOPICS), '--reviewed', str(reviewed))
            page = (Path(tmp) / 'review.html').read_text(encoding='utf-8')
        self.assertEqual(list(seed)[:4], ['generator', 'locale', 'vocab_sha256', 'built_from'])
        self.assertEqual(seed['built_from'], doc['built_from'])
        self.assertIn('built from: ' + check.built_label(doc['built_from']), out)
        self.assertIn('"built_from": ' + json.dumps(doc['built_from']), page)


class SameOnEverySystem(unittest.TestCase):
    """Windows, macOS and Linux must give the same pairs, examples and bytes: file order, file names, line ends,
    paths and console encodings differ between them."""

    def write(self, d, name, data, bom=False):
        raw = json.dumps(data, ensure_ascii=False).encode('utf-8')
        (Path(d) / name).write_bytes((b'\xef\xbb\xbf' if bom else b'') + raw)

    def test_tool_files_are_not_ignored(self):
        # Copying these tools into another branch and running "git add" must take every file check.py needs.
        # (An earlier "review*.html" pattern also matched review_template.html and silently left it out.)
        if not shutil.which('git'):
            self.skipTest('git not installed')
        names = [p.name for p in check.HERE.iterdir() if p.is_file() and p.suffix in ('.py', '.html', '.md')
                 and p.name not in ('review.html', 'review-recheck.html')]
        self.assertIn('review_template.html', names)
        r = subprocess.run(['git', 'check-ignore', '--no-index', *names], cwd=check.HERE,
                           capture_output=True, text=True, encoding='utf-8')
        self.assertEqual(r.stdout.split(), [], 'ignored by .gitignore')

    def test_file_order_is_code_points(self):
        # Path ordering ignores case on Windows only; file_key doesn't. "B" < "a" in code points everywhere, so the
        # example comes from B.json. Upper-case .JSON counts too.
        with tempfile.TemporaryDirectory() as tmp:
            self.write(tmp, 'a.json', {'id': 'a', 'title': 'From a: ashfall'})
            self.write(tmp, 'B.json', {'id': 'b', 'title': 'From B: ashfall'})
            self.write(tmp, 'c.JSON', {'id': 'c', 'title': 'ash'})
            (Path(tmp) / 'notes.txt').write_text('ashtray', encoding='utf-8')
            topics = check.load_topics(topics_dir=tmp)
            self.assertEqual([n for n, _ in topics], ['B.json', 'a.json', 'c.JSON'])
            found = check.pairs(check.index(topics))
            self.assertEqual(list(found), ['ash|ashfall'])
            self.assertEqual(found['ash|ashfall']['example'], 'From B: ashfall')
            self.assertEqual(found['ash|ashfall']['in'], ['a', 'b'])

    def test_unicode_file_names_and_bom(self):
        # macOS stores and returns file names decomposed (NFD); a name read back must still sort and print as NFC.
        nfd = unicodedata.normalize('NFD', 'educación.json')
        with tempfile.TemporaryDirectory() as tmp:
            self.write(tmp, nfd, {'id': 'edu', 'title': 'Straße, Straßenbahn'}, bom=True)
            [(name, data)] = check.load_topics(topics_dir=tmp)
            self.assertEqual(name, unicodedata.normalize('NFC', 'educación.json'))
            self.assertEqual(data['id'], 'edu')
            self.assertIn('straße|straßenbahn', check.pairs(check.index([(name, data)])))

    def test_git_and_folder_agree(self):
        # Reading through git (forward-slash paths, -z listing) gives what reading the folder gives.
        dirty = subprocess.run(['git', '-C', str(check.ROOT), 'status', '--porcelain', '--', 'content/topics'],
                               capture_output=True, text=True, encoding='utf-8')
        if dirty.returncode or dirty.stdout.strip():
            self.skipTest('content/topics differs from HEAD (or no git)')
        from_git = check.index(check.load_topics('HEAD'))
        from_dir = check.index(check.load_topics(topics_dir=TOPICS))
        self.assertEqual(check.vocab_sha(from_git), check.vocab_sha(from_dir))
        self.assertEqual(check.pairs(from_git), check.pairs(from_dir))

    def test_source_is_never_a_local_path(self):
        args = lambda d: type('A', (), {'topics_dir': d, 'ref': 'origin/main'})()  # noqa: E731
        self.assertEqual(check.source_name(args(None)), 'origin/main')
        self.assertEqual(check.source_name(args(str(TOPICS))), 'content/topics')
        cwd = os.getcwd()
        try:
            os.chdir(check.ROOT / 'content')
            self.assertEqual(check.source_name(args('topics')), 'content/topics')
            self.assertEqual(check.source_name(args('topics' + os.sep)), 'content/topics')
        finally:
            os.chdir(cwd)
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp) / 'otra carpeta ñ'
            d.mkdir()
            self.assertEqual(check.source_name(args(str(d))), 'otra carpeta ñ')

    def test_outputs_are_lf_whatever_the_checkout(self):
        # core.autocrlf can check the template out with CRLF; the page, pending.json and the reviewed file are LF.
        lf = (HERE / 'review_template.html').read_text(encoding='utf-8')
        doc = {'generator': 1, 'locale': 'en', 'pairs': []}
        with tempfile.TemporaryDirectory() as tmp:
            crlf_t = Path(tmp) / 'crlf.html'
            crlf_t.write_bytes(lf.replace('\n', '\r\n').encode('utf-8'))
            lf_t = Path(tmp) / 'lf.html'
            lf_t.write_bytes(lf.encode('utf-8'))
            a, b = Path(tmp) / 'a.html', Path(tmp) / 'b.html'
            check.write_page(a, doc, doc, 'compounds.en.json', crlf_t)
            check.write_page(b, doc, doc, 'compounds.en.json', lf_t)
            self.assertNotIn(b'\r', a.read_bytes())
            self.assertEqual(a.read_bytes(), b.read_bytes())
            j = Path(tmp) / 'x.json'
            check.write_json(j, {'k': 'línea\nnueva'})
            self.assertNotIn(b'\r', j.read_bytes())

    def test_guide_text_cannot_break_the_page(self):
        doc = {'pairs': [{'key': 'scr|script', 'example': '</script><script>alert(1)</script>'}]}
        with tempfile.TemporaryDirectory() as tmp:
            page = Path(tmp) / 'p.html'
            check.write_page(page, {}, doc, 'compounds.en.json')
            html = page.read_text(encoding='utf-8')
        self.assertNotIn('<script>alert', html)
        self.assertEqual(html.count('</script>'), 1)

    def test_cli_from_elsewhere_with_a_plain_console(self):
        """The script as a command: run from a folder outside the repo whose path has spaces and non-ASCII
        letters, no UTF-8 mode and an ASCII-only console. It must not crash on "straße|straßenbahn"."""
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp) / 'carpeta con espacios ñ'
            topics = base / 'topics'
            topics.mkdir(parents=True)
            self.write(topics, 't.json', {'id': 't', 'title': 'Straße, Straßenbahn'})
            env = dict(os.environ, PYTHONUTF8='0', PYTHONIOENCODING='ascii', LC_ALL='C', LANG='C')
            res = subprocess.run([sys.executable, str(HERE / 'check.py'), '--topics-dir', 'topics',
                                  '--reviewed', 'compounds.es.json', '--locale', 'es'],
                                 cwd=base, env=env, capture_output=True)
            out = res.stdout.decode('ascii') + res.stderr.decode('ascii')
            self.assertEqual(res.returncode, 1, out)
            self.assertNotIn('Traceback', out)
            self.assertIn('stra\\xdfe|stra\\xdfenbahn', out)
            pending = json.loads((base / 'pending.json').read_bytes().decode('utf-8'))
            self.assertEqual(pending['source'], 'topics')
            self.assertEqual([p['key'] for p in pending['pairs']], ['straße|straßenbahn'])
            self.assertTrue((base / 'review.html').is_file())


class LlmTools(unittest.TestCase):
    """llm_input.py output must survive Windows PowerShell 5.1, which pipes text to programs as ASCII; compare.py
    must read answers however they were saved."""

    @classmethod
    def setUpClass(cls):
        import llm_input
        import compare
        cls.llm_input, cls.compare = llm_input, compare

    def test_input_is_ascii(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / 'in.txt'
            with contextlib.redirect_stdout(io.StringIO()):
                self.llm_input.main(['--topics-dir', str(TOPICS), '--out', str(out)])
            raw = out.read_bytes()
        self.assertTrue(raw.isascii())
        # Pair lines only: the prompt's own "SHORT|LONG -- long: …" format line is upper case.
        body = [l for l in raw.decode('ascii').splitlines() if re.match(r'[a-z0-9]+\|[a-z0-9]+ -- long: ', l)]
        self.assertEqual(len(body), len(check.pairs(check.index(check.load_topics(topics_dir=TOPICS)))))
        self.assertNotRegex(raw.decode('ascii'), r'\w\?\w')   # no character turned into "?" inside a word

    def test_to_ascii(self):
        a = self.llm_input.to_ascii
        self.assertEqual(a('keywords: … sunstroke — 38 °C, café “ok” → next'),
                         'keywords: ... sunstroke  -  38  degC, cafe "ok" -> next')
        self.assertTrue(a('Straße 東京 ½').isascii())

    def test_non_ascii_key_stops(self):
        with self.assertRaises(SystemExit):
            self.llm_input.lines({'año|añojo': {'example': 'x', 'example_short': 'y'}})

    def test_compare_reads_any_encoding(self):
        answer = '```json\n{"key": "war|warm", "decision": "coincidence"}\n{"key": "ash|ashfall", "decision": "same"}\n```\n'
        want = {'war|warm': 'coincidence', 'ash|ashfall': 'same'}
        with tempfile.TemporaryDirectory() as tmp:
            for name, raw in [('utf16bom', answer.encode('utf-16')), ('utf16le', answer.encode('utf-16-le')),
                              ('utf8bom', b'\xef\xbb\xbf' + answer.encode('utf-8')),
                              ('crlf', answer.replace('\n', '\r\n').encode('utf-8')),
                              ('cp1252', (answer + '— done\n').encode('cp1252'))]:
                p = Path(tmp) / name
                p.write_bytes(raw)
                self.assertEqual(self.compare.load(p), want, name)

    def test_compare_reads_any_layout(self):
        """LLMs lay their JSON out every which way; all of these are the same two answers."""
        want = {'war|warm': 'coincidence', 'ash|ashfall': 'same'}
        layouts = {
            'lines': '{"key": "war|warm", "decision": "coincidence"}\n{"key": "ash|ashfall", "decision": "same"}\n',
            'pretty': '{\n  "key": "war|warm",\n  "decision": "coincidence"\n}\n{\n  "key": "ash|ashfall",\n'
                      '  "decision": "same"\n}\n',
            'list': '[\n {"key": "war|warm", "decision": "coincidence"},\n {"key": "ash|ashfall", "decision": "same"}\n]',
            'commas': '{"key":"war|warm","decision":"coincidence"},{"key":"ash|ashfall","decision":"Same"}',
            'chatter': 'Here are my answers {for you}:\n```json\n{\n "key": "war|warm",\n "decision": "coincidence"\n}'
                       '\n```\nand {\n "key": "ash|ashfall", "decision": "same" }\nHope this helps!',
        }
        with tempfile.TemporaryDirectory() as tmp:
            for name, text in layouts.items():
                p = Path(tmp) / name
                p.write_bytes(text.encode('utf-16') if name == 'pretty' else text.encode('utf-8'))
                with contextlib.redirect_stderr(io.StringIO()):
                    self.assertEqual(self.compare.load(p), want, name)

    @unittest.skipUnless(shutil.which('powershell'), 'Windows PowerShell only')
    def test_survives_windows_powershell_pipe(self):
        """Get-Content -Raw file | program: what the program reads is what the file holds."""
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / 'in.txt'
            with contextlib.redirect_stdout(io.StringIO()):
                self.llm_input.main(['--topics-dir', str(TOPICS), '--out', str(src), '--chunk', '60'])
            chunk = Path(tmp) / 'in.01.txt'
            got = Path(tmp) / 'got.txt'
            reader = f"import sys; open(r'{got}', 'wb').write(sys.stdin.buffer.read())"
            cmd = f"Get-Content -Raw -LiteralPath '{chunk}' | & '{sys.executable}' -c \"{reader}\""
            subprocess.run(['powershell', '-NoProfile', '-NonInteractive', '-Command', cmd], check=True,
                           capture_output=True)
            sent = chunk.read_bytes().decode('ascii').split()
            self.assertEqual(got.read_bytes().decode('ascii').split(), sent)


@unittest.skipUnless(NODE, 'needs Node on PATH')
class SameWordsAsWordsJs(unittest.TestCase):
    def test_split_words_matches(self):
        """check.split_words gives what web/words.js splitWords gives, on every string of the guide."""
        strings = [s for _, _, s in check.texts(check.load_topics(topics_dir=TOPICS))]
        strings += ['İstanbul café ﬁre', 'water\'s first_aid e.coli', 'naïve ÉCOLE Straße']
        js = check.ROOT / 'web' / 'words.js'
        prog = ("const fs=require('fs');new Function(fs.readFileSync(process.argv[1],'utf8'))();"
                "const W=globalThis.SearchWords;"
                "const input=JSON.parse(fs.readFileSync(0,'utf8'));"
                "process.stdout.write(JSON.stringify(input.map(s=>W.splitWords(s))));")
        res = subprocess.run([NODE, '-e', prog, str(js)], input=json.dumps(strings), capture_output=True,
                             text=True, encoding='utf-8', check=True)
        want = json.loads(res.stdout)
        diff = [(s, w, check.split_words(s)) for s, w in zip(strings, want) if w != check.split_words(s)]
        self.assertFalse(diff[:10], f'{len(diff)} strings split differently')

    def test_export_layout_matches(self):
        """review.html writes JSON.stringify(doc, null, 1) + LF; the committed file must be in that same layout, so
        a review round trip diffs only the decisions. Line ends are compared as LF: core.autocrlf may check out CRLF."""
        path = HERE / 'compounds.en.json'
        prog = ("const fs=require('fs');const f=fs.readFileSync(process.argv[1],'utf8').replace(/\\r\\n/g,'\\n');"
                "const d=JSON.parse(f),pairs={};for(const k of Object.keys(d.pairs).sort())pairs[k]=d.pairs[k];"
                "d.pairs=pairs;"   # sorted as the page's merged() sorts them
                "process.stdout.write(JSON.stringify(JSON.stringify(d,null,1)+'\\n'===f));")
        res = subprocess.run([NODE, '-e', prog, str(path)], capture_output=True, text=True, encoding='utf-8',
                             check=True)
        self.assertEqual(res.stdout, 'true')


if __name__ == '__main__':
    unittest.main()
