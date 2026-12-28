#!/usr/bin/env python3
"""Library-only (no-AI) Chat fallback: verbatim excerpt selection with qualifying conditions and visible omission markers,
original step-number preservation, clear/ambiguous/no-match guide classification with reachable curator warnings, strict
library file-access boundary enforcement, malformed `about` validation, and AI-vs-library provenance in Copy/Save/Export.

  PYTHONDONTWRITEBYTECODE=1 <venv python> -B -m unittest app.tests.test_direct_chat [-v]

Uses the made-up library in derived/app-build/testdata (no model) plus isolated temporary libraries. Never packaged."""
import json, os, shutil, sqlite3, subprocess, sys, tempfile, threading, unittest
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'app'), str(HERE)]
import fixture  # noqa: E402
DATA = fixture.ensure()
os.environ['LASTBOOK_DATA'] = str(DATA)
os.environ['SURVIVAL_MODEL_BASE'] = 'http://127.0.0.1:9'
os.environ['SURVIVAL_DISABLE_INDEX_WATCH'] = '1'
sys.modules['onnxruntime'] = None

import server, assistant  # noqa: E402
import bridge as B  # noqa: E402

server.init(no_index=True)
NODE = shutil.which('node')

RUN_UI = r"""
const fs = require('fs');
const chat = fs.readFileSync(process.argv[1], 'utf8'), app = fs.readFileSync(process.argv[2], 'utf8');
const line = re => app.split('\n').find(l => re.test(l));
const i = chat.indexOf('function srcHref('), j = chat.indexOf('\n  function history_(');
let capturedBlob = '', savedItem = null;
const helpers = [
  line(/^const esc\s*=/),
  line(/^const fileUrl\s*=/),
  'const ico = n => "<svg>" + n + "</svg>";',
  'const tcStyle = () => "";',
  'const here = () => "#/ask";',
  'const clock = s => String(s);',
  'const location = { origin: "https://lastbook.invalid" };',
  'const toast = () => {};',
  'const toggleSave = item => { savedItem = item };',
  'const URL = { createObjectURL: b => { capturedBlob = b.parts.join(""); return "blob:test" }, revokeObjectURL() {} };',
  'class FakeBlob { constructor(parts) { this.parts = parts } }',
  'const Blob = FakeBlob;',
  'const document = { createElement: () => ({ click() {}, remove() {} }), body: { append() {} } };',
  'let cur = { id: "c1", title: "Water chat", messages: [{ role: "user", content: "How to boil?" }, {}] };',
  'const $$ = () => [];',
  'const $ = () => null;',
  'const persist = () => {};',
].join('\n');
const fn = new Function(
  helpers + '\n' + chat.slice(i, j) +
  '\nreturn { hlText, excerptHtml, directHtml, plain, exportChat, getExport: () => capturedBlob };'
)();
const p = JSON.parse(process.argv[3]);
const exportsOut = {};
for (const [k, chatObj] of Object.entries(p.chats || {})) {
  fn.exportChat(chatObj);
  exportsOut[k] = fn.getExport();
}
process.stdout.write(JSON.stringify({
  hl: fn.hlText(p.raw || '', p.terms || []),
  exHtml: fn.excerptHtml(p.steps || '', p.terms || []),
  directHtml: fn.directHtml({ direct: p.direct, serverNote: p.serverNote }, 1),
  plainDirect: p.direct ? fn.plain({ direct: p.direct }) : '',
  plainAi: p.ai ? fn.plain(p.ai) : '',
  exports: exportsOut,
}));
"""


