"""The recovery ladder for a resume answered with the whole file (issue 208), against the HTTPS test server in test_setup.

The rule: the first 200 to a Range is asked about once more; a second one in a row samples SAMPLES stretches of the bytes
already on disk against the server's. All of them the server's: the partial stays and the download carries on from it. One
of them differs: the file starts over, as it always did. A sample itself answered with the whole file says nothing about
those bytes, so it is tried again a few times with a backoff, still asking for ranges; after RECOVERY_TRIES rounds, or when
the server keeps sending the whole file, the file starts over and the .json records that it did.

  python3 -B -m unittest app.tests.test_download_recovery
"""
import json, os, unittest
from pathlib import Path
from unittest import mock

from app.tests import test_setup as fixture
from engine.setup import download

MiB = 1024 * 1024
NAME = 'model.gguf'


def pattern(n):
    """Bytes that say where they are, so a wrong slice cannot pass."""
    return b''.join((i & 0xffffffff).to_bytes(4, 'big') for i in range(n // 4 + 2))[:n]


class quiet_waits:
    """Every wait shortened to nothing: the ladder's rounds, the one stray 200, and a broken connection alike."""

    def __enter__(self):
        self.patches = [mock.patch.object(download, 'BACKOFF', (0,) * len(download.BACKOFF)),
                        mock.patch.object(download, 'BUSY_BACKOFF', (0,) * len(download.BUSY_BACKOFF)),
                        mock.patch.object(download, 'RECOVERY_BACKOFF', (0,) * len(download.RECOVERY_BACKOFF))]
        for p in self.patches:
            p.start()

    def __exit__(self, *a):
        for p in self.patches:
            p.stop()


class Recovery(fixture.Base):
    """A 3 MiB payload whose bytes say where they are, and a partial file of the first 2 MiB + 123 of them."""

    def setUp(self):
        super().setUp()
        self.payload = pattern(3 * MiB + 123)
        self.partial = self.payload[:2 * MiB + 123]
        self.files.data[NAME] = self.payload

    def dl(self, payload=None, sha256=None):
        payload = self.payload if payload is None else payload
        return download.Download(f'{self.base}/{NAME}', self.tmp / 'dl' / NAME, len(payload), sha256 or fixture.sha(payload),
                                 download.Control(), allowed=fixture.ALLOWED, context=self.ctx)

    def seed(self, d, part=None):
        """Leaves `part` of the file as the .part, with the .json a resume reads: the bytes done, and the server's ETag."""
        part = self.partial if part is None else part
        os.makedirs(os.path.dirname(d.part), exist_ok=True)
        Path(d.part).write_bytes(part)
        Path(d.meta).write_text(json.dumps({'url': d.url, 'size': d.size, 'sha256': d.sha256, 'etag': '"e1"',
                                            'bytes_done': len(part)}))

    def ranges(self):
        """The Range header of each request for the file, in order; None for a request for the whole file."""
        return [r for n, r, _ in self.files.log if n == NAME]

    def noted(self):
        """The .json the ladder wrote: (recovery path, bytes_done) for each, in order."""
        return [(m['recovery'], m['bytes_done']) for m in self.saved if 'recovery' in m]

    def run_dl(self, d):
        """Runs d with each wait recorded instead of slept, and with every .json write kept. Returns the waits, in seconds."""
        sleeps, self.saved = [], []
        d.control.sleep = sleeps.append
        real = download._save_meta

        def watched(path, meta):
            self.saved.append(dict(meta))
            real(path, meta)
        with quiet_waits(), mock.patch.object(download, '_save_meta', watched):
            self.result = d.run()
        return sleeps

    def test_two_200s_with_the_same_bytes_keep_the_part(self):
        """Two 200s in a row to a resume, then ranges again: the bytes here are sampled, found to be the server's, and the
        download carries on from them instead of starting over."""
        n = len(self.partial)
        self.files.ignore_once[NAME] = 2
        d = self.dl()
        self.seed(d)
        sleeps = self.run_dl(d)
        self.assertEqual(Path(self.result).read_bytes(), self.payload)
        self.assertEqual(self.ranges(), [f'bytes={n}-', f'bytes={n}-', 'bytes=0-1048575', 'bytes=524350-1572925',
                                         'bytes=1048699-2097274', f'bytes={n}-'])
        self.assertEqual(sleeps, [1])                     # the ask after the first 200, and nothing else
        notes = self.noted()
        self.assertEqual(notes[0], ('samples_match', n))
        self.assertEqual([r for r, _ in notes[1:]], ['samples_match'] * (len(notes) - 1))   # the reason survives every later checkpoint

    def test_the_recovery_reason_survives_the_next_accepted_range(self):
        """After samples_match is noted, the first accepted range rewrites the .json (bytes_done moves). The reason for
        the recovery must still be in the on-disk checkpoint at that moment, not just in the ladder's last write (#208
        review: _fetch replaces the metadata before it reads the response body)."""
        n = len(self.partial)
        self.files.ignore_once[NAME] = 2
        d = self.dl()
        self.seed(d)
        on_disk_after_first_new_bytes = []
        sleeps, self.saved = [], []
        d.control.sleep = sleeps.append
        real = download._save_meta

        def watched(path, meta):
            real(path, meta)
            if meta.get('bytes_done', 0) > n and not on_disk_after_first_new_bytes:
                # the first checkpoint written after new bytes arrived on the resumed range: read it as it sits on disk
                on_disk_after_first_new_bytes.append(json.loads(Path(path).read_text()))

        with quiet_waits(), mock.patch.object(download, '_save_meta', watched):
            self.result = d.run()

        self.assertEqual(on_disk_after_first_new_bytes[0].get('recovery'), 'samples_match',
                         'the checkpoint on disk lost the recovery reason when _fetch rewrote it')
        self.assertGreater(on_disk_after_first_new_bytes[0]['bytes_done'], n)   # new bytes had arrived

    def test_a_sampled_stretch_that_differs_starts_over(self):
        """The server's copy is not the one the bytes here came from: the file starts over, and the copy the server has now
        is what is checked and kept."""
        other = b'B' * len(self.payload)
        self.files.data[NAME] = other
        self.files.ignore_once[NAME] = 2
        d = self.dl(payload=other)
        self.seed(d)
        sleeps = self.run_dl(d)
        self.assertEqual(Path(self.result).read_bytes(), other)
        log = self.ranges()
        self.assertEqual(log[:2], [f'bytes={len(self.partial)}-'] * 2)        # the resume, asked about once more
        self.assertEqual(log[2], 'bytes=0-1048575')                          # a stretch of what is here, compared
        self.assertEqual(log[3:], [None])                                    # then the whole file, from 0
        self.assertEqual(sleeps, [1])
        self.assertEqual([r for r, _ in self.noted()], ['samples_differ'])   # the ladder's note
        self.assertEqual(self.noted()[-1][1], 0)                             # recorded at the restart point

    def test_a_sample_answered_with_the_whole_file_keeps_the_part(self):
        """The sample itself gets a 200: that says nothing about the bytes here, so they stay, and after a backoff the range
        is asked for again and the download carries on from them."""
        n = len(self.partial)
        self.files.ignore_once[NAME] = 3
        d = self.dl()
        self.seed(d)
        sleeps = self.run_dl(d)
        self.assertEqual(Path(self.result).read_bytes(), self.payload)
        self.assertEqual(self.ranges(), [f'bytes={n}-', f'bytes={n}-', 'bytes=0-1048575', f'bytes={n}-'])
        self.assertEqual(sleeps, [1, 0])                   # the hiccup ask, then one round with a backoff
        notes = self.noted()
        self.assertTrue(notes, 'the ladder should have written at least one note')
        self.assertEqual(notes[0], ('samples_unknown', n))
        self.assertEqual({r for r, _ in notes}, {'samples_unknown'})   # every checkpoint keeps the current recovery state

    def test_a_server_that_keeps_ignoring_ranges_starts_over_and_says_so(self):
        """Every answer is the whole file, samples included: after RECOVERY_TRIES rounds the file starts over. The asking is
        bounded, and the .json records the fallback instead of it happening silently."""
        self.files.ignore_range.add(NAME)
        d = self.dl()
        self.seed(d)
        sleeps = self.run_dl(d)
        self.assertEqual(Path(self.result).read_bytes(), self.payload)
        log = self.ranges()
        self.assertEqual(sum(1 for r in log if r is not None), 2 + 2 * download.RECOVERY_TRIES)   # nothing more was asked
        self.assertEqual(log[-1], None)                                            # the fresh start, from byte 0
        self.assertEqual(sleeps, [1] + [0] * download.RECOVERY_TRIES)
        seen = []
        for r_, _ in self.noted():
            if not seen or seen[-1] != r_:
                seen.append(r_)
        self.assertEqual(seen, ['samples_unknown', 'range_ignored'])   # three unknown rounds, then the declared restart
        self.assertEqual([b for _, b in self.noted()][-1], 0)          # the fresh partial starts at 0

    def test_a_fresh_download_from_a_server_that_ignores_ranges_finishes(self):
        """Nothing to resume, so no Range is asked for, and the whole file comes in one answer even though the server would
        ignore one."""
        self.files.ignore_range.add(NAME)
        d = self.dl()
        sleeps = self.run_dl(d)
        self.assertEqual(Path(self.result).read_bytes(), self.payload)
        self.assertEqual(self.ranges(), [None])
        self.assertEqual(sleeps, [])
        self.assertEqual(self.noted(), [])

    def test_a_normal_resume_asks_for_the_rest(self):
        """The control: a 206 to the resume, no sampling, no waiting, no recovery path in the .json."""
        n = len(self.partial)
        d = self.dl()
        self.seed(d)
        sleeps = self.run_dl(d)
        self.assertEqual(Path(self.result).read_bytes(), self.payload)
        self.assertEqual(self.ranges(), [f'bytes={n}-'])
        self.assertEqual(sleeps, [])
        self.assertEqual(self.noted(), [])


if __name__ == '__main__':
    unittest.main()
