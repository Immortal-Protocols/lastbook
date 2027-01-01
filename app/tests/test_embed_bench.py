"""tools/embed_bench.py: the check that no build or running Lastbook is writing to the index before it is read as
immutable. Temporary folders only, no model. Never packaged."""
import importlib.util, sys, tempfile, unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from engine.paths import try_lock, unlock  # noqa: E402

spec = importlib.util.spec_from_file_location('embed_bench', ROOT / 'tools' / 'embed_bench.py')
embed_bench = importlib.util.module_from_spec(spec)
spec.loader.exec_module(embed_bench)


class IndexInUse(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.idx = Path(self.tmp.name)
        (self.idx / 'semantic.sqlite').write_bytes(b'')

    def tearDown(self):
        self.tmp.cleanup()

    def test_free_index(self):
        self.assertIsNone(embed_bench.index_in_use(self.idx))
        (self.idx / 'indexer.lock').write_bytes(b'')
        (self.idx / 'semantic.sqlite-wal').write_bytes(b'')  # left empty by a reader: still free
        (self.idx / 'semantic.sqlite-journal').write_bytes(b'')  # rollback journal emptied (journal_mode=TRUNCATE): free
        self.assertIsNone(embed_bench.index_in_use(self.idx))

    def test_changes_waiting_in_the_wal(self):
        (self.idx / 'semantic.sqlite-wal').write_bytes(b'x' * 32)
        self.assertIn('semantic.sqlite-wal is not empty', embed_bench.index_in_use(self.idx))

    def test_rollback_journal_with_content(self):
        """Where WAL cannot work the index uses SQLite's rollback journal: content there is a write in progress or cut
        short, which an immutable read would not see."""
        (self.idx / 'semantic.sqlite-journal').write_bytes(b'x' * 512)
        self.assertIn('semantic.sqlite-journal is not empty', embed_bench.index_in_use(self.idx))


class ReadSample(unittest.TestCase):
    """read_sample() on small real SQLite indexes, in WAL and in rollback (DELETE) mode."""

    def make(self, mode):
        import sqlite3
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        idx = Path(self.tmp.name)
        db = sqlite3.connect(idx / 'semantic.sqlite', isolation_level=None)
        db.execute(f'PRAGMA journal_mode={mode}')
        db.execute('CREATE TABLE chunk(id INTEGER PRIMARY KEY, doc_id TEXT, page INTEGER, t REAL, text TEXT, active INTEGER DEFAULT 1)')
        db.executemany('INSERT INTO chunk(id,doc_id,page,t,text,active) VALUES (?,?,1,0,?,?)',
                       [(i, 'd', f'passage {i}', int(i != 3)) for i in range(1, 11)])
        db.close()  # the last connection closing folds the WAL back and removes it
        (idx / 'indexer.lock').write_bytes(b'')
        return idx

    def files(self, idx):
        return {p.name: p.read_bytes() for p in idx.iterdir()}

    def test_reads_a_snapshot_in_either_journal_mode_and_writes_nothing(self):
        for mode in ('WAL', 'DELETE'):
            with self.subTest(mode=mode):
                idx = self.make(mode)
                before = self.files(idx)
                total, texts = embed_bench.read_sample(idx, 4)
                self.assertEqual(total, 9)  # passage 3 is not active
                self.assertEqual(len(texts), 4)
                self.assertNotIn('passage 3', texts)
                self.assertEqual(self.files(idx), before)  # no -wal, -shm or -journal made, lock file untouched

    def test_refuses_a_hot_rollback_journal(self):
        idx = self.make('DELETE')
        (idx / 'semantic.sqlite-journal').write_bytes(b'x' * 512)
        with self.assertRaises(embed_bench.IndexBusy) as e:
            embed_bench.read_sample(idx, 4)
        self.assertIn('semantic.sqlite-journal', str(e.exception))

    def test_holds_the_lock_for_the_whole_read(self):
        idx = self.make('DELETE')
        seen = []

        def try_to_index():  # what Index.update() does when it wants to add passages
            with open(idx / 'indexer.lock', 'w') as f:
                try:
                    try_lock(f)
                    unlock(f)
                    seen.append('got the lock')
                except OSError:
                    seen.append('waited')
        embed_bench.read_sample(idx, 4, _while_reading=try_to_index)
        self.assertEqual(seen, ['waited'])
        try_to_index()
        self.assertEqual(seen, ['waited', 'got the lock'])  # released afterwards

    def test_refuses_when_the_lock_is_held(self):
        idx = self.make('WAL')
        with open(idx / 'indexer.lock', 'w') as held:
            try_lock(held)
            try:
                with self.assertRaises(embed_bench.IndexBusy) as e:
                    embed_bench.read_sample(idx, 4)
            finally:
                unlock(held)
        self.assertIn('indexer.lock is held', str(e.exception))

    def test_refuses_when_the_index_changes_during_the_read(self):
        """A write that does not take the lock (Lastbook opening the index, or switching its journal mode)."""
        for mode, journal in (('WAL', 'semantic.sqlite-wal'), ('DELETE', 'semantic.sqlite-journal')):
            with self.subTest(mode=mode):
                idx = self.make(mode)
                with self.assertRaises(embed_bench.IndexBusy) as e:
                    embed_bench.read_sample(idx, 4, _while_reading=lambda: (idx / journal).write_bytes(b'x' * 64))
                self.assertIn('changed while it was being read', str(e.exception))


class NoPathsInTheReport(unittest.TestCase):
    """A layer that cannot start must not put its error message, which can name local folders, into the shared table
    or JSON: only the layer and the kind of error. The message goes to stderr."""
    PATH = r'C:\Users\someone\AppData\Local\Programs\Python\Lib\site-packages\onnxruntime\capi\onnxruntime_providers_cuda.dll'

    def setUp(self):
        import os
        from unittest import mock
        patch = mock.patch.dict(os.environ)  # start_layer sets LASTBOOK_EMBED_DEVICE
        patch.start()
        self.addCleanup(patch.stop)

    def fake_retrieval(self, embedder):
        from types import SimpleNamespace
        return SimpleNamespace(GPU_LAYERS=[('cuda', 'CUDAExecutionProvider'), ('directml', 'DmlExecutionProvider')],
                               Embedder=embedder)

    def run_report(self, rows):
        import contextlib, io, json
        info = {'os': 'Windows 10', 'cpu': 'x', 'machine': 'AMD64', 'logical_cores': 16, 'python': '3', 'onnxruntime': 'o',
                'offered': [], 'gpu': '', 'passages': 1, 'index_passages': 1, 'batch': 48}
        with tempfile.TemporaryDirectory() as tmp:
            out, path = io.StringIO(), Path(tmp) / 'r.json'
            with contextlib.redirect_stdout(out):
                embed_bench.report(info, None, rows, path)
            return out.getvalue(), path.read_text(encoding='utf-8'), json.loads(path.read_text(encoding='utf-8'))

    def test_a_failing_layer_reports_only_the_kind_of_error(self):
        import contextlib, io

        def boom(gpu):
            print(f'CUDAExecutionProvider could not start (RuntimeError: {self.PATH}); trying the next')  # as Embedder does
            raise RuntimeError(f'LoadLibrary failed with error 126 when trying to load "{self.PATH}"')
        err = io.StringIO()
        out = io.StringIO()
        with contextlib.redirect_stderr(err), contextlib.redirect_stdout(out):
            emb, summary = embed_bench.start_layer(self.fake_retrieval(boom), 'cuda')
        self.assertIsNone(emb)
        self.assertEqual(summary, 'could not start (RuntimeError)')
        self.assertNotIn('someone', out.getvalue())
        self.assertIn(self.PATH, err.getvalue())  # still there for the person running it
        table, raw, data = self.run_report([{'layer': 'cuda', 'error': summary}])
        for text in (table, raw):
            self.assertNotIn('someone', text)
            self.assertNotIn('Users', text)
        self.assertIn('could not start (RuntimeError)', table)
        self.assertEqual(data['layers'][0]['error'], 'could not start (RuntimeError)')

    def test_a_layer_that_fell_back_names_only_the_provider(self):
        from types import SimpleNamespace
        emb, summary = embed_bench.start_layer(
            self.fake_retrieval(lambda gpu: SimpleNamespace(provider='CPUExecutionProvider')), 'directml')
        self.assertIsNone(emb)
        self.assertEqual(summary, 'did not start (ran on CPUExecutionProvider instead)')


if __name__ == '__main__':
    unittest.main()