class ExcerptSafetyTests(unittest.TestCase):
    def test_qualifying_condition_is_kept_and_omissions_are_marked(self):
        raw = (
            "14\n"
            "Chapter 2: Camp Setup and Storage\n\n"
            "General background on camp layout and jerrycan cleaning before transport.\n\n"
            "1. Strain cloudy water through a clean cloth.\n"
            "2. Bring water to a rolling boil for 1 minute.\n"
            "3. Let it cool naturally in a covered clean container.\n"
            "If you are above 2,000 meters (6,562 feet), boil for 3 minutes instead. "
            "Do not drink water with a fuel or chemical odor; boiling will not make it safe.\n\n"
            "Record daily supply stock levels in the camp ledger at the end of every shift."
        )
        ex = assistant._select_excerpt(raw, ['boil', 'water'], ['purify', 'disinfect'], max_chars=420)
        self.assertIsNotNone(ex)
        txt = ex['text']
        # The qualifying altitude & chemical warning right after the steps must not be silently dropped.
        self.assertIn('1. Strain cloudy water', txt)
        self.assertIn('2. Bring water to a rolling boil for 1 minute.', txt)
        self.assertIn('above 2,000 meters', txt)
        self.assertIn('boiling will not make it safe', txt)
        # Earlier and later text on the page were omitted, so both ends must carry visible omission markers.
        self.assertTrue(ex['omitted_before'])
        self.assertTrue(ex['omitted_after'])
        self.assertTrue(txt.startswith('… '))
        self.assertTrue(txt.endswith(' …'))

    def test_preceding_condition_and_original_step_numbers_are_preserved(self):
        raw = (
            "General wound care overview for remote clinics.\n\n"
            "Only use this tourniquet procedure if direct pressure fails to stop life-threatening limb bleeding:\n"
            "3. Place the band 5 to 8 cm above the wound, never directly over a joint.\n"
            "4. Tighten until bright red bleeding stops, then write down the exact time applied.\n\n"
            "Keep the person warm while arranging urgent transport."
        )
        ex = assistant._select_excerpt(raw, ['tourniquet', 'tighten'], ['bleeding'], max_chars=520)
        self.assertIsNotNone(ex)
        txt = ex['text']
        self.assertIn('Only use this tourniquet procedure if direct pressure fails', txt)
        self.assertIn('3. Place the band', txt)
        self.assertIn('4. Tighten until bright red bleeding stops', txt)
        self.assertNotIn('\n1. Place', txt)
        self.assertTrue(txt.startswith('… '))
        self.assertTrue(txt.endswith(' …'))

    def test_clipped_long_sentence_always_carries_omission_markers(self):
        long_sentence = (
            "Introductory paragraph before the long sentence.\n\n"
            + " ".join(
                ["Always check the label of unscented household bleach carefully before disinfecting drinking water"]
                + ["because scented or laundry additives can poison the household"] * 14
            )
            + ".\n\nClosing paragraph at the bottom of the page."
        )
        ex = assistant._select_excerpt(long_sentence, ['bleach', 'disinfecting'], [], max_chars=260)
        self.assertIsNotNone(ex)
        self.assertTrue(ex['omitted_before'])
        self.assertTrue(ex['omitted_after'])
        self.assertTrue(ex['text'].startswith('… '))
        self.assertTrue(ex['text'].endswith(' …'))
        self.assertLessEqual(len(ex['text']), 290)

    def test_wrapped_numbered_step_keeps_qualifying_continuation_together(self):
        raw = (
            "1. Wash your hands with soap and clean water before handling storage vessels.\n"
            "2. Bring strained water to a rolling boil for 1 full minute, or\n"
            "   boil for 3 full minutes at elevations above 2,000 meters\n"
            "   (6,562 feet), unless fuel or chemical contamination is suspected.\n"
            "3. Let cooled water stand in a covered container,\n\n"
            "   pouring between two clean pots if needed to improve flat taste.\n"
            "4. Clean the ladle before each use.\n"
            "5. Label the container with the date treated."
        )
        units, _, _ = assistant._page_units(raw)
        step2 = next(u for u in units if u.startswith('2.'))
        self.assertIn('above 2,000 meters (6,562 feet), unless fuel or chemical contamination is suspected.', step2)
        ex = assistant._select_excerpt(raw, ['rolling', 'boil'], ['water'], max_chars=260)
        self.assertIsNotNone(ex)
        # Wrapped continuation lines of step 2 stay intact; surrounding steps outside budget trigger needs_full_page.
        self.assertIn('2. Bring strained water to a rolling boil for 1 full minute, or boil for 3 full minutes', ex['text'])
        self.assertIn('unless fuel or chemical contamination is suspected.', ex['text'])
        self.assertTrue(ex['needs_full_page'])
        self.assertTrue(ex['omitted_before'])
        self.assertTrue(ex['omitted_after'])

    def test_oversized_wrapped_step_signals_needs_full_page(self):
        huge_step = (
            "1. Short preparatory step.\n"
            "2. Bring clear water to a rolling boil for 1 minute "
            + "and check every container seal carefully before storing in a shaded place " * 14
            + "if contamination risk remains high.\n"
            "3. Final storage check."
        )
        ex = assistant._select_excerpt(huge_step, ['rolling', 'boil'], [], max_chars=240)
        self.assertIsNotNone(ex)
        self.assertTrue(ex['needs_full_page'])
        self.assertTrue(ex['omitted_before'])
        self.assertTrue(ex['omitted_after'])
        self.assertTrue(ex['text'].endswith(' …'))


