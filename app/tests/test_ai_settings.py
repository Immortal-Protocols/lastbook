"""The AI's own settings (engine/setup/ai_settings.py): the file holds only what the person changed, and everything else follows
the environment variable or Lastbook's own value. The page's side, from the boxes to what is sent, is in setup_js_test.mjs.
The file is in a temporary folder. No model runs."""
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import assistant
import llm_local
from engine import paths
from engine.setup import ai_settings, api, install

ENV = ('SURVIVAL_REASONING_EFFORT', 'LASTBOOK_MODEL_DIR', 'LASTBOOK_AI_IDLE_S')
OWN = {'reasoning_effort': 'low', 'model_dir': None, 'idle_s': 900}


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.file = self.dir / 'derived' / 'llm' / 'config.json'
        for patch in (mock.patch.object(paths, 'DATA', self.dir), mock.patch.dict(os.environ)):
            patch.start()
            self.addCleanup(patch.stop)
        for name in ENV:
            os.environ.pop(name, None)

    def write(self, text):
        self.file.parent.mkdir(parents=True, exist_ok=True)
        self.file.write_text(text, encoding='utf-8')

    def kept(self):
        return json.loads(self.file.read_text(encoding='utf-8'))


class File(Base):
    def test_nothing_changed_follows_the_environment_then_lastbooks_own_value(self):
        self.assertEqual(ai_settings.state(self.dir), {'saved': {}, 'default': OWN})
        os.environ.update(SURVIVAL_REASONING_EFFORT='none', LASTBOOK_MODEL_DIR='/from/env', LASTBOOK_AI_IDLE_S='30')
        self.assertEqual(ai_settings.state(self.dir), {'saved': {}, 'default': {'reasoning_effort': 'none', 'model_dir': '/from/env', 'idle_s': 30}})
        self.assertEqual([ai_settings.get(k) for k in ai_settings.KEYS], ['none', '/from/env', 30])
        self.assertFalse(self.file.exists(), 'reading the settings wrote a file')
        for bad in ('', '0', 'soon', '-5'):
            os.environ['LASTBOOK_AI_IDLE_S'] = bad
            self.assertEqual(ai_settings.get('idle_s'), 900, bad)

    def test_a_save_writes_only_what_changed_and_none_takes_it_out_again(self):
        os.environ.update(SURVIVAL_REASONING_EFFORT='none', LASTBOOK_AI_IDLE_S='30')
        ai_settings.save(self.dir, {'idle_s': 60})
        self.assertEqual(self.kept(), {'idle_s': 60}, 'a value from the environment was written into the file')
        ai_settings.save(self.dir, {'model_dir': ' /models '})
        self.assertEqual(self.kept(), {'idle_s': 60, 'model_dir': '/models'})
        self.assertEqual(ai_settings.save(self.dir, {'idle_s': None})['saved'], {'model_dir': '/models'})
        self.assertEqual((self.kept(), ai_settings.get('idle_s')), ({'model_dir': '/models'}, 30))

    def test_a_value_that_does_not_work_changes_nothing(self):
        ai_settings.save(self.dir, {'idle_s': 60})
        for bad in ({'idle_s': 5}, {'idle_s': 10**400}, {'idle_s': '60'}, {'idle_s': True}, {'idle_s': 60.5}, {'model_dir': '  '}, {'model_dir': 5},
                    {'reasoning_effort': ''}, {'model_base': 'http://127.0.0.1:1'}, {'model_base': None}, {'model_dir': '/models', 'idle_s': 0}):
            with self.assertRaises(ValueError, msg=bad):
                ai_settings.save(self.dir, bad)
        self.assertEqual(self.kept(), {'idle_s': 60})

    def test_a_damaged_file_counts_as_nothing_changed(self):
        for text in ('{not json', '[1, 2]', '{"idle_s": "60", "model_dir": 5, "reasoning_effort": " "}'):
            self.write(text)
            self.assertEqual(ai_settings.state(self.dir)['saved'], {}, text)
            self.assertEqual(ai_settings.get('idle_s'), 900, text)

    def test_a_file_that_cannot_be_opened_is_not_replaced(self):
        self.write('{"model_dir": "/models"}')
        with mock.patch.object(Path, 'read_text', side_effect=PermissionError):
            self.assertEqual(ai_settings.get('idle_s'), 900)      # an answer goes on with the default
            for do in (lambda: ai_settings.state(self.dir), lambda: ai_settings.save(self.dir, {'idle_s': 60})):
                with self.assertRaises(OSError):
                    do()
        self.assertEqual(self.kept(), {'model_dir': '/models'})

    def test_an_upgraded_library_keeps_them(self):
        ai_settings.save(self.dir, {'idle_s': 60})
        install.carry_over(self.dir, self.dir / 'new')
        self.assertEqual(json.loads((self.dir / 'new' / 'derived' / 'llm' / 'config.json').read_text(encoding='utf-8')), {'idle_s': 60})


