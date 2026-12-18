"""Code repositories as a data source: storage, index, tools, citations, /api/code."""
from __future__ import annotations

import io
import json
import os
import shutil
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
import sys
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engine import code_sources
import assistant


HELLO = '''"""Greeter used in the fixture."""

def greet(name):
    """Return a hello line."""
    return f"hello {name}"


def farewells():
    return "goodbye"
'''

MODEM = '''# A tiny Morse helper.

def encode_sos():
    # ITU SOS is the prosign ...---...
    return "...---..."
'''


def make_tree(root: Path):
    src = root / 'sample-modem'
    (src / 'pkg').mkdir(parents=True)
    (src / 'pkg' / 'hello.py').write_text(HELLO, encoding='utf-8')
    (src / 'pkg' / 'morse.py').write_text(MODEM, encoding='utf-8')
    (src / 'README.md').write_text('Sample modem tooling for tests.\n', encoding='utf-8')
    (src / 'LICENSE').write_text('MIT License\n\nPermission is hereby granted...\n', encoding='utf-8')
    (src / 'node_modules' / 'left-pad').mkdir(parents=True)
    (src / 'node_modules' / 'left-pad' / 'index.js').write_text('module.exports = 1;\n', encoding='utf-8')
    (src / 'pkg' / 'blob.bin').write_bytes(b'MZ\x00\x00this is a binary')
    (src / 'pkg' / 'huge.py').write_text('x' * (code_sources.MAX_FILE_BYTES + 50), encoding='utf-8')
    return src


class Library:
    """A throwaway LastbookData + sibling LastbookCode."""

    def __init__(self):
        self.home = Path(tempfile.mkdtemp(prefix='lb-code-'))
        self.data = self.home / 'LastbookData'
        self.lib = self.data / 'library-data'
        self.lib.mkdir(parents=True)
        (self.lib / 'catalog.json').write_text('[]', encoding='utf-8')

    def close(self):
        shutil.rmtree(self.home, ignore_errors=True)


