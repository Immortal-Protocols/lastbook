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
        self.assertIsNone(embed_bench.index_in_use(self.idx))

    def test_changes_waiting_in_the_wal(self):
        (self.idx / 'semantic.sqlite-wal').write_bytes(b'x' * 32)
        self.assertIn('semantic.sqlite-wal is not empty', embed_bench.index_in_use(self.idx))

    def test_lock_held_by_another_handle(self):
        lock = self.idx / 'indexer.lock'
        with open(lock, 'w') as held:  # as Index.update() holds it
            try_lock(held)
            try:
                self.assertIn('indexer.lock is held', embed_bench.index_in_use(self.idx))
            finally:
                unlock(held)
        self.assertIsNone(embed_bench.index_in_use(self.idx))
        self.assertEqual(lock.read_bytes(), b'')  # the check wrote nothing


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
