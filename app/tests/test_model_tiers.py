"""Tests for multi-tier Gemma 4 local AI recommendation, memory judgement, and offline model switching."""
import hashlib
import importlib.util
import json
import shutil
import subprocess
import sys
import tempfile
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
        builder = _load_release_manifest()
        raw = {
            'version': 1,
            'published': '2026-12-29',
            'packs': [{
                'id': 'small', 'title': 'Small', 'summary': 'Essentials.', 'records': 10,
                'installed_bytes': 7_000_000_000, 'available': True,
                'files': [{'name': 'Lastbook-Small.zip', 'url': 'https://downloads.lastbook.org/Lastbook-Small.zip',
                           'size': 7_000_000_000, 'sha256': 'a' * 64, 'kind': 'zip'}],
            }],
            'models': builder.model_entries(),
            'maps': [],
        }
        validated = manifest.validate(raw, bundled=True)
        self.assertIsNotNone(validated)
        self.mf = manifest.Manifest(bundled=validated, remote=None)

    def setup_for(self, mode='first-run', current=None):
        return api.Setup(mode, self.settings, self.parent, current=current, manifest=self.mf, llm_local=False)

    def test_release_manifest_emits_all_three_pinned_gemma4_tiers(self):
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
        # Small pack needs 14 GB + 2 GB space margin = 16 GB. With 27 GB free and 5 GB margin (100 GB disk),
        # 11 GB is left after Small: 17 GB 26B does not fit on disk (17 + 5 = 22 > 11),
        # 5 GB E4B fits cleanly (4.98 + 5 = 9.98 <= 11)!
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
             'sha256': hashlib.sha256(self.b_e2b).hexdigest(), 'source': 's', 'memory_bytes': 3_886_738_272},
            {'id': 'gemma-4-e4b', 'title': 'Gemma 4 E4B', 'name': 'Gemma 4 E4B (test)', 'summary': 's2',
             'file': 'gemma-4-E4B-it-Q4_K_M.gguf', 'size': len(self.b_e4b),
             'sha256': hashlib.sha256(self.b_e4b).hexdigest(), 'source': 's', 'memory_bytes': 6_104_171_584},
            {'id': 'gemma-4-26b-a4b', 'title': 'Gemma 4 26B A4B', 'name': 'Gemma 4 26B A4B (test)', 'summary': 's3',
             'file': 'gemma-4-26B-A4B-it-UD-Q4_K_M.gguf', 'size': len(self.b_26b),
             'sha256': hashlib.sha256(self.b_26b).hexdigest(), 'source': 's', 'memory_bytes': 19_027_384_256},
        ]
        for p in (
            mock.patch.object(llm_local, 'STATE_FILE', self.dir / 'derived' / 'llm' / 'state.json'),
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

    def test_discover_falls_back_to_smaller_installed_model_when_larger_is_too_big(self):
        (self.models_dir / self.fake_specs[1]['file']).write_bytes(self.b_e4b)
        (self.models_dir / self.fake_specs[2]['file']).write_bytes(self.b_26b)
        local = llm_local.Local()
        local.runner = Path('fake-runner')
        with self._fake_measure(too_big_ids=('gemma-4-26b-a4b',)):
            local.discover()
        self.assertEqual(local.state, 'stopped')
        self.assertEqual(local.status()['id'], 'gemma-4-e4b')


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
                 'memory_bytes': 3_886_738_272, 'available': True},
                {'id': 'gemma-4-e4b', 'title': 'Gemma 4 E4B', 'summary': 'Balanced',
                 'file': 'e4b.gguf', 'url': 'https://huggingface.co/unsloth/x/resolve/' + '2' * 40 + '/e4b.gguf',
                 'size': len(self.b_e4b), 'sha256': hashlib.sha256(self.b_e4b).hexdigest(),
                 'memory_bytes': 6_104_171_584, 'available': True},
            ],
        }
        self.mf = manifest.Manifest(bundled=manifest.validate(raw, bundled=True), remote=None)

    def test_select_remove_and_check_multiple_installed_models(self):
        (self.lib / 'models' / 'e2b.gguf').write_bytes(self.b_e2b)
        (self.lib / 'models' / 'e4b.gguf').write_bytes(self.b_e4b)
        s = api.Setup('manage', self.settings, self.tmp, current=self.lib, manifest=self.mf, llm_local=False)
        with mock.patch.object(hardware, 'detect', return_value={
            'os': 'windows', 'arch': 'x64', 'ram_bytes': 16 * GiB, 'unified_memory': False, 'gpus': [],
            'disks': [{'path': str(self.tmp), 'free_bytes': 100 * GiB, 'total_bytes': 500 * GiB}],
        }):
            cur = s.current_info()
            self.assertEqual(cur['models'], ['gemma-4-e2b', 'gemma-4-e4b'])
            self.assertEqual(cur['model'], 'gemma-4-e4b')

            # Switch active model offline to E2B
            res = s.select_ai('gemma-4-e2b')
            self.assertEqual(res, {'ok': True, 'model': 'gemma-4-e2b'})
            self.assertEqual(s.current_info()['model'], 'gemma-4-e2b')
            self.assertEqual(s.current_info()['models'], ['gemma-4-e2b', 'gemma-4-e4b'])

            # Check now verifies BOTH installed model files
            job = s.start(check=True)
            self.assertEqual([(i['kind'], i['id']) for i in job['items']],
                             [('pack', 'small'), ('model', 'gemma-4-e2b'), ('model', 'gemma-4-e4b')])
            if s.thread:
                s.thread.join(10)
            done = s.public_job()
            self.assertEqual((done['state'], done['result']['model_ok'], done['result']['damaged']), ('done', True, 0))
            s.job = None

            # Removing E2B leaves E4B intact and makes E4B active again
            rm = s.remove_ai('gemma-4-e2b')
            self.assertEqual(rm['removed'], 'gemma-4-e2b')
            self.assertFalse((self.lib / 'models' / 'e2b.gguf').exists())
            self.assertTrue((self.lib / 'models' / 'e4b.gguf').is_file())
            self.assertEqual(s.current_info()['models'], ['gemma-4-e4b'])
            self.assertEqual(s.current_info()['model'], 'gemma-4-e4b')