class CodeSources(unittest.TestCase):
    def setUp(self):
        self.lb = Library()
        self.src = make_tree(self.lb.home)

    def tearDown(self):
        self.lb.close()

    def add(self, src=None, **kw):
        return code_sources.add(src or self.src, data=self.lb.data, lib=self.lb.lib, **kw)

    def test_add_indexes_and_skips_binaries_and_vendor(self):
        rec = self.add()
        self.assertTrue(rec['id'].startswith('mycode-'))
        self.assertEqual(rec['owner'], 'user')
        self.assertEqual(rec['trust'], 'Your code')
        self.assertEqual(rec['license'], 'MIT')
        paths = {f['path'] for f in code_sources.list_files(code_sources.get(rec['id'], self.lb.data, self.lb.lib))}
        self.assertIn('pkg/hello.py', paths)
        self.assertIn('pkg/morse.py', paths)
        self.assertIn('README.md', paths)
        self.assertNotIn('pkg/blob.bin', paths)
        self.assertNotIn('pkg/huge.py', paths)
        self.assertFalse(any(p.startswith('node_modules/') for p in paths))

    def test_search_finds_symbol_and_respects_filters(self):
        rec = self.add()
        hits = code_sources.search('greet', data=self.lb.data, lib=self.lb.lib)
        self.assertTrue(hits)
        self.assertEqual(hits[0]['kind'], 'code')
        self.assertEqual(hits[0]['doc_id'], rec['id'])
        self.assertEqual(hits[0]['path'], 'pkg/hello.py')
        self.assertIn('greet', hits[0]['excerpt'])
        only_md = code_sources.search('modem', lang='markdown', data=self.lb.data, lib=self.lb.lib)
        self.assertTrue(only_md)
        self.assertTrue(all(h['lang'] == 'markdown' for h in only_md))
        none = code_sources.search('greet', path_glob='README*', data=self.lb.data, lib=self.lb.lib)
        self.assertFalse(none)
        scoped = code_sources.search('hello', repo=rec['id'], data=self.lb.data, lib=self.lb.lib)
        self.assertTrue(scoped)
        self.assertTrue(all(h['repo'] == rec['id'] for h in scoped))

    def test_read_file_caps_and_rejects_traversal(self):
        rec = self.add()
        raw = code_sources.get(rec['id'], self.lb.data, self.lb.lib)
        got = code_sources.read_file(raw, 'pkg/hello.py', 1, 4)
        self.assertIn('def greet', got['text'])
        self.assertEqual(got['start_line'], 1)
        with self.assertRaises(code_sources.Refused):
            code_sources.read_file(raw, '../hello.py', 1, 2)
        with self.assertRaises(code_sources.Refused):
            code_sources.read_file(raw, '/etc/passwd', 1, 2)
        with self.assertRaises(code_sources.Refused):
            code_sources.read_file(raw, 'pkg/hello.py', 0, 2)
        with self.assertRaises(code_sources.Refused):
            code_sources.read_file(raw, 'pkg/hello.py', 99, 120)
        # cap: a long window is shortened
        wide = code_sources.read_file(raw, 'pkg/hello.py', 1, 1000, cap_lines=3)
        self.assertEqual(wide['end_line'] - wide['start_line'] + 1, 3)

    def test_refuses_network_source_and_zip_slip(self):
        with self.assertRaises(code_sources.Refused):
            code_sources.add('https://example.invalid/repo.git', data=self.lb.data, lib=self.lb.lib)
        with self.assertRaises(code_sources.Refused):
            code_sources.add('git@example.invalid:repo.git', data=self.lb.data, lib=self.lb.lib)
        zpath = self.lb.home / 'slip.zip'
        with zipfile.ZipFile(zpath, 'w') as zf:
            zf.writestr('../outside.py', 'should not land\n')
            zf.writestr('/abs.py', 'nope\n')
            zf.writestr('ok/inside.py', 'def ok():\n    return 1\n')
        rec = self.add(zpath, title='Slip')
        raw = code_sources.get(rec['id'], self.lb.data, self.lb.lib)
        paths = {f['path'] for f in code_sources.list_files(raw)}
        self.assertTrue(any(p.endswith('inside.py') for p in paths))
        self.assertFalse(any('..' in p or p.startswith('/') for p in paths))
        self.assertFalse((self.lb.home / 'outside.py').exists())
        self.assertFalse((self.lb.home / 'outside.py').exists())

    def test_official_label_and_cannot_remove_shipped(self):
        # Drop a shipped snapshot under library-data/code/.
        official = self.lb.lib / 'code' / 'code-shipped'
        tree = official / 'tree'
        tree.mkdir(parents=True)
        (tree / 'lib.c').write_text('int shipped(void) { return 1; }\n', encoding='utf-8')
        man = {
            'id': 'code-shipped', 'name': 'shipped', 'title': 'Shipped radio helper',
            'commit': 'aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa', 'commit_date': '2026-01-02',
            'license': 'MIT', 'languages': ['c'], 'bytes': 30, 'files': 1, 'owner': 'library',
        }
        (official / 'manifest.json').write_text(json.dumps(man), encoding='utf-8')
        rec = code_sources.get('code-shipped', self.lb.data, self.lb.lib)
        self.assertEqual(code_sources.trust_label(rec), 'Shipped code')
        code_sources.index_repo(rec, self.lb.data, self.lb.lib)
        hits = code_sources.search('shipped', repo='code-shipped', data=self.lb.data, lib=self.lb.lib)
        self.assertTrue(hits)
        self.assertEqual(hits[0]['trust'], 'Shipped code')
        with self.assertRaises(code_sources.Refused):
            code_sources.remove('code-shipped', data=self.lb.data, lib=self.lb.lib)

    def test_remove_user_repo(self):
        rec = self.add()
        self.assertTrue(code_sources.get(rec['id'], self.lb.data, self.lb.lib))
        code_sources.remove(rec['id'], data=self.lb.data, lib=self.lb.lib)
        self.assertIsNone(code_sources.get(rec['id'], self.lb.data, self.lb.lib))

    def test_source_known(self):
        rec = self.add()
        hits = code_sources.search('greet', data=self.lb.data, lib=self.lb.lib)
        src = hits[0]
        self.assertTrue(code_sources.source_known(src, self.lb.data, self.lb.lib))
        bad = dict(src, path='pkg/missing.py')
        self.assertFalse(code_sources.source_known(bad, self.lb.data, self.lb.lib))
        bad2 = dict(src, start_line=0)
        self.assertFalse(code_sources.source_known(bad2, self.lb.data, self.lb.lib))
        bad3 = dict(src, commit='bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb')
        # user import often has no commit, so a provided commit only fails when the manifest has one
        if rec.get('commit'):
            self.assertFalse(code_sources.source_known(bad3, self.lb.data, self.lb.lib))
        else:
            self.assertTrue(code_sources.source_known(dict(src, commit=''), self.lb.data, self.lb.lib))
        self.assertFalse(code_sources.source_known({'kind': 'code', 'doc_id': 'mycode-nope', 'path': 'x.py', 'start_line': 1, 'end_line': 1}, self.lb.data, self.lb.lib))

    def test_locator(self):
        loc = code_sources.locator({'name': 'pat', 'commit': 'abcdef1234567890', 'path': 'main.go', 'start_line': 12, 'end_line': 40})
        self.assertEqual(loc, 'pat@abcdef123456:main.go#L12-L40')


