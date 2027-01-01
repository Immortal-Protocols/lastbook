"""Tests for multi-tier Gemma 4 local AI recommendation, memory judgement, concurrency, and offline model switching."""
import hashlib
import importlib.util
import json
import shutil
import subprocess
import tempfile
import threading
import types
import unittest
from pathlib import Path
from unittest import mock

import llm_local
from engine.setup import api, download, hardware, install, manifest

ROOT = Path(__file__).resolve().parents[2]
GiB = 2 ** 30


def _load_release_manifest():
    spec = importlib.util.spec_from_file_location('release_manifest', ROOT / 'packaging' / 'release_manifest.py')
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class ManifestAndHardwareTiers(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.settings = self.tmp / 'settings'
        self.parent = self.tmp / 'place'
        self.parent.mkdir(parents=True)
        self.builder = _load_release_manifest()
        pack = {
            'id': 'small', 'title': 'Small', 'summary': 'Essentials.', 'records': 10,
            'installed_bytes': 7_000_000_000, 'available': True,
            'files': [{'name': 'Lastbook-Small.zip', 'url': 'https://downloads.lastbook.org/Lastbook-Small.zip',
                       'size': 7_000_000_000, 'sha256': 'a' * 64, 'kind': 'zip'}],
        }
        gated_raw = {
            'version': 1, 'published': '2026-12-29', 'packs': [pack],
            'models': self.builder.model_entries(), 'maps': [],
        }
        verified_raw = {
            'version': 1, 'published': '2026-12-29', 'packs': [pack],
            'models': self.builder.model_entries(measured_e2b=4_200_000_000, measured_e4b=6_800_000_000),
            'maps': [],
        }
        self.mf_gated = manifest.Manifest(bundled=manifest.validate(gated_raw, bundled=True), remote=None)
        self.mf = manifest.Manifest(bundled=manifest.validate(verified_raw, bundled=True), remote=None)

    def setup_for(self, mode='first-run', current=None, mf=None):
        return api.Setup(mode, self.settings, self.parent, current=current, manifest=mf or self.mf, llm_local=False)

    def test_release_manifest_gates_provisional_tiers_until_measured(self):
        raw_models = self.mf_gated.current['models']
        self.assertEqual([m['id'] for m in raw_models], ['gemma-4-e2b', 'gemma-4-e4b', 'gemma-4-26b-a4b'])
        self.assertEqual([m['available'] for m in raw_models], [False, False, True])
        self.assertEqual([m['memory_provisional'] for m in raw_models], [True, True, False])
        # Only verified 26B A4B is active by default; fetched verified manifest unlocks E2B/E4B while keeping pinned SHA-256
        self.assertEqual([m['id'] for m in self.mf_gated.models()], ['gemma-4-26b-a4b'])
        merged = manifest.merge(self.mf_gated.current, self.mf.current)
        self.assertEqual([m['available'] for m in merged['models']], [True, True, True])
        self.assertEqual([m['memory_provisional'] for m in merged['models']], [False, False, False])
        self.assertEqual([m['memory_bytes'] for m in merged['models']], [4_200_000_000, 6_800_000_000, 19_027_384_256])
        self.assertEqual([m['sha256'] for m in merged['models']], [m['sha256'] for m in raw_models])

        # On a 16 GB laptop, gated manifest exposes provisional estimates for E2B/E4B in ai_models but does not recommend them
        s_gated = self.setup_for(mf=self.mf_gated)
        big_disk = (500 * 10 ** 9, 10 ** 12)
        with mock.patch.object(hardware, 'disk_of', return_value=big_disk):
            hw = {'ram_bytes': 16 * GiB, 'gpus': [], 'unified_memory': False,
                  'disks': [{'path': str(self.parent), 'free_bytes': big_disk[0], 'total_bytes': big_disk[1]}]}
            hw['ai'] = s_gated.ai_fit(hw)
            rec = s_gated.recommend(hw)
        self.assertTrue(hw['ai_models']['gemma-4-e2b']['provisional'])
        self.assertTrue(hw['ai_models']['gemma-4-e4b']['provisional'])
        self.assertFalse(hw['ai_models']['gemma-4-26b-a4b']['provisional'])
        self.assertEqual((rec['ai'], rec['model']), (False, None))

    def test_fetched_provisional_or_mismatched_pin_cannot_unlock_gated_tier(self):
        pack = self.mf_gated.current['packs'][0]
        pinned_e2b = dict(self.mf_gated.current['models'][0])

        # 1) A fetched entry marked available: True while still memory_provisional: True must remain gated
        provisional_avail_raw = {
            'version': 1, 'published': '2026-12-30', 'packs': [pack], 'maps': [],
            'models': [{**pinned_e2b, 'available': True, 'memory_provisional': True}],
        }
        validated_prov = manifest.validate(provisional_avail_raw)
        self.assertIsNotNone(validated_prov)
        self.assertFalse(validated_prov['models'][0]['available'])
        merged_prov = manifest.merge(self.mf_gated.current, validated_prov)
        e2b_prov = next(m for m in merged_prov['models'] if m['id'] == 'gemma-4-e2b')
        self.assertFalse(e2b_prov['available'])
        self.assertTrue(e2b_prov['memory_provisional'])
        self.assertEqual(e2b_prov['memory_bytes'], pinned_e2b['memory_bytes'])

        # Also guard merge() directly even if an unvalidated dict had available=True, memory_provisional=True
        merged_direct = manifest.merge(self.mf_gated.current, {
            **validated_prov,
            'models': [{**pinned_e2b, 'available': True, 'memory_provisional': True}],
        })
        self.assertFalse(next(m for m in merged_direct['models'] if m['id'] == 'gemma-4-e2b')['available'])

        # 2) A measured fetched entry for a DIFFERENT artifact (sha256, size, file, or url) with the same model ID
        #    must NOT unlock the bundled pin or overwrite its memory_bytes
        for field, bad_val in (
            ('sha256', 'f' * 64),
            ('size', pinned_e2b['size'] + 4096),
            ('file', 'gemma-4-E2B-it-Q2_K.gguf'),
            ('url', 'https://huggingface.co/unsloth/gemma-4-E2B-it-GGUF/resolve/' + '9' * 40 + '/' + pinned_e2b['file']),
        ):
            with self.subTest(mismatch=field):
                other_raw = {
                    'version': 1, 'published': '2026-12-30', 'packs': [pack], 'maps': [],
                    'models': [{
                        **pinned_e2b,
                        field: bad_val,
                        'memory_bytes': 2_222_222_222,
                        'memory_provisional': False,
                        'available': True,
                    }],
                }
                validated_other = manifest.validate(other_raw)
                self.assertIsNotNone(validated_other)
                merged_other = manifest.merge(self.mf_gated.current, validated_other)
                e2b_other = next(m for m in merged_other['models'] if m['id'] == 'gemma-4-e2b')
                self.assertFalse(e2b_other['available'])
                self.assertTrue(e2b_other['memory_provisional'])
                self.assertEqual(e2b_other['memory_bytes'], pinned_e2b['memory_bytes'])
                self.assertEqual(e2b_other['sha256'], pinned_e2b['sha256'])
                self.assertEqual(e2b_other['file'], pinned_e2b['file'])

        # 3) Same-pin measured control unlocks cleanly with the measured memory figure
        exact_raw = {
            'version': 1, 'published': '2026-12-30', 'packs': [pack], 'maps': [],
            'models': [{**pinned_e2b, 'memory_bytes': 4_123_456_789, 'memory_provisional': False, 'available': True}],
        }
        validated_exact = manifest.validate(exact_raw)
        merged_exact = manifest.merge(self.mf_gated.current, validated_exact)
        e2b_exact = next(m for m in merged_exact['models'] if m['id'] == 'gemma-4-e2b')
        self.assertTrue(e2b_exact['available'])
        self.assertFalse(e2b_exact['memory_provisional'])
        self.assertEqual(e2b_exact['memory_bytes'], 4_123_456_789)
        self.assertEqual(e2b_exact['sha256'], pinned_e2b['sha256'])

    def test_release_manifest_measure_verifies_exact_pinned_file_before_measuring(self):
        fake_bytes = b'exact-pinned-e2b-gguf-payload'
        fake_spec = {
            'id': 'gemma-4-e2b', 'title': 'Gemma 4 E2B', 'name': 'Gemma 4 E2B',
            'summary': 's', 'file': 'gemma-4-E2B-it-Q4_K_M.gguf',
            'size': len(fake_bytes), 'sha256': hashlib.sha256(fake_bytes).hexdigest(),
            'source': 'unsloth/gemma-4-E2B-it-GGUF, revision 0314792d7f1f7e229411f620751375812bb9faf2',
            'memory_bytes': 4_800_000_000, 'memory_measured': False,
        }
        wrong_name = self.tmp / 'other.gguf'
        wrong_name.write_bytes(fake_bytes)
        good_dir_wrong_size = self.tmp / 'wrong_size'
        good_dir_wrong_size.mkdir()
        wrong_size = good_dir_wrong_size / fake_spec['file']
        wrong_size.write_bytes(fake_bytes + b'!')
        good_dir_wrong_hash = self.tmp / 'wrong_hash'
        good_dir_wrong_hash.mkdir()
        wrong_hash = good_dir_wrong_hash / fake_spec['file']
        wrong_hash.write_bytes(b'X' * len(fake_bytes))
        good_dir = self.tmp / 'exact'
        good_dir.mkdir()
        exact_file = good_dir / fake_spec['file']
        exact_file.write_bytes(fake_bytes)

        ev = {'ev': 'fit', 'status': 'fits', 'device_bytes': 3_500_000_000, 'host_bytes': 650_000_000}
        fake_proc = mock.Mock(returncode=0, stdout=json.dumps(ev, separators=(',', ':')).encode(), stderr=b'')
        with (
            mock.patch.object(llm_local, 'model_by_id', lambda mid: fake_spec if mid == 'gemma-4-e2b' else None),
            mock.patch.object(llm_local, 'runner_path', return_value=Path('fake-lastbook-llm')),
            mock.patch.object(self.builder.subprocess, 'run', return_value=fake_proc) as run_mock,
        ):
            with self.assertRaisesRegex(ValueError, 'file name'):
                self.builder.measure(wrong_name, 'gemma-4-e2b')
            with self.assertRaisesRegex(ValueError, 'size'):
                self.builder.measure(wrong_size, 'gemma-4-e2b')
            with self.assertRaisesRegex(ValueError, 'SHA-256'):
                self.builder.measure(wrong_hash, 'gemma-4-e2b')
            run_mock.assert_not_called()

            measured = self.builder.measure(exact_file, 'gemma-4-e2b')
            self.assertEqual(measured, 4_150_000_000)
            run_mock.assert_called_once()

    def test_verified_release_manifest_emits_all_three_pinned_gemma4_tiers(self):
        models = self.mf.models()
        self.assertEqual([m['id'] for m in models], ['gemma-4-e2b', 'gemma-4-e4b', 'gemma-4-26b-a4b'])
        self.assertLess(models[0]['size'], models[1]['size'])
        self.assertLess(models[1]['size'], models[2]['size'])
        self.assertLess(models[0]['memory_bytes'], models[1]['memory_bytes'])
        self.assertLess(models[1]['memory_bytes'], models[2]['memory_bytes'])
        for m in models:
            self.assertTrue(download.url_allowed(m['url']), m['url'])
            self.assertTrue(m['summary'])

    def test_recommendations_across_ram_and_vram_tiers(self):
        s = self.setup_for()
        big_disk = (500 * 10 ** 9, 10 ** 12)
        cases = [
            # 4 GB RAM: none fit
            (4 * GiB, [], False, (False, None, [])),
            # 8 GB Windows laptop with ~7.75 GiB usable RAM after iGPU carve-out: E2B fits
            (int(7.75 * GiB), [{'name': 'Intel UHD', 'vram_bytes': 0}], False, (True, 'gemma-4-e2b', ['gemma-4-e2b'])),
            # 16 GB Windows laptop with ~15.7 GiB usable RAM (Intel Iris Xe): E2B and E4B fit, E4B recommended
            (int(15.7 * GiB), [{'name': 'Intel Iris Xe', 'vram_bytes': 0}], False, (True, 'gemma-4-e4b', ['gemma-4-e2b', 'gemma-4-e4b'])),
            # 16 GB PC + 12 GB dedicated GPU: all 3 fit, 26B A4B recommended
            (16 * GiB, [{'name': 'RTX 4070', 'vram_bytes': 12 * GiB}], False, (True, 'gemma-4-26b-a4b', ['gemma-4-e2b', 'gemma-4-e4b', 'gemma-4-26b-a4b'])),
            # 32 GB unified memory Mac: all 3 fit, 26B A4B recommended
            (32 * GiB, [], True, (True, 'gemma-4-26b-a4b', ['gemma-4-e2b', 'gemma-4-e4b', 'gemma-4-26b-a4b'])),
        ]
        with mock.patch.object(hardware, 'disk_of', return_value=big_disk):
            for ram_bytes, gpus, unified, expected in cases:
                with self.subTest(ram_gib=round(ram_bytes / GiB, 2), gpus=len(gpus), unified=unified):
                    hw = {'ram_bytes': ram_bytes, 'gpus': gpus, 'unified_memory': unified,
                          'disks': [{'path': str(self.parent), 'free_bytes': big_disk[0], 'total_bytes': big_disk[1]}]}
                    hw['ai'] = s.ai_fit(hw)
                    fitting = [mid for mid, info in hw['ai_models'].items() if info['fits']]
                    rec = s.recommend(hw)
                    self.assertEqual((rec['ai'], rec['model'], fitting), expected)

    def test_tight_disk_steps_down_to_smaller_fitting_model_instead_of_disabling_ai(self):
        s = self.setup_for()
        tight_disk = (27 * 10 ** 9, 100 * 10 ** 9)
        with mock.patch.object(hardware, 'disk_of', return_value=tight_disk):
            hw = {'ram_bytes': 32 * GiB, 'gpus': [], 'unified_memory': True,
                  'disks': [{'path': str(self.parent), 'free_bytes': tight_disk[0], 'total_bytes': tight_disk[1]}]}
            hw['ai'] = s.ai_fit(hw)
            rec = s.recommend(hw)
        self.assertEqual((rec['ai'], rec['model']), (True, 'gemma-4-e4b'))

    def test_windows_judge_uses_actual_model_file_size_not_hardcoded_26b_size(self):
        e2b_size = 3_106_738_272
        fit = {
            'status': 'fits',
            'ram_total': 8 * GiB,
            'device_bytes': 0,
            'host_bytes': 780_000_000,
            'memory': [],
        }
        with mock.patch.object(llm_local.sys, 'platform', 'win32'):
            j_e2b = llm_local.judge(fit, model_size=e2b_size)
            j_26b = llm_local.judge(fit)
        self.assertTrue(j_e2b['fits'], j_e2b)
        self.assertFalse(j_26b['fits'])

    def test_use_downloaded_model_before_any_job_starts_and_refuse_gated_model(self):
        b_e4b = b'downloaded-e4b-file'
        b_e2b = b'downloaded-gated-e2b'
        raw = {
            'version': 1, 'published': '2026-12-29',
            'packs': [{
                'id': 'small', 'title': 'Small', 'summary': 's', 'records': 1,
                'installed_bytes': 100, 'available': True,
                'files': [{'name': 'Lastbook-Small.zip', 'url': 'https://downloads.lastbook.org/Lastbook-Small.zip',
                           'size': 100, 'sha256': 'a' * 64, 'kind': 'zip'}],
            }],
            'models': [
                {'id': 'gemma-4-e2b', 'title': 'Gemma 4 E2B', 'summary': 'Compact',
                 'file': 'gemma-4-E2B-it-Q4_K_M.gguf',
                 'url': 'https://huggingface.co/unsloth/x/resolve/' + '1' * 40 + '/gemma-4-E2B-it-Q4_K_M.gguf',
                 'size': len(b_e2b), 'sha256': hashlib.sha256(b_e2b).hexdigest(),
                 'memory_bytes': 4_800_000_000, 'memory_provisional': True, 'available': False},
                {'id': 'gemma-4-e4b', 'title': 'Gemma 4 E4B', 'summary': 'Balanced',
                 'file': 'gemma-4-E4B-it-Q4_K_M.gguf',
                 'url': 'https://huggingface.co/unsloth/x/resolve/' + '2' * 40 + '/gemma-4-E4B-it-Q4_K_M.gguf',
                 'size': len(b_e4b), 'sha256': hashlib.sha256(b_e4b).hexdigest(),
                 'memory_bytes': 6_800_000_000, 'available': True},
            ],
        }
        mf = manifest.Manifest(bundled=manifest.validate(raw, bundled=True), remote=None)
        s = self.setup_for(mode='first-run', mf=mf)
        self.assertIsNone(s.job)

        downloads = self.tmp / 'Downloads'
        downloads.mkdir()
        e4b_path = downloads / 'gemma-4-E4B-it-Q4_K_M.gguf'
        e4b_path.write_bytes(b_e4b)
        e2b_path = downloads / 'gemma-4-E2B-it-Q4_K_M.gguf'
        e2b_path.write_bytes(b_e2b)

        # Choosing an already-downloaded model before any job exists must not dereference self.job
        res = s.use(str(e4b_path))
        self.assertEqual(res, {'job': None, 'noted': True, 'kind': 'model', 'model': 'gemma-4-e4b'})
        self.assertEqual(s.sources.get('gemma-4-E4B-it-Q4_K_M.gguf'), str(e4b_path))
        self.assertEqual(s._resolve_model(True)[1]['id'], 'gemma-4-e4b')

        # Gated (available: False) model files cannot bypass gating via Setup.use()
        gated = s.use(str(e2b_path))
        self.assertEqual(gated.get('code'), 'unavailable')
        self.assertNotIn('gemma-4-E2B-it-Q4_K_M.gguf', s.sources)


class MultiModelDiscoveryAndSwitching(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.models_dir = self.dir / 'models'
        self.models_dir.mkdir(parents=True)
        self.b_e2b = b'e2b-weights'
        self.b_e4b = b'e4b-weights-longer'
        self.b_26b = b'26b-weights-even-longer-here'
        self.fake_specs = [
            {'id': 'gemma-4-e2b', 'title': 'Gemma 4 E2B', 'name': 'Gemma 4 E2B (test)', 'summary': 's1',
             'file': 'gemma-4-E2B-it-Q4_K_M.gguf', 'size': len(self.b_e2b),
             'sha256': hashlib.sha256(self.b_e2b).hexdigest(), 'source': 's', 'memory_bytes': 4_800_000_000},
            {'id': 'gemma-4-e4b', 'title': 'Gemma 4 E4B', 'name': 'Gemma 4 E4B (test)', 'summary': 's2',
             'file': 'gemma-4-E4B-it-Q4_K_M.gguf', 'size': len(self.b_e4b),
             'sha256': hashlib.sha256(self.b_e4b).hexdigest(), 'source': 's', 'memory_bytes': 7_500_000_000},
            {'id': 'gemma-4-26b-a4b', 'title': 'Gemma 4 26B A4B', 'name': 'Gemma 4 26B A4B (test)', 'summary': 's3',
             'file': 'gemma-4-26B-A4B-it-UD-Q4_K_M.gguf', 'size': len(self.b_26b),
             'sha256': hashlib.sha256(self.b_26b).hexdigest(), 'source': 's', 'memory_bytes': 19_027_384_256},
        ]
        self.state_file = self.dir / 'derived' / 'llm' / 'state.json'
        for p in (
            mock.patch.object(llm_local, 'STATE_FILE', self.state_file),
            mock.patch.object(llm_local, 'models', lambda: list(self.fake_specs)),
            mock.patch.object(llm_local, 'places', lambda: [self.models_dir]),
        ):
            p.start()
            self.addCleanup(p.stop)

    def _fake_measure(self, too_big_ids=()):
        def run(argv, **kw):
            model_arg = Path(argv[argv.index('--model') + 1]).name
            spec = next(s for s in self.fake_specs if s['file'] == model_arg)
            fits = 'exceeds' if spec['id'] in too_big_ids else 'fits'
            ev = {'ev': 'fit', 'status': fits, 'ram_total': 16 * GiB, 'device_bytes': 1, 'host_bytes': 1, 'memory': []}
            return mock.Mock(stdout=json.dumps(ev, separators=(',', ':')).encode(), stderr=b'')
        return mock.patch.object(llm_local.subprocess, 'run', run)

    def test_select_model_switches_offline_between_installed_tiers(self):
        (self.models_dir / self.fake_specs[0]['file']).write_bytes(self.b_e2b)
        (self.models_dir / self.fake_specs[1]['file']).write_bytes(self.b_e4b)
        local = llm_local.Local()
        local.runner = Path('fake-runner')
        with self._fake_measure():
            local.discover()
            self.assertEqual(local.state, 'stopped')
            self.assertEqual(local.status()['id'], 'gemma-4-e4b')
            self.assertEqual([x['id'] for x in local.status()['installed']], ['gemma-4-e2b', 'gemma-4-e4b'])

            st = local.select_model('gemma-4-e2b', sync=True)
            self.assertEqual(st['id'], 'gemma-4-e2b')
            self.assertEqual(st['selected'], 'gemma-4-e2b')
            self.assertEqual(local.state, 'stopped')

            with self.assertRaises(FileNotFoundError):
                local.select_model('gemma-4-26b-a4b', sync=True)

    def test_copied_library_fallback_keeps_selected_and_active_model_consistent(self):
        (self.models_dir / self.fake_specs[1]['file']).write_bytes(self.b_e4b)
        (self.models_dir / self.fake_specs[2]['file']).write_bytes(self.b_26b)
        # Simulate a library folder copied from a 32 GB machine where 26B was previously saved as selected
        self.state_file.parent.mkdir(parents=True, exist_ok=True)
        self.state_file.write_text(json.dumps({'model': 'gemma-4-26b-a4b', 'enabled': True}), encoding='utf-8')
        local = llm_local.Local()
        local.runner = Path('fake-runner')
        with self._fake_measure(too_big_ids=('gemma-4-26b-a4b',)):
            local.discover()
        st = local.status()
        self.assertEqual(local.state, 'stopped')
        self.assertEqual(st['id'], 'gemma-4-e4b')
        self.assertEqual(st['selected'], 'gemma-4-e4b')
        self.assertEqual(local.saved.get('model'), 'gemma-4-e4b')

    def test_stale_measurement_from_previous_tier_is_discarded(self):
        e2b_file = self.models_dir / self.fake_specs[0]['file']
        big_file = self.models_dir / self.fake_specs[2]['file']
        e2b_file.write_bytes(self.b_e2b)
        big_file.write_bytes(self.b_26b)

        local = llm_local.Local()
        local.runner = Path('fake-runner')
        arrived_26b = threading.Event()
        release_26b = threading.Event()

        def controlled_measure(argv, **kw):
            model_arg = Path(argv[argv.index('--model') + 1]).name
            if model_arg == self.fake_specs[2]['file']:
                arrived_26b.set()
                self.assertTrue(release_26b.wait(5))
                ev = {'ev': 'fit', 'status': 'exceeds', 'ram_total': 16 * GiB,
                      'device_bytes': 999_999, 'host_bytes': 999_999, 'memory': []}
            else:
                ev = {'ev': 'fit', 'status': 'fits', 'ram_total': 16 * GiB,
                      'device_bytes': 111, 'host_bytes': 222, 'memory': []}
            return mock.Mock(stdout=json.dumps(ev, separators=(',', ':')).encode(), stderr=b'')

        with mock.patch.object(llm_local.subprocess, 'run', controlled_measure):
            # Start initial discovery (which picks largest installed = 26B first and blocks inside --measure)
            t_old = threading.Thread(target=local.discover)
            t_old.start()
            self.assertTrue(arrived_26b.wait(5))

            # User selects lighter E2B while 26B measurement is still running; E2B completes first
            st = local.select_model('gemma-4-e2b', sync=True)
            self.assertEqual((st['id'], st['selected'], local.state), ('gemma-4-e2b', 'gemma-4-e2b', 'stopped'))
            self.assertEqual(local.fit['host_bytes'], 222)

            # Now release the held 26B measurement; its stale 'exceeds' result must be discarded
            release_26b.set()
            t_old.join(5)

        after = local.status()
        self.assertEqual((after['id'], after['selected'], local.state), ('gemma-4-e2b', 'gemma-4-e2b', 'stopped'))
        self.assertEqual((local.fit['device_bytes'], local.fit['host_bytes']), (111, 222))

    def test_disabling_ai_mid_check_discards_in_flight_check_and_stays_off(self):
        e4b_file = self.models_dir / self.fake_specs[1]['file']
        e4b_file.write_bytes(self.b_e4b)
        local = llm_local.Local()
        local.runner = Path('fake-runner')
        in_measure = threading.Event()
        release_measure = threading.Event()

        def held_measure(argv, **kw):
            in_measure.set()
            self.assertTrue(release_measure.wait(5))
            ev = {'ev': 'fit', 'status': 'fits', 'ram_total': 16 * GiB, 'device_bytes': 1, 'host_bytes': 1, 'memory': []}
            return mock.Mock(stdout=json.dumps(ev, separators=(',', ':')).encode(), stderr=b'')

        with mock.patch.object(llm_local.subprocess, 'run', held_measure):
            t = threading.Thread(target=local.discover)
            t.start()
            self.assertTrue(in_measure.wait(5))

            try:
                local.set_enabled(False)
                st_off = local.status()
                self.assertEqual((st_off['state'], st_off['enabled']), ('off', False))
            finally:
                release_measure.set()
                t.join(5)

        self.assertEqual(local.state, 'off')
        self.assertFalse(local.available())
        self.assertFalse(local.status()['enabled'])


class SetupManageModelSwitching(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.settings = self.tmp / 'settings'
        self.lib = self.tmp / 'LastbookData'
        (self.lib / 'library-data').mkdir(parents=True)
        (self.lib / 'models').mkdir(parents=True)
        cat = b'{"records": []}'
        pack_json = b'{"name": "small"}'
        (self.lib / 'library-data' / 'catalog.json').write_bytes(cat)
        (self.lib / 'pack.json').write_bytes(pack_json)
        tsv = (
            'path\tbytes\tsha256\thow\tchanges\n'
            f'library-data/catalog.json\t{len(cat)}\t{hashlib.sha256(cat).hexdigest()}\tclone\t\n'
            f'pack.json\t{len(pack_json)}\t{hashlib.sha256(pack_json).hexdigest()}\tclone\t\n'
        ).encode('utf-8')
        (self.lib / 'pack-manifest.tsv').write_bytes(tsv)

        self.b_e2b = b'tiny-e2b-gguf'
        self.b_e4b = b'medium-e4b-gguf-file'
        self.b_26b = b'oversized-26b-gguf-file-here'
        raw = {
            'version': 1,
            'published': '2026-12-29',
            'packs': [{
                'id': 'small', 'title': 'Small', 'summary': 's', 'records': 1,
                'installed_bytes': len(cat) + len(pack_json), 'available': True,
                'files': [{'name': 'Lastbook-Small.zip', 'url': 'https://downloads.lastbook.org/Lastbook-Small.zip',
                           'size': 100, 'sha256': 'a' * 64, 'kind': 'zip'}],
            }],
            'models': [
                {'id': 'gemma-4-e2b', 'title': 'Gemma 4 E2B', 'summary': 'Compact',
                 'file': 'e2b.gguf', 'url': 'https://huggingface.co/unsloth/x/resolve/' + '1' * 40 + '/e2b.gguf',
                 'size': len(self.b_e2b), 'sha256': hashlib.sha256(self.b_e2b).hexdigest(),
                 'memory_bytes': 4_800_000_000, 'available': True},
                {'id': 'gemma-4-e4b', 'title': 'Gemma 4 E4B', 'summary': 'Balanced',
                 'file': 'e4b.gguf', 'url': 'https://huggingface.co/unsloth/x/resolve/' + '2' * 40 + '/e4b.gguf',
                 'size': len(self.b_e4b), 'sha256': hashlib.sha256(self.b_e4b).hexdigest(),
                 'memory_bytes': 7_500_000_000, 'available': True},
                {'id': 'gemma-4-26b-a4b', 'title': 'Gemma 4 26B A4B', 'summary': 'Full',
                 'file': '26b.gguf', 'url': 'https://huggingface.co/unsloth/x/resolve/' + '3' * 40 + '/26b.gguf',
                 'size': len(self.b_26b), 'sha256': hashlib.sha256(self.b_26b).hexdigest(),
                 'memory_bytes': 19_027_384_256, 'available': True},
            ],
        }
        self.mf = manifest.Manifest(bundled=manifest.validate(raw, bundled=True), remote=None)
        self.fake_specs = [
            {'id': m['id'], 'title': m['title'], 'name': m['title'], 'summary': m['summary'],
             'file': m['file'], 'size': m['size'], 'sha256': m['sha256'], 'source': 's', 'memory_bytes': m['memory_bytes']}
            for m in self.mf.models()
        ]
        for p in (
            mock.patch.object(llm_local, 'STATE_FILE', self.lib / 'derived' / 'llm' / 'state.json'),
            mock.patch.object(llm_local, 'models', lambda: list(self.fake_specs)),
            mock.patch.object(llm_local, 'places', lambda: [self.lib / 'models']),
        ):
            p.start()
            self.addCleanup(p.stop)

    def _make_llm_module(self):
        local = llm_local.Local()
        local.runner = None  # skip runner subprocess in manage verification test
        p = mock.patch.object(llm_local, 'LOCAL', local)
        p.start()
        self.addCleanup(p.stop)
        mod = types.SimpleNamespace(
            LOCAL=local,
            CTX=llm_local.CTX,
            runner_path=lambda: None,
            mark_checked=llm_local.mark_checked,
        )
        return local, mod

    def test_multi_model_check_repair_and_inactive_remove_preserve_running_active_tier(self):
        (self.lib / 'models' / 'e2b.gguf').write_bytes(self.b_e2b)
        (self.lib / 'models' / 'e4b.gguf').write_bytes(self.b_e4b)
        local, llm_mod = self._make_llm_module()
        local.discover()
        s = api.Setup('manage', self.settings, self.tmp, current=self.lib, manifest=self.mf, llm_local=llm_mod)
        hw_16gb = {
            'os': 'windows', 'arch': 'x64', 'ram_bytes': 16 * GiB, 'unified_memory': False, 'gpus': [],
            'disks': [{'path': str(self.tmp), 'free_bytes': 100 * GiB, 'total_bytes': 500 * GiB}],
        }
        with mock.patch.object(hardware, 'detect', return_value=hw_16gb):
            # Switch active model offline to E2B, mark E2B checked, and simulate E2B actively running
            res = s.select_ai('gemma-4-e2b')
            self.assertEqual(res, {'ok': True, 'model': 'gemma-4-e2b'})
            self.assertEqual(s.current_info()['model'], 'gemma-4-e2b')
            llm_local.mark_checked(self.lib / 'models' / 'e2b.gguf', hashlib.sha256(self.b_e2b).hexdigest(), select=True)
            running_proc = mock.Mock()
            running_proc.poll.return_value = None
            local.proc = running_proc
            local.state = 'ready'

            # 1) Check now verifies BOTH installed model files without changing the saved active tier
            job = s.start(check=True)
            self.assertEqual([(i['kind'], i['id']) for i in job['items']],
                             [('pack', 'small'), ('model', 'gemma-4-e2b'), ('model', 'gemma-4-e4b')])
            if s.thread:
                s.thread.join(10)
            done = s.public_job()
            self.assertEqual((done['state'], done['result']['model_ok'], done['result']['damaged']), ('done', True, 0))
            self.assertEqual(local.saved.get('model'), 'gemma-4-e2b')
            self.assertEqual(s.current_info()['model'], 'gemma-4-e2b')
            self.assertIs(local.proc, running_proc)
            running_proc.stdin.write.assert_not_called()
            s.job = None

            # 2) Repair verifies BOTH installed model files and STILL preserves gemma-4-e2b and its running process!
            rep = s.start(repair=True, ai=True)
            self.assertEqual([(i['kind'], i['id']) for i in rep['items']],
                             [('pack', 'small'), ('model', 'gemma-4-e2b'), ('model', 'gemma-4-e4b')])
            if s.thread:
                s.thread.join(10)
            rep_done = s.public_job()
            self.assertEqual((rep_done['state'], rep_done['result']['repaired']), ('done', False))
            self.assertEqual(local.saved.get('model'), 'gemma-4-e2b')
            self.assertEqual(s.current_info()['model'], 'gemma-4-e2b')
            self.assertIn('e2b.gguf', local.saved.get('checked_files', {}))
            self.assertIn('e4b.gguf', local.saved.get('checked_files', {}))
            self.assertEqual(local.state, 'ready')
            self.assertIs(local.proc, running_proc)
            running_proc.stdin.write.assert_not_called()
            s.job = None

            # 3) Removing INACTIVE gemma-4-e4b leaves ACTIVE gemma-4-e2b running untouched!
            rm_inactive = s.remove_ai('gemma-4-e4b')
            self.assertEqual(rm_inactive['removed'], 'gemma-4-e4b')
            self.assertFalse((self.lib / 'models' / 'e4b.gguf').exists())
            self.assertTrue((self.lib / 'models' / 'e2b.gguf').is_file())
            self.assertEqual(s.current_info()['model'], 'gemma-4-e2b')
            self.assertEqual(s.current_info()['models'], ['gemma-4-e2b'])
            self.assertEqual([x['id'] for x in local.status()['installed']], ['gemma-4-e2b'])
            self.assertEqual(local.state, 'ready')
            self.assertIs(local.proc, running_proc)
            running_proc.stdin.write.assert_not_called()

            # 4) Removing ACTIVE gemma-4-e2b stops its running process and leaves no model
            rm_active = s.remove_ai('gemma-4-e2b')
            self.assertEqual(rm_active['removed'], 'gemma-4-e2b')
            running_proc.stdin.write.assert_called_once_with(b'{"op":"quit"}\n')
            self.assertIsNone(local.proc)
            self.assertIsNone(s.current_info()['model'])
            self.assertEqual(s.current_info()['models'], [])
            self.assertEqual(local.state, 'absent')
            self.assertFalse(local.available())

    def test_copied_library_current_info_skips_oversized_saved_model(self):
        (self.lib / 'models' / 'e4b.gguf').write_bytes(self.b_e4b)
        (self.lib / 'models' / '26b.gguf').write_bytes(self.b_26b)
        # Saved state from a larger machine points to 26b, which does not fit on 16 GB RAM
        state_path = self.lib / 'derived' / 'llm' / 'state.json'
        state_path.parent.mkdir(parents=True, exist_ok=True)
        state_path.write_text(json.dumps({'model': 'gemma-4-26b-a4b'}), encoding='utf-8')
        s = api.Setup('manage', self.settings, self.tmp, current=self.lib, manifest=self.mf, llm_local=False)
        with mock.patch.object(hardware, 'detect', return_value={
            'os': 'windows', 'arch': 'x64', 'ram_bytes': 16 * GiB, 'unified_memory': False, 'gpus': [],
            'disks': [{'path': str(self.tmp), 'free_bytes': 100 * GiB, 'total_bytes': 500 * GiB}],
        }):
            cur = s.current_info()
        self.assertEqual(cur['models'], ['gemma-4-e4b', 'gemma-4-26b-a4b'])
        self.assertEqual(cur['model'], 'gemma-4-e4b')

    def test_removing_active_model_while_others_remain_syncs_fitting_tier_without_background_retry(self):
        # Install E2B (fits), E4B (fits), and 26B (oversized on 16 GB)
        (self.lib / 'models' / 'e2b.gguf').write_bytes(self.b_e2b)
        (self.lib / 'models' / 'e4b.gguf').write_bytes(self.b_e4b)
        (self.lib / 'models' / '26b.gguf').write_bytes(self.b_26b)
        local, llm_mod = self._make_llm_module()
        local._started = True
        local.discover()
        s = api.Setup('manage', self.settings, self.tmp, current=self.lib, manifest=self.mf, llm_local=llm_mod)
        hw_16gb = {
            'os': 'windows', 'arch': 'x64', 'ram_bytes': 16 * GiB, 'unified_memory': False, 'gpus': [],
            'disks': [{'path': str(self.tmp), 'free_bytes': 100 * GiB, 'total_bytes': 500 * GiB}],
        }
        with mock.patch.object(hardware, 'detect', return_value=hw_16gb):
            # Make E2B active and wait for its initial switch thread to settle
            self.assertEqual(s.select_ai('gemma-4-e2b'), {'ok': True, 'model': 'gemma-4-e2b'})
            for t in list(threading.enumerate()):
                if t.name == 'local-ai-switch':
                    t.join(5)
            self.assertEqual(s.current_info()['model'], 'gemma-4-e2b')
            self.assertEqual(local.saved.get('model'), 'gemma-4-e2b')
            self.assertEqual(local.status()['id'], 'gemma-4-e2b')

            # Hold scheduled rediscovery/switch worker and spy on select_model calls while removing active E2B
            discover_entered = threading.Event()
            release_discover = threading.Event()
            real_discover = local._discover
            select_calls = []
            real_select = local.select_model

            def held_discover(epoch, strict_selected=False):
                discover_entered.set()
                release_discover.wait(5)
                return real_discover(epoch, strict_selected=strict_selected)

            def spy_select(mid, **kw):
                select_calls.append(mid)
                return real_select(mid, **kw)

            state_path = self.lib / 'derived' / 'llm' / 'state.json'
            with (
                mock.patch.object(local, '_discover', side_effect=held_discover),
                mock.patch.object(local, 'select_model', side_effect=spy_select),
            ):
                try:
                    rm = s.remove_ai('gemma-4-e2b')
                    self.assertEqual(rm, {'ok': True, 'freed_bytes': len(self.b_e2b), 'removed': 'gemma-4-e2b'})
                    self.assertTrue(discover_entered.wait(5))

                    # BEFORE background rediscovery runs: persisted state, Setup, and Local runtime all agree on fitting E4B!
                    self.assertEqual(select_calls, ['gemma-4-e4b'])
                    self.assertEqual(s._saved_library_model(), 'gemma-4-e4b')
                    self.assertEqual(json.loads(state_path.read_text(encoding='utf-8')).get('model'), 'gemma-4-e4b')
                    self.assertEqual(local.saved.get('model'), 'gemma-4-e4b')
                    self.assertEqual(local.status()['selected'], 'gemma-4-e4b')
                    self.assertEqual(local.status()['id'], 'gemma-4-e4b')
                    self.assertEqual(s.current_info()['model'], 'gemma-4-e4b')
                    self.assertEqual(s.current_info()['models'], ['gemma-4-e4b', 'gemma-4-26b-a4b'])
                finally:
                    release_discover.set()
                    for t in list(threading.enumerate()):
                        if t.name == 'local-ai-switch':
                            t.join(5)

            self.assertEqual(local.status()['id'], 'gemma-4-e4b')
            self.assertEqual(local.status()['selected'], 'gemma-4-e4b')

            # Now remove active E4B so ONLY oversized 26B remains: neither persisted state nor runtime selects oversized 26B
            rm_e4b = s.remove_ai('gemma-4-e4b')
            self.assertEqual(rm_e4b, {'ok': True, 'freed_bytes': len(self.b_e4b), 'removed': 'gemma-4-e4b'})
            self.assertIsNone(s.current_info()['model'])
            self.assertEqual(s.current_info()['models'], ['gemma-4-26b-a4b'])
            self.assertIsNone(s._saved_library_model())
            self.assertIsNone(local.saved.get('model'))
            self.assertIsNone(local.status()['selected'])


@unittest.skipUnless(shutil.which('node'), 'needs Node')
class SetupUiModelTiers(unittest.TestCase):
    def test_choose_and_manage_screens_render_localized_tiers_provisional_labels_and_switch(self):
        script = r"""
const fs = require('fs'), vm = require('vm');
const src = fs.readFileSync(process.argv[1], 'utf8');
const calls = [], els = {};
const makeEl = sel => ({
  sel, innerHTML: '', textContent: '', hidden: false, disabled: false, value: 'none', checked: false,
  dataset: {}, style: {}, firstChild: { style: {} },
  classList: { contains: () => false, add() {}, remove() {} },
  focus() {}, contains: () => false, setAttribute() {}, removeAttribute() {},
  querySelector: () => ({ focus() {}, setAttribute() {}, removeAttribute() {}, innerHTML: '' }),
  querySelectorAll(q) {
    if (q === 'input[name=aiModel]') {
      return [...this.innerHTML.matchAll(/name="aiModel" value="([^"]*)"([^>]*)/g)].map(m => ({
        value: m[1], checked: m[2].includes(' checked'), disabled: m[2].includes(' disabled'),
      }));
    }
    if (q === '[data-use-ai]') {
      return [...this.innerHTML.matchAll(/data-use-ai="([^"]+)"/g)].map(m => ({
        dataset: { useAi: m[1] }, disabled: false,
      }));
    }
    return [];
  },
  get offsetWidth() { return 0; },
});
const el = s => els[s] || (els[s] = makeEl(s));
let gated = true;
const makeModels = () => [
  { id: 'gemma-4-e2b', title: 'Gemma 4 E2B', summary: 'Compact and fast · for computers with 8 GB of memory or more.', file: 'e2b.gguf', size: 3.1e9, memory_bytes: 4.8e9, memory_provisional: gated, available: !gated },
  { id: 'gemma-4-e4b', title: 'Gemma 4 E4B', summary: 'Balanced quality and speed · for computers with 12 GB of memory or more.', file: 'e4b.gguf', size: 5.0e9, memory_bytes: 7.5e9, memory_provisional: gated, available: !gated },
  { id: 'gemma-4-26b-a4b', title: 'Gemma 4 26B A4B', summary: 'Strongest answers · for computers with 24 GB of memory or a large graphics card.', file: '26b.gguf', size: 17.0e9, memory_bytes: 19.0e9, memory_provisional: false, available: true },
];
const makeAiModels = () => ({
  'gemma-4-e2b': { fits: true, needs_bytes: 7.5e9, in_ram_bytes: 7.5e9, provisional: gated, why: 'Fits' },
  'gemma-4-e4b': { fits: true, needs_bytes: 10.2e9, in_ram_bytes: 10.2e9, provisional: gated, why: 'Fits' },
  'gemma-4-26b-a4b': { fits: false, needs_bytes: 21.7e9, in_ram_bytes: 21.7e9, provisional: false, why: 'Needs 21.7 GB; this computer has 16.0 GB.' },
});
let current = null;
const state = () => ({
  mode: current ? 'manage' : 'first-run',
  hardware: { ram_bytes: 16 * 1024 ** 3, unified_memory: false, gpus: [], disks: [{ path: '/x', free_bytes: 200e9, total_bytes: 500e9 }],
              ai: { fits: !gated, model: gated ? null : 'gemma-4-e4b', needs_bytes: 10.2e9 }, ai_models: makeAiModels() },
  manifest: { packs: [{ id: 'small', title: 'Small', available: true, summary: 's', installed_bytes: 7e9, download_bytes: 7e9, files: [] }],
              models: makeModels(), maps: [{ id: 'CA', title: 'California', available: true, installed_bytes: 1e9, download_bytes: 1e9, files: [] }] },
  current, found: [],
  recommend: { pack: 'small', ai: !gated, model: gated ? null : 'gemma-4-e4b', folder: '/x', why: 'Small is selected.' },
  job: null,
});
const ctx = vm.createContext({
  document: { querySelector: el, documentElement: { classList: { contains: () => false } } },
  location: { hash: '' }, navigator: { platform: 'Win32' }, CSS: { escape: s => s },
  Object, JSON, Promise, Set, Math, Number, String, Array, Error, Boolean, RegExp, isFinite,
  scrollTo() {}, addEventListener() {}, clearTimeout() {}, setTimeout: () => 1,
  fetch: async (url, opts) => {
    const name = url.replace('/api/setup/', ''), body = opts && opts.body ? JSON.parse(opts.body) : undefined;
    calls.push([name, body]);
    if (name === 'state') return { ok: true, status: 200, json: async () => state() };
    if (name === 'select-ai') { current.model = body.model; return { ok: true, status: 200, json: async () => ({ ok: true, model: body.model }) }; }
    if (name === 'start') return { ok: true, status: 200, json: async () => ({ id: 'j1', state: 'downloading', items: [] }) };
    return { ok: true, status: 200, json: async () => ({ supported: false }) };
  },
});
vm.runInContext(src, ctx);
(async () => {
  await new Promise(r => globalThis.setTimeout(r, 20));
  const gatedHtml = el('#main').innerHTML;
  const gatedRadios = el('#main').querySelectorAll('input[name=aiModel]');
  gated = false;
  els['#main'] = makeEl('#main');
  vm.runInContext(src, ctx);
  await new Promise(r => globalThis.setTimeout(r, 20));
  const chooseHtml = el('#main').innerHTML;
  const radios = el('#main').querySelectorAll('input[name=aiModel]');
  current = { folder: '/x/LastbookData', pack: 'small', model: 'gemma-4-e4b', models: ['gemma-4-e2b', 'gemma-4-e4b'], map: 'CA' };
  els['#main'] = makeEl('#main');
  vm.runInContext(src, ctx);
  await new Promise(r => globalThis.setTimeout(r, 20));
  const manageHtml = el('#main').innerHTML;
  console.log(JSON.stringify({
    gatedHtml,
    gatedRadios: gatedRadios.map(r => ({ value: r.value, checked: r.checked, disabled: r.disabled })),
    chooseHtml,
    radios: radios.map(r => ({ value: r.value, checked: r.checked, disabled: r.disabled })),
    manageHtml,
  }));
})();
"""
        r = subprocess.run([shutil.which('node'), '-e', script, str(ROOT / 'web' / 'setup.js')],
                           check=True, capture_output=True, text=True, encoding='utf-8')
        out = json.loads(r.stdout)
        # Gated default state: E2B and E4B disabled with provisional memory estimate & pending verification label
        self.assertIn('data-i18n="setup.provisionalMemory"', out['gatedHtml'])
        self.assertIn('(provisional estimate)', out['gatedHtml'])
        self.assertIn('data-i18n="setup.aiPendingVerification"', out['gatedHtml'])
        self.assertEqual(out['gatedRadios'], [
            {'value': 'gemma-4-e2b', 'checked': False, 'disabled': True},
            {'value': 'gemma-4-e4b', 'checked': False, 'disabled': True},
            {'value': 'gemma-4-26b-a4b', 'checked': False, 'disabled': True},
            {'value': '', 'checked': True, 'disabled': False},
        ])
        # Verified multi-tier state: E2B and E4B enabled with measured non-provisional memory labels
        self.assertIn('data-i18n="setup.suggestedWithModel"', out['chooseHtml'])
        self.assertIn('Suggested: Small with Gemma 4 E4B.', out['chooseHtml'])
        self.assertIn('data-i18n="setup.fitsThisComputer"', out['chooseHtml'])
        self.assertNotIn('data-i18n="setup.optional">Fits this computer', out['chooseHtml'])
        self.assertIn('data-i18n="setup.aboutMemory"', out['chooseHtml'])
        self.assertNotIn('(provisional estimate)', out['chooseHtml'])
        self.assertIn('data-i18n="setup.aiNeedsMemory"', out['chooseHtml'])
        self.assertIn('Needs about 20 GB of memory; this computer has 16 GB.', out['chooseHtml'])
        self.assertIn('data-i18n="setup.noLocalAi"', out['chooseHtml'])
        self.assertEqual(out['radios'], [
            {'value': 'gemma-4-e2b', 'checked': False, 'disabled': False},
            {'value': 'gemma-4-e4b', 'checked': True, 'disabled': False},
            {'value': 'gemma-4-26b-a4b', 'checked': False, 'disabled': True},
            {'value': '', 'checked': False, 'disabled': False},
        ])
        self.assertIn('data-i18n="setup.localAiNamed"', out['manageHtml'])
        self.assertIn('Local AI · Gemma 4 E4B', out['manageHtml'])
        self.assertIn('data-i18n="setup.active"', out['manageHtml'])
        self.assertIn('data-use-ai="gemma-4-e2b"', out['manageHtml'])
        self.assertIn('data-i18n="setup.useModel"', out['manageHtml'])


if __name__ == '__main__':
    unittest.main()