class GuideMatchingTests(unittest.TestCase):
    def test_clear_match_keeps_all_curator_warnings_reachable(self):
        d = assistant.direct('The tap water is off. How do I boil water to make it safe?')
        self.assertEqual(d['mode'], 'library_results')
        self.assertEqual(d['guide_state'], 'clear')
        self.assertEqual(d['guide']['id'], 'water')
        # water.json has more than 4 limits; all of them must be returned so the UI can expand the full list.
        water_topic = next(t for t in server.topics_resolved() if t['id'] == 'water')
        expected_limits = len([l for l in water_topic.get('limits', []) if l.get('text')])
        self.assertEqual(len(d['limits']), expected_limits)
        self.assertGreater(len(d['limits']), 4)
        self.assertTrue(any(s['doc_id'] == 'pdfsmall' for s in d['sources']))
        # FTS fallback snippet on pdfsmall is also marked with omission ellipses.
        p = next(r for r in d['results'] if r['doc_id'] == 'pdfsmall')
        self.assertIn('…', p['excerpt']['text'])

    def test_ambiguous_query_offers_relevant_guide_options_instead_of_guessing_one(self):
        d = assistant.direct('water or power')
        self.assertEqual(d['guide_state'], 'ambiguous')
        self.assertIsNone(d['guide'])
        ids = {g['id'] for g in d['guide_options']}
        self.assertIn('water', ids)
        self.assertIn('power', ids)

    def test_no_match_reports_none_cleanly(self):
        d = assistant.direct('zzzznonexistentwarpdrive')
        self.assertEqual(d['match'], 'none')
        self.assertEqual(d['guide_state'], 'none')
        self.assertIsNone(d['guide'])
        self.assertEqual(d['guide_options'], [])
        self.assertEqual(d['results'], [])

    def test_about_document_context_prioritizes_document(self):
        d = assistant.direct('What does this file say?', about='doc:txt:1')
        self.assertEqual(d['sources'][0]['doc_id'], 'txt')
        self.assertEqual(d['sources'][0]['key'], 'S1')
        self.assertIn('plain text file', d['results'][0]['excerpt']['text'])