@unittest.skipUnless(shutil.which('node'), 'needs Node')
class SetupUiModelTiers(unittest.TestCase):
    def test_choose_and_manage_screens_render_tiers_and_switch_models(self):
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
const models = [
  { id: 'gemma-4-e2b', title: 'Gemma 4 E2B', summary: 'Compact', file: 'e2b.gguf', size: 3.1e9, memory_bytes: 3.9e9, available: true },
  { id: 'gemma-4-e4b', title: 'Gemma 4 E4B', summary: 'Balanced', file: 'e4b.gguf', size: 5.0e9, memory_bytes: 6.1e9, available: true },
  { id: 'gemma-4-26b-a4b', title: 'Gemma 4 26B A4B', summary: 'Full', file: '26b.gguf', size: 17.0e9, memory_bytes: 19.0e9, available: true },
];
const ai_models = {
  'gemma-4-e2b': { fits: true, needs_bytes: 6.6e9, why: 'Fits' },
  'gemma-4-e4b': { fits: true, needs_bytes: 8.8e9, why: 'Fits' },
  'gemma-4-26b-a4b': { fits: false, needs_bytes: 21.7e9, why: 'Needs 21.7 GB; this computer has 16.0 GB.' },
};
let current = null;
const state = () => ({
  mode: current ? 'manage' : 'first-run',
  hardware: { ram_bytes: 16 * 1024 ** 3, unified_memory: false, gpus: [], disks: [{ path: '/x', free_bytes: 200e9, total_bytes: 500e9 }],
              ai: { fits: true, model: 'gemma-4-e4b', needs_bytes: 8.8e9 }, ai_models },
  manifest: { packs: [{ id: 'small', title: 'Small', available: true, summary: 's', installed_bytes: 7e9, download_bytes: 7e9, files: [] }],
              models, maps: [{ id: 'CA', title: 'California', available: true, installed_bytes: 1e9, download_bytes: 1e9, files: [] }] },
  current, found: [],
  recommend: { pack: 'small', ai: true, model: 'gemma-4-e4b', folder: '/x', why: 'Small is selected.' },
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
  const chooseHtml = el('#main').innerHTML;
  const radios = el('#main').querySelectorAll('input[name=aiModel]');
  // Switch to manage mode with two installed models
  current = { folder: '/x/LastbookData', pack: 'small', model: 'gemma-4-e4b', models: ['gemma-4-e2b', 'gemma-4-e4b'], map: 'CA' };
  // Reload in manage mode
  els['#main'] = makeEl('#main');
  vm.runInContext(src, ctx);
  await new Promise(r => globalThis.setTimeout(r, 20));
  const manageHtml = el('#main').innerHTML;
  console.log(JSON.stringify({
    chooseHtml,
    radios: radios.map(r => ({ value: r.value, checked: r.checked, disabled: r.disabled })),
    manageHtml,
  }));
})();
"""
        r = subprocess.run([shutil.which('node'), '-e', script, str(ROOT / 'web' / 'setup.js')],
                           check=True, capture_output=True, text=True, encoding='utf-8')
        out = json.loads(r.stdout)
        self.assertIn('Suggested: Small with Gemma 4 E4B.', out['chooseHtml'])
        self.assertIn('Needs 21.7 GB; this computer has 16.0 GB.', out['chooseHtml'])
        self.assertEqual(out['radios'], [
            {'value': 'gemma-4-e2b', 'checked': False, 'disabled': False},
            {'value': 'gemma-4-e4b', 'checked': True, 'disabled': False},
            {'value': 'gemma-4-26b-a4b', 'checked': False, 'disabled': True},
            {'value': '', 'checked': False, 'disabled': False},
        ])
        self.assertIn('Local AI · Gemma 4 E4B', out['manageHtml'])
        self.assertIn('Active', out['manageHtml'])
        self.assertIn('data-use-ai="gemma-4-e2b"', out['manageHtml'])


if __name__ == '__main__':
    unittest.main()