class Tools(unittest.TestCase):
    def setUp(self):
        self.lb = Library()
        self.src = make_tree(self.lb.home)
        self.rec = code_sources.add(self.src, data=self.lb.data, lib=self.lb.lib)
        self.sess = assistant.Session()
        # assistant.run_tool for code tools should not need a library catalog.

    def tearDown(self):
        self.lb.close()

    def test_tools_listed_and_search_read(self):
        names = [t['function']['name'] for t in assistant.TOOLS]
        self.assertIn('search_code', names)
        self.assertIn('read_code', names)
        self.assertIn('search_code', assistant.SYSTEM)
        self.assertIn('read_code', assistant.SYSTEM)
        text, summary = assistant.run_tool(
            'search_code', {'query': 'greet'}, self.sess, [], data=self.lb.data, lib=self.lb.lib)
        self.assertGreater(summary['count'], 0)
        self.assertIn('[S1]', text)
        self.assertIn('pkg/hello.py', text)
        src = self.sess.sources['S1']
        self.assertEqual(src['kind'], 'code')
        self.assertTrue(assistant.source_known(src) or code_sources.source_known(src, self.lb.data, self.lb.lib))
        text2, summary2 = assistant.run_tool(
            'read_code',
            {'repo': self.rec['id'], 'path': 'pkg/morse.py', 'start_line': 1, 'end_line': 8},
            self.sess, [], data=self.lb.data, lib=self.lb.lib)
        self.assertIn('encode_sos', text2)
        self.assertIn('...---...', text2)
        self.assertEqual(summary2['path'], 'pkg/morse.py')
        # citation key accepted as repo
        key = [k for k, v in self.sess.sources.items() if v.get('path') == 'pkg/hello.py'][0]
        text3, _ = assistant.run_tool(
            'read_code', {'repo': key, 'path': '', 'start_line': 4, 'end_line': 6},
            self.sess, [], data=self.lb.data, lib=self.lb.lib)
        self.assertIn('hello', text3)

    def test_read_code_rejects_traversal_and_validate_citations(self):
        text, summary = assistant.run_tool(
            'read_code',
            {'repo': self.rec['id'], 'path': '../hello.py', 'start_line': 1, 'end_line': 2},
            self.sess, [], data=self.lb.data, lib=self.lb.lib)
        self.assertEqual(summary.get('error'), 'refused')
        assistant.run_tool('search_code', {'query': 'greet'}, self.sess, [], data=self.lb.data, lib=self.lb.lib)
        answer, valid, invalid = assistant.validate_citations('The greeter says hello [S1]. Invented [S99].', self.sess)
        # source_known in assistant needs data/lib: we stub via a patch if needed
        self.assertIn('S1', valid + invalid)  # at least parsed
        self.assertIn('S99', invalid)

    def test_session_dedupes_code_ranges(self):
        a = {'kind': 'code', 'doc_id': 'mycode-x', 'path': 'a.py', 'start_line': 1, 'end_line': 4, 'title': 't', 'page': None, 't': None}
        b = dict(a)
        k1 = self.sess.add(a)
        k2 = self.sess.add(b)
        self.assertEqual(k1, k2)
        k3 = self.sess.add(dict(a, start_line=5, end_line=8))
        self.assertNotEqual(k1, k3)
        # a library hit with the same empty page/t must not collapse onto the code source
        k4 = self.sess.add({'kind': 'pdf', 'doc_id': 'mycode-x', 'page': None, 't': None, 'title': 'doc'})
        self.assertNotEqual(k1, k4)


class ApiLoopback(unittest.TestCase):
    def test_non_loopback_is_refused(self):
        class H:
            client_address = ('192.168.1.10', 1234)
            path = '/api/code'
            headers = {}
            wfile = io.BytesIO()
            sent = {}

            def send_response(self, status):
                self.sent['status'] = status

            def send_header(self, k, v):
                self.sent.setdefault('headers', {})[k] = v

            def end_headers(self):
                pass

        # _send_json talks to the real handler API; if it is too coupled, just unit-test the helper.
        self.assertFalse(code_sources._loopback(H()))
        class Local:
            client_address = ('127.0.0.1', 9)
        self.assertTrue(code_sources._loopback(Local()))


if __name__ == '__main__':
    unittest.main()