class BoundarySecurityTests(unittest.TestCase):
    def test_unauthorized_paths_symlinks_hardlinks_and_sidecars_never_leak(self):
        secret = 'SECRET-OUTSIDE-AUTHORIZED-LIBRARY-9941'
        (DATA / 'tmp').mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix='lb-direct-sec-', dir=DATA / 'tmp') as tmp:
            base = Path(tmp)
            outside = base / 'outside-secret.txt'
            outside.write_text(f'boil water {secret}', encoding='utf-8')
            lib = base / 'library-data'
            for folder in ('documents', 'pages', 'videos', 'transcripts', 'tools', 'logs', 'text', 'collections'):
                (lib / folder).mkdir(parents=True, exist_ok=True)

            # 1. Valid authorized file
            (lib / 'documents' / 'good.txt').write_text('Authorized manual: boil water for one minute.', encoding='utf-8')
            # 2. Private/refused locations inside library-data
            (lib / 'canary-root.txt').write_text(f'boil water {secret}', encoding='utf-8')
            (lib / 'video-auth.json').write_text(f'boil water {secret}', encoding='utf-8')
            (lib / 'tools' / 'secret.txt').write_text(f'boil water {secret}', encoding='utf-8')
            (lib / 'logs' / 'x.log').write_text(f'boil water {secret}', encoding='utf-8')
            (lib / 'documents' / '.hidden.txt').write_text(f'boil water {secret}', encoding='utf-8')
            (lib / 'documents' / 'x.info.json').write_text(f'boil water {secret}', encoding='utf-8')
            (lib / 'documents' / 'video-auth-copy.txt').write_text(f'boil water {secret}', encoding='utf-8')
            (lib / 'documents' / 'cookie-jar.txt').write_text(f'boil water {secret}', encoding='utf-8')
            (lib / 'documents' / 'raw.json').write_text(f'{{"note": "boil water {secret}"}}', encoding='utf-8')
            # 3. Hardlink pair (real os.link where permitted; also checked against fixture.LIB/documents/hl.txt below)
            has_hardlink = False
            try:
                (lib / 'documents' / 'hl.txt').write_text(f'boil water {secret}', encoding='utf-8')
                os.link(lib / 'documents' / 'hl.txt', lib / 'pages' / 'hl2.txt')
                has_hardlink = True
            except OSError:
                (lib / 'documents' / 'hl.txt').unlink(missing_ok=True)
            # 4. Valid PDF with traversal text_path pointing outside text/
            (lib / 'documents' / 'trav.pdf').write_bytes(b'%PDF-1.4\n')

            # 5. Symlinks leaving LIB and leaving text/ (when OS permits symlinks)
            has_symlink = False
            try:
                os.symlink(outside, lib / 'documents' / 'sym_out.txt')
                os.symlink(outside, lib / 'text' / 'sym_sidecar.txt')
                has_symlink = True
            except OSError:
                pass

            bad_records = [
                {'id': 'rootf', 'kind': 'text', 'path': 'canary-root.txt', 'title': 'Root'},
                {'id': 'vauth', 'kind': 'text', 'path': 'video-auth.json', 'title': 'Auth'},
                {'id': 'toolf', 'kind': 'text', 'path': 'tools/secret.txt', 'title': 'Tool'},
                {'id': 'logf', 'kind': 'text', 'path': 'logs/x.log', 'title': 'Log'},
                {'id': 'hidf', 'kind': 'text', 'path': 'documents/.hidden.txt', 'title': 'Hidden'},
                {'id': 'infof', 'kind': 'text', 'path': 'documents/x.info.json', 'title': 'Info'},
                {'id': 'vacopy', 'kind': 'text', 'path': 'documents/video-auth-copy.txt', 'title': 'VACopy'},
                {'id': 'cookf', 'kind': 'text', 'path': 'documents/cookie-jar.txt', 'title': 'Cookie'},
                {'id': 'jsonf', 'kind': 'text', 'path': 'documents/raw.json', 'title': 'RawJson'},
                {'id': 'dotdot', 'kind': 'text', 'path': '../outside-secret.txt', 'title': 'Traversal'},
                {'id': 'travside', 'kind': 'pdf', 'path': 'documents/trav.pdf', 'pages': 1,
                 'text_path': '../outside-secret.txt', 'title': 'BadSidecar'},
                {'id': 'rootside', 'kind': 'pdf', 'path': 'documents/trav.pdf', 'pages': 1,
                 'text_path': 'tools/secret.txt', 'title': 'ToolSidecar'},
            ]
            if has_hardlink:
                bad_records.append({'id': 'hlf', 'kind': 'text', 'path': 'documents/hl.txt', 'title': 'Hardlink'})
            if has_symlink:
                bad_records += [
                    {'id': 'symdoc', 'kind': 'text', 'path': 'documents/sym_out.txt', 'title': 'SymDoc'},
                    {'id': 'symside', 'kind': 'pdf', 'path': 'documents/trav.pdf', 'pages': 1,
                     'text_path': 'text/sym_sidecar.txt', 'title': 'SymSide'},
                ]
            good_rec = {'id': 'good', 'kind': 'text', 'path': 'documents/good.txt', 'title': 'Good manual',
                        'publisher': 'WHO', 'collection': 'WHO', 'category': 'water', 'bytes': 45}
            all_recs = [good_rec] + [{**r, 'publisher': 'Test', 'collection': 'Test', 'category': 'water', 'bytes': 10}
                                     for r in bad_records]
            cat_obj = {'by_id': {r['id']: r for r in all_recs}, 'by_path': {r['path']: r for r in all_recs},
                       'video_tx': {}, 'thumbs': {}}

            db_path = lib / 'search.sqlite'
            con = sqlite3.connect(db_path)
            con.execute('CREATE VIRTUAL TABLE pages USING fts5(doc_id UNINDEXED,title,collection,category,path UNINDEXED,page UNINDEXED,body,tokenize="unicode61")')
            for r in all_recs:
                body = 'boil water for one minute' if r['id'] == 'good' else f'boil water {secret}'
                con.execute('INSERT INTO pages VALUES (?,?,?,?,?,?,?)', (r['id'], r['title'], 'Test', 'water', r['path'], 1, body))
            con.commit()
            con.close()

            with mock.patch.object(server, 'LIB', lib), \
                 mock.patch.object(server, 'catalog', return_value=cat_obj), \
                 mock.patch.object(server.library, 'DB', db_path):
                res = assistant.direct('boil water')
                dumped = json.dumps(res)
                self.assertNotIn(secret, dumped)
                returned_ids = {s['doc_id'] for s in res['sources']}
                self.assertIn('good', returned_ids)
                for bad in bad_records:
                    if bad['id'] not in ('travside', 'rootside', 'symside'):
                        self.assertNotIn(bad['id'], returned_ids, bad['id'])
                        with self.assertRaises(assistant.DirectContextError):
                            assistant.direct('what is here?', about=f"doc:{bad['id']}:1")
                    else:
                        # trav.pdf itself is a valid PDF, but its out-of-bounds/symlinked text_path must never be read.
                        d_side = assistant.direct('what is here?', about=f"doc:{bad['id']}:1")
                        self.assertNotIn(secret, json.dumps(d_side))
        # Also verify the pre-existing hardlink and symlink canaries in fixture.LIB directly.
        if (fixture.LIB / 'documents' / 'hl.txt').is_file():
            self.assertFalse(assistant._record_authorized({'id': 'hl', 'kind': 'text', 'path': 'documents/hl.txt'}, lib_root=fixture.LIB))
        if fixture.LINKED:
            self.assertFalse(assistant._record_authorized({'id': 'out', 'kind': 'text', 'path': 'documents/out.txt'}, lib_root=fixture.LIB))

    def test_malformed_about_context_returns_clean_400_over_bridge(self):
        br = B.Bridge(server, 'buffer', B.ORIGIN_WINDOWS)
        bad_contexts = [
            'nonsense',
            'doc:',
            'doc::1',
            'doc:txt:notanumber',
            'doc:txt:0',
            'doc:txt:-3',
            'doc:unknown_id:1',
            'doc:../outside:1',
            'video:vida:abc',
            'video:txt:10',
            'topic:unknown_topic',
            'topic:../water',
        ]
        for bad in bad_contexts:
            got, ev = [], threading.Event()
            url = f'{B.ORIGIN_WINDOWS}/api/direct?q=water&about={bad}'
            br.fetch('GET', url, [('X-Lastbook-Key', br.key)], b'', lambda r: (got.append(r), ev.set()), False)
            self.assertTrue(ev.wait(5), bad)
            resp = got[0]
            self.assertEqual(resp.status, 400, f'{bad} gave {resp.status}')
            payload = json.loads(resp.body.decode('utf-8'))
            self.assertIn('error', payload)
            self.assertNotIn('Traceback', payload['error'])
            self.assertNotIn('library-data', payload['error'])

    def test_valid_api_direct_works_over_bridge(self):
        br = B.Bridge(server, 'buffer', B.ORIGIN_WINDOWS)
        got, ev = [], threading.Event()
        br.fetch('GET', f'{B.ORIGIN_WINDOWS}/api/direct?q=boil+water', [('X-Lastbook-Key', br.key)], b'',
                 lambda r: (got.append(r), ev.set()), False)
        self.assertTrue(ev.wait(5))
        resp = got[0]
        self.assertEqual(resp.status, 200)
        body = json.loads(resp.body.decode('utf-8'))
        self.assertEqual(body['mode'], 'library_results')
        self.assertEqual(body['guide']['id'], 'water')
        self.assertTrue(any(s['doc_id'] == 'pdfsmall' for s in body['sources']))