class InUse(Base):
    def test_the_model_server_is_asked_with_the_saved_thinking(self):
        def asked():
            with mock.patch.object(assistant, 'model_open', side_effect=OSError) as call:
                assistant._http_round([{'role': 'user', 'content': 'q'}], None, lambda: False, lambda t: None, lambda s: None)
            return json.loads(call.call_args.args[0].data)['reasoning_effort']
        self.assertEqual(asked(), 'low')
        ai_settings.save(self.dir, {'reasoning_effort': 'none'})
        self.assertEqual(asked(), 'none')

    def test_the_saved_folder_is_looked_in_first(self):
        os.environ['LASTBOOK_MODEL_DIR'] = '/from/env'
        self.assertEqual(llm_local.places()[0], Path('/from/env'))
        ai_settings.save(self.dir, {'model_dir': '~/models'})
        self.assertEqual(llm_local.places()[0], Path.home() / 'models')

    def test_the_local_ai_stops_after_the_saved_time(self):
        def stops(unused):
            local = llm_local.Local()
            local.state, local.last_used = 'ready', time.time() - unused
            with mock.patch.object(local, 'stop') as stop, mock.patch.object(llm_local.time, 'sleep', side_effect=[None, StopIteration]):
                with self.assertRaises(StopIteration):
                    local._idle_watch()
            return stop.called
        self.assertEqual((stops(120), stops(1000)), (False, True))
        ai_settings.save(self.dir, {'idle_s': 60})
        self.assertTrue(stops(120))
        ai_settings.save(self.dir, {'idle_s': 3600})
        self.assertFalse(stops(1000))


class Routes(Base):
    def setUp(self):
        super().setUp()
        self.local = mock.Mock(_started=True)
        self.setup = api.Setup('manage', self.dir / 'settings', self.dir, current=self.dir, llm_local=mock.Mock(LOCAL=self.local))

    def ask(self, method, body=None):
        return api.ROUTES[(method, 'ai-settings')](self.setup, body or {})

    def test_read_save_and_go_back(self):
        self.assertEqual(self.ask('GET'), {'saved': {}, 'default': OWN})
        self.assertEqual(self.ask('POST', {'reasoning_effort': 'high'})['saved'], {'reasoning_effort': 'high'})
        self.assertEqual(self.ask('GET')['saved'], {'reasoning_effort': 'high'})
        self.assertEqual(self.ask('POST', {'reasoning_effort': None}), {'saved': {}, 'default': OWN})

    def test_no_library_open_answers_nothing_and_writes_nothing(self):
        for mode in ('first-run', 'manage'):
            self.setup = api.Setup(mode, self.dir / 'settings', self.dir)
            self.assertEqual((self.ask('GET')['code'], self.ask('POST', {'idle_s': 60})['code']), ('nothing', 'nothing'), mode)
        self.assertFalse((self.dir / 'derived').exists())

    def test_they_are_kept_in_the_library_setup_has_open(self):
        self.setup.current = self.dir / 'open'
        self.assertEqual(self.ask('POST', {'idle_s': 60})['saved'], {'idle_s': 60})
        self.assertEqual(self.ask('GET')['saved'], {'idle_s': 60})
        self.assertTrue((self.dir / 'open' / 'derived' / 'llm' / 'config.json').is_file())
        self.assertFalse(self.file.exists())

    def test_what_went_wrong_is_said_and_nothing_is_saved(self):
        self.assertEqual(self.ask('POST', {'idle_s': 1})['code'], 'bad_request')
        self.assertFalse(self.file.exists())
        self.write('{"idle_s": 60}')
        with mock.patch.object(Path, 'read_text', side_effect=PermissionError):
            self.assertEqual((self.ask('GET')['code'], self.ask('POST', {'model_dir': '/models'})['code']), ('settings', 'settings'))
        self.assertEqual(self.kept(), {'idle_s': 60})

    def test_only_a_new_folder_is_searched_at_once(self):
        with mock.patch.object(api.threading, 'Thread') as thread:
            self.ask('GET')
            self.ask('POST', {'idle_s': 60})
            self.ask('POST', {'model_dir': '  '})
            thread.assert_not_called()
            self.ask('POST', {'model_dir': '/models'})
            self.ask('POST', {'model_dir': None})
            self.assertEqual([c.kwargs['target'] for c in thread.call_args_list], [self.local.discover] * 2)
            self.local._started = False      # the server version without the local AI
            self.ask('POST', {'model_dir': '/models'})
            self.assertEqual(thread.call_count, 2)


if __name__ == '__main__':
    unittest.main()