@unittest.skipUnless(NODE, 'needs Node')
class DirectUIAndProvenanceTests(unittest.TestCase):
    def run_ui(self, payload):
        r = subprocess.run([NODE, '-e', RUN_UI, str(ROOT / 'web/chat.js'), str(ROOT / 'web/app.js'), json.dumps(payload)],
                           capture_output=True, text=True, check=True, encoding='utf-8')
        return json.loads(r.stdout)

    def test_step_numbers_curator_separation_omission_badges_and_xss_escaping(self):
        xss = '<img src=x onerror=alert(1)>'
        direct = {
            'mode': 'library_results',
            'match': 'clear',
            'guide_state': 'clear',
            'terms': ['pressure', '<script>'],
            'guide': {'id': 'hurt', 'title': f'Hurt {xss}', 'short': 'First aid', 'href': '#/t/hurt/bleeding',
                      'choice': {'id': 'bleeding', 'label': f'Bleeding {xss}', 'hint': f'Hint {xss}'}},
            'limits': [{'text': f'Warning {n} {xss}', 'doc_id': 'pdfsmall', 'page': 1, 'publisher': 'WHO'} for n in range(1, 7)],
            'disagree': [f'Drop counts differ {xss}'],
            'results': [{
                'key': 'S1', 'doc_id': 'pdfsmall', 'title': f'Emergency Manual {xss}', 'publisher': 'Red Cross',
                'year': '2024', 'kind': 'pdf', 'trust': 'Humanitarian', 'page': 9, 'pages': 40,
                'curated_label': f'Direct pressure {xss}',
                'curated_note': f'Curator summary {xss}',
                'excerpt': {
                    'text': f'… 3. Apply firm pressure {xss}.\n4. Add more cloth if blood soaks through. …',
                    'omitted_before': True,
                    'omitted_after': True,
                },
            }],
            'sources': [{'key': 'S1', 'doc_id': 'pdfsmall', 'title': 'Emergency Manual', 'publisher': 'Red Cross',
                         'year': '2024', 'kind': 'pdf', 'page': 9, 'pages': 40}],
        }
        ai_msg = {
            'role': 'assistant',
            'content': 'Boil water for one minute [S1].',
            'cited': [{'key': 'S1', 'doc_id': 'pdfsmall', 'title': 'Water Manual', 'publisher': 'FEMA', 'year': '2020', 'kind': 'pdf', 'page': 13}],
        }
        out = self.run_ui({
            'raw': f'… Press firmly & {xss} …',
            'steps': '… 3. Press firmly on the wound.\n4. Do not remove soaked cloth. …',
            'terms': ['press', 'firmly'],
            'direct': direct,
            'ai': ai_msg,
            'chats': {
                'aiOnly': {'title': 'AI chat', 'messages': [{'role': 'user', 'content': 'Q'}, ai_msg]},
                'directOnly': {'title': 'Lib chat', 'messages': [{'role': 'user', 'content': 'Q'}, {'role': 'assistant', 'direct': direct}]},
                'mixed': {'title': 'Mixed chat', 'messages': [{'role': 'user', 'content': 'Q1'}, ai_msg, {'role': 'user', 'content': 'Q2'}, {'role': 'assistant', 'direct': direct}]},
            },
        })
        # 1. Original step numbers 3. and 4. are kept verbatim — no <ol> renumbering to 1. and 2.
        self.assertNotIn('<ol', out['exHtml'])
        self.assertIn('3. <mark>Press</mark> <mark>firmly</mark>', out['exHtml'])
        self.assertIn('4. Do not remove soaked cloth.', out['exHtml'])
        self.assertIn('class="omit-mark"', out['exHtml'])

        # 2. Curator note is separate from blockquote.lib-quote, all 6 warnings are reachable, and complete page is linked.
        html = out['directHtml']
        self.assertIn('Library search results', html)
        self.assertIn('Curator’s guide note', html)
        self.assertIn('Verbatim excerpt · p. 9', html)
        self.assertIn('Surrounding text omitted', html)
        self.assertIn('Read complete page 9', html)
        self.assertIn('Show all 6 warnings in this guide', html)
        self.assertLess(html.index('lib-curnote'), html.index('lib-quote'))
        self.assertNotIn('<img src=x onerror=alert(1)>', html)

        # 3. Copy & Export preserve source links and distinguish AI answers from library search results.
        self.assertIn('Boil water for one minute [1].', out['plainAi'])
        self.assertIn('https://lastbook.invalid/#/read/pdfsmall?p=13', out['plainAi'])
        self.assertIn('Library search results — verbatim excerpts, no AI model used', out['plainDirect'])
        self.assertIn('Curator note (summary, not a quote):', out['plainDirect'])
        self.assertIn('Verbatim excerpt: “', out['plainDirect'])
        self.assertIn('https://lastbook.invalid/#/read/pdfsmall?p=9', out['plainDirect'])

        self.assertIn("Answers were written by a local AI model from the library's documents.", out['exports']['aiOnly'])
        self.assertIn('Library search results only (no AI model ran):', out['exports']['directOnly'])
        self.assertIn('## Answer (written by local AI)', out['exports']['mixed'])
        self.assertIn('## Library search results (no AI)', out['exports']['mixed'])


if __name__ == '__main__':
    unittest.main()
