"""The optional local AI: Gemma 4 26B A4B run on this computer by lastbook-llm, a program of ours that speaks only through pipes.

Nothing here opens a socket or reaches past this computer. The model is a file the person downloads from the website, outside the
app. Lastbook finds it inside the selected library or an explicitly configured model folder, checks the published file, asks llama.cpp
whether it fits this computer's memory, and starts it when someone asks a question. It stops after IDLE_STOP seconds unused,
when turned off, and when the app quits (the program leaves when its standard input closes).

assistant.py calls round() for each model turn, with OpenAI-shaped messages. This file turns them into Gemma 4's own prompt
format, sends that as segments (template markup, where special tokens count, or plain text, where they never do: a document
cannot start a turn of its own), and turns Gemma's tool calls back into the shape assistant.py already handles.
"""
import hashlib
import json
import os
import platform
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

from engine import paths

FILE = 'gemma-4-26B-A4B-it-UD-Q4_K_M.gguf'
SIZE = 16_947_541_728
SHA256 = 'f2c28b3dc4776931ac6f879e11f203dec637ea0f14267a86ec8f6165f63f293f'
NAME = 'Gemma 4 26B A4B (Unsloth 4-bit, UD-Q4_K_M)'
SOURCE = 'unsloth/gemma-4-26B-A4B-it-GGUF, revision c099eb48e663fd284577b04978a94ffccb261841'
# Conservative provisional memory estimates at --ctx 16384 (weights + 16K KV cache + compute buffer headroom),
# kept gated (available: False in packaging/release_manifest.py) until measured with lastbook-llm --ctx 16384 --measure:
PROVISIONAL_MEMORY_E2B = 4_800_000_000
PROVISIONAL_MEMORY_E4B = 7_500_000_000
MEASURED_MEMORY_26B = 18_160_150_464 + 867_233_792     # Mac Studio M3 Ultra, 12 Nov 2026, --ctx 16384: device_bytes + host_bytes
CTX = 16384               # tokens the model holds: the system prompt, sources, the conversation and the answer
RESERVE = 2.5 * 2**30     # memory left for the system and the rest of Lastbook beyond what llama.cpp measures for the model
IDLE_STOP = int(os.environ.get('LASTBOOK_AI_IDLE_S') or 15 * 60)   # seconds without a question before the model is stopped, to give its memory back
START_WAIT = 600          # longest a question waits for a load that has stopped getting further; each step forward starts the wait again

STATE_FILE = paths.DATA / 'derived' / 'llm' / 'state.json'   # where the file was found, its check, the chosen model, the on/off setting


def models():
    """Published Gemma 4 tiers in ascending size order. Reads FILE/SIZE/SHA256/NAME/SOURCE dynamically so single-model tests can patch them."""
    return [
        {'id': 'gemma-4-e2b', 'title': 'Gemma 4 E2B', 'name': 'Gemma 4 E2B (Unsloth 4-bit, Q4_K_M)',
         'summary': 'Compact and fast · for computers with 8 GB of memory or more.',
         'file': 'gemma-4-E2B-it-Q4_K_M.gguf', 'size': 3_106_738_272,
         'sha256': '740185b21d22ceb83a11c3aa62ad5842ef32c70f6096d756bbee85a1e4ec34b8',
         'source': 'unsloth/gemma-4-E2B-it-GGUF, revision 0314792d7f1f7e229411f620751375812bb9faf2',
         'memory_bytes': PROVISIONAL_MEMORY_E2B, 'memory_measured': False},
        {'id': 'gemma-4-e4b', 'title': 'Gemma 4 E4B', 'name': 'Gemma 4 E4B (Unsloth 4-bit, Q4_K_M)',
         'summary': 'Balanced quality and speed · for computers with 12 GB of memory or more.',
         'file': 'gemma-4-E4B-it-Q4_K_M.gguf', 'size': 4_977_171_584,
         'sha256': '85a896a047553e842f25297ee5b031d64ff30147d9c4af17b1e4b394cd1fab87',
         'source': 'unsloth/gemma-4-E4B-it-GGUF, revision bfc15c382204943c3a8fff0c750b94ae2364d7a3',
         'memory_bytes': PROVISIONAL_MEMORY_E4B, 'memory_measured': False},
        {'id': 'gemma-4-26b-a4b', 'title': 'Gemma 4 26B A4B', 'name': NAME,
         'summary': 'Strongest answers · for computers with 24 GB of memory or a large graphics card.',
         'file': FILE, 'size': SIZE, 'sha256': SHA256, 'source': SOURCE,
         'memory_bytes': MEASURED_MEMORY_26B, 'memory_measured': True},
    ]


def model_by_id(mid):
    return next((m for m in models() if m['id'] == mid), None)


def model_by_file(name):
    return next((m for m in models() if m['file'] == name), None)


def runner_path():
    exe = 'lastbook-llm.exe' if os.name == 'nt' else 'lastbook-llm'
    here = [paths.APP / 'llm' / exe]                         # in the packaged app
    if not paths.FROZEN:
        here.append(paths.APP / 'derived' / 'llm' / {'win32': 'bin-win', 'darwin': 'bin-mac'}.get(sys.platform, 'bin-linux') / exe)
    return next((p for p in here if p.is_file()), None)


def places():
    """The selected library and an explicitly configured model folder only."""
    out = [paths.DATA / 'models', paths.DATA]
    if os.environ.get('LASTBOOK_MODEL_DIR'):
        out.insert(0, Path(os.environ['LASTBOOK_MODEL_DIR']))
    seen, res = set(), []
    for p in out:
        k = str(p)
        if k not in seen:
            seen.add(k)
            res.append(p)
    return res


# ------------------------------------------------------------------------------------------------------ state on disk --
def _load():
    try:
        return json.loads(STATE_FILE.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}


def _save(d):
    try:
        STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = STATE_FILE.with_suffix('.tmp')
        tmp.write_text(json.dumps(d, indent=1), encoding='utf-8')
        os.replace(tmp, STATE_FILE)
    except OSError as e:
        print('local AI: could not save its state:', e, flush=True)


def _stamp(p):
    st = p.stat()
    return [str(p), st.st_size, st.st_mtime_ns]


def mark_checked(path, sha256, *, select=True):
    """For setup: it has just checked this file's SHA-256 while downloading it, so the AI need not read it again.
    sha256 is the digest setup computed; it must match one of the published model files, or nothing is recorded.
    select=False (used during Check/Repair) records the verified digest without changing the user's chosen model tier."""
    p = Path(path)
    spec = model_by_file(p.name)
    if not spec or p.stat().st_size != spec['size'] or str(sha256).lower() != spec['sha256']:
        raise ValueError('not the model file')
    stamp = _stamp(p)
    stop_old = False
    with LOCAL.lock:
        checked_files = LOCAL.saved.get('checked_files')
        if not isinstance(checked_files, dict):
            checked_files = {}
        prev_stamp = checked_files.get(p.name)
        checked_files[p.name] = stamp
        LOCAL.saved['checked_files'] = checked_files
        prev_id = (LOCAL.spec or {}).get('id')
        if select:
            LOCAL.saved['checked'] = stamp
            LOCAL.saved['model'] = spec['id']
            if prev_id != spec['id']:
                LOCAL._epoch += 1
                if LOCAL.state in ('ready', 'loading'):
                    stop_old = True
                elif LOCAL.state in ('checking', 'measuring'):
                    LOCAL.state, LOCAL.pct, LOCAL.message = ('absent' if LOCAL.enabled() else 'off'), None, ''
        else:
            if 'checked' not in LOCAL.saved:
                LOCAL.saved['checked'] = stamp
            if prev_id == spec['id'] and prev_stamp != stamp and LOCAL.state in ('ready', 'loading'):
                stop_old = True
        _save(LOCAL.saved)
    if stop_old:
        LOCAL.stop('switched to newly installed model' if select else 'repaired active model')


# ----------------------------------------------------------------------------------------------------------- the model --
class Local:
    """One model process at a time. States:
      off        turned off in the app
      absent     no model file found
      wrong      a file of that name that is not the published one
      checking   reading the file to check it (pct)
      measuring  asking llama.cpp how it fits this computer
      too_big    it does not fit this computer's memory
      stopped    found, checked and fits; it starts when someone asks
      loading    starting (pct)
      ready      answering
      error      the program failed (message)
    """

    def __init__(self):
        self.lock = threading.RLock()
        self.gen_lock = threading.Lock()       # one answer at a time: the model holds one conversation
        self._epoch = 0                        # bumped by every new selection, discovery or on/off toggle so stale work is discarded
        self.state, self.pct, self.message = 'absent', None, ''
        self.path, self.fit, self.ready_info = None, None, None
        self.spec = None
        self.installed = []
        self.proc, self.events, self.last_used = None, None, 0
        self.t_progress = 0       # when the load last got further (it started, or its percentage passed the furthest so far)
        self.furthest = 0         # the highest percentage this load has reported
        self.next_id = 0
        self.failed_loads = 0     # loads in a row that ended before the model was ready
        self.saved = _load()
        self.runner = runner_path()
        self._started = False

    def _current(self, epoch):
        return self._epoch == epoch and self.enabled()

    def _active_spec(self):
        return self.spec or model_by_id(self.saved.get('model')) or models()[-1]

    def _is_checked(self, p, stamp):
        if self.saved.get('checked') == stamp:
            return True
        cf = self.saved.get('checked_files')
        return isinstance(cf, dict) and cf.get(p.name) == stamp

    def _record_checked(self, p, stamp):
        self.saved['checked'] = stamp
        cf = self.saved.get('checked_files')
        if not isinstance(cf, dict):
            cf = {}
        cf[p.name] = stamp
        self.saved['checked_files'] = cf
        _save(self.saved)

    # -- what the app shows -----------------------------------------------------------------------------------------------
    def status(self):
        with self.lock:
            fit = self.fit or {}
            spec = self._active_spec()
            return {'id': spec['id'], 'title': spec['title'], 'name': spec['name'], 'file': spec['file'], 'size': spec['size'],
                    'selected': self.saved.get('model'), 'installed': list(self.installed),
                    'state': self.state, 'pct': self.pct, 'message': self.message,
                    'found_at': self.path and _folder_name(self.path), 'enabled': self.enabled(), 'runtime': bool(self.runner),
                    'needs_bytes': fit.get('needs'), 'ram_total': fit.get('ram_total'), 'placement': fit.get('placement'),
                    'load_s': (self.ready_info or {}).get('load_s'), 'places': [_folder_name(p) for p in places()[:6]]}

    def enabled(self):
        return self.saved.get('enabled', True)

    def available(self):
        """True when a question can be answered: running, or ready to start."""
        return self.enabled() and self.state in ('ready', 'stopped', 'loading')

    def _scan_installed(self):
        """Finds all valid-size model files across places(). Returns (found_by_id, wrong_tuple_or_None)."""
        known = models()
        found_by_id = {}
        wrong = None
        for folder in places():
            for spec in known:
                if spec['id'] in found_by_id:
                    continue
                p = folder / spec['file']
                try:
                    if not p.is_file():
                        continue
                    size = p.stat().st_size
                except OSError:
                    continue
                if size == spec['size']:
                    found_by_id[spec['id']] = (spec, p)
                elif wrong is None:
                    wrong = (spec, p, size)
        return found_by_id, wrong

    def refresh_installed(self, removed_file=None, *, clear_active=False, next_model=None):
        """Refreshes the installed-model list after a model file is removed, updating or clearing the active selection synchronously."""
        found_by_id, _ = self._scan_installed()
        with self.lock:
            self.installed = [{'id': s['id'], 'title': s['title'], 'name': s['name'], 'file': s['file'], 'size': s['size']}
                              for s in models() if s['id'] in found_by_id]
            dirty = False
            if removed_file and isinstance(self.saved.get('checked_files'), dict) and removed_file in self.saved['checked_files']:
                self.saved['checked_files'].pop(removed_file, None)
                dirty = True
            if next_model and next_model in found_by_id:
                self._epoch += 1
                spec, path = found_by_id[next_model]
                self.spec = spec
                self.path = path
                self.fit = None
                self.ready_info = None
                self.state, self.pct, self.message = ('absent' if self.enabled() else 'off'), None, ''
                if self.saved.get('model') != next_model:
                    self.saved['model'] = next_model
                    dirty = True
            elif clear_active:
                self._epoch += 1
                self.spec = None
                self.path = None
                self.fit = None
                self.ready_info = None
                self.state, self.pct, self.message = ('absent' if self.enabled() else 'off'), None, ''
                if 'model' in self.saved:
                    self.saved.pop('model', None)
                    dirty = True
            if dirty:
                _save(self.saved)

    def select_model(self, model_id, *, sync=False):
        """Switches the preferred local AI model among installed tiers, invalidating any in-flight check or measurement."""
        spec = model_by_id(model_id)
        if not spec:
            raise ValueError('unknown model')
        found_by_id, _ = self._scan_installed()
        if spec['id'] not in found_by_id:
            raise FileNotFoundError(f'{spec["title"]} is not installed in this library.')
        with self.lock:
            self._epoch += 1
            epoch = self._epoch
            self.saved['model'] = spec['id']
            _save(self.saved)
            proc, self.proc = self.proc, None
            self.spec = spec
            self.path = found_by_id[spec['id']][1]
            self.fit = None
            self.ready_info = None
            self.installed = [{'id': s['id'], 'title': s['title'], 'name': s['name'], 'file': s['file'], 'size': s['size']}
                              for s in models() if s['id'] in found_by_id]
            on = self.enabled()
            self.state, self.pct, self.message = ('absent' if on else 'off'), None, ''
        self._finish_stop(proc, 'switched model')
        if on:
            if sync:
                self._discover(epoch, strict_selected=True)
            else:
                threading.Thread(target=self._discover, args=(epoch, True), daemon=True, name='local-ai-switch').start()
        return self.status()

    # -- finding and checking the file ------------------------------------------------------------------------------------
    def start_background(self):
        if self._started:
            return
        self._started = True
        import atexit
        atexit.register(self.stop, 'Lastbook is closing')   # and if Lastbook dies instead, the closed pipe ends the program
        threading.Thread(target=self.discover, daemon=True, name='local-ai-find').start()
        threading.Thread(target=self._idle_watch, daemon=True, name='local-ai-idle').start()

    def discover(self):
        """Find the file, check it if it has not been checked as it is now, measure the fit. Safe to call again (Look again)."""
        with self.lock:
            if self.state in ('checking', 'measuring', 'loading', 'ready'):
                return
            if not self.enabled():
                self.state, self.message = 'off', ''
                return
            self._epoch += 1
            epoch = self._epoch
            if not self.runner:
                self.state, self.message = 'error', 'This copy of Lastbook has no local AI runtime.'
                return
            self.state, self.pct, self.message = 'absent', None, ''
        self._discover(epoch, strict_selected=False)

    def _discover(self, epoch, strict_selected=False):
        with self.lock:
            if not self._current(epoch):
                return
            if not self.runner:
                self.state, self.message = 'error', 'This copy of Lastbook has no local AI runtime.'
                return
        found_by_id, wrong = self._scan_installed()
        installed = [{'id': s['id'], 'title': s['title'], 'name': s['name'], 'file': s['file'], 'size': s['size']}
                     for s in models() if s['id'] in found_by_id]
        with self.lock:
            if not self._current(epoch):
                return
            self.installed = installed
            pref = self.saved.get('model')
        if not found_by_id:
            with self.lock:
                if not self._current(epoch):
                    return
                if wrong:
                    spec, p, size = wrong
                    done = size < spec['size']
                    self.spec = spec
                    self.state = 'wrong'
                    self.message = (f'The file in {_folder_name(p)} is {_gb(size)} of {_gb(spec["size"])}. ' +
                                    ('The download may not have finished.' if done else 'It is not the file Lastbook expects.'))
                else:
                    self.state = 'absent'
            return
        # On an explicit user selection (strict_selected=True), measure only that chosen model so `selected` and `id` never diverge.
        # On automatic discovery (startup, Look again, or a copied library), try the saved model first and fall back from strongest
        # to smallest if it exceeds this computer's memory, updating `saved['model']` to match the active fallback model.
        ordered = []
        if pref in found_by_id:
            ordered.append(found_by_id[pref])
        if not (strict_selected and ordered):
            for s in reversed(models()):
                if s['id'] in found_by_id and s['id'] != pref:
                    ordered.append(found_by_id[s['id']])
        for spec, found in ordered:
            with self.lock:
                if not self._current(epoch):
                    return
                checked = self._is_checked(found, _stamp(found))
            if not checked:
                if not self._check(found, spec, epoch=epoch):
                    with self.lock:
                        if not self._current(epoch):
                            return
                    continue
                with self.lock:
                    if not self._current(epoch):
                        return
                    self._record_checked(found, _stamp(found))
            with self.lock:
                if not self._current(epoch):
                    return
                self.spec = spec
                self.path = found
            self._measure(spec, epoch=epoch, model_path=found)
            with self.lock:
                if not self._current(epoch):
                    return
                if self.state == 'stopped':
                    if self.saved.get('model') != spec['id']:
                        self.saved['model'] = spec['id']
                        _save(self.saved)
                    return
        with self.lock:
            if self._current(epoch) and self.spec and self.saved.get('model') != self.spec['id']:
                self.saved['model'] = self.spec['id']
                _save(self.saved)

    def _check(self, p, spec=None, *, epoch=None):
        spec = spec or self.spec or model_by_file(Path(p).name) or models()[-1]
        with self.lock:
            if epoch is None:
                epoch = self._epoch
            if not self._current(epoch):     # turned off or superseded since discover began
                return False
            self.spec = spec
            self.state, self.pct, self.message = 'checking', 0, ''
        h = hashlib.sha256()
        done = 0
        try:
            with open(p, 'rb') as f:
                while chunk := f.read(8 * 2**20):
                    if self._epoch != epoch or not self.enabled():
                        return False
                    h.update(chunk)
                    done += len(chunk)
                    with self.lock:
                        if not self._current(epoch):
                            return False
                        self.pct = int(done * 100 / spec['size'])
        except OSError as e:
            with self.lock:
                if self._current(epoch):
                    self.state, self.pct, self.message = 'wrong', None, f'Lastbook could not read the model file ({type(e).__name__}).'
            return False
        if h.hexdigest() != spec['sha256']:
            with self.lock:
                if self._current(epoch):
                    self.state, self.pct = 'wrong', None
                    self.message = f'The file in {_folder_name(p)} has the right size but different contents. Download it again.'
            return False
        with self.lock:
            return self._current(epoch)

    def _measure(self, spec=None, *, epoch=None, model_path=None):
        """llama.cpp's fitting decides where each part of the model goes; this then checks the whole fits this computer."""
        spec = spec or self._active_spec()
        with self.lock:
            if epoch is None:
                epoch = self._epoch
            if not self._current(epoch):
                return
            target_path = model_path or self.path
            self.spec = spec
            self.state, self.pct, self.message = 'measuring', None, ''
            argv = self._argv(['--measure'], model_path=target_path)
        try:
            out = subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True, timeout=180, **_quiet())
            fit = next((json.loads(l) for l in out.stdout.decode('utf-8', 'replace').splitlines() if l.startswith('{"ev":"fit"')), None)
        except (OSError, subprocess.SubprocessError, ValueError) as e:
            fit, out = None, None
            print('local AI: measuring failed:', type(e).__name__, e, flush=True)
        with self.lock:
            if not self._current(epoch):
                return
            if not fit:
                self.state, self.message = 'error', 'The local AI program could not read the model file.'
                if out is not None:
                    print('local AI: measure output:', out.stdout[-2000:], out.stderr[-3000:], flush=True)
                return
            self.spec = spec
            if target_path is not None:
                self.path = target_path
            self.fit = judge(fit, model_size=spec['size'])
            print('local AI: fit', json.dumps(self.fit), flush=True)
            if self.fit['fits']:
                self.state, self.message = 'stopped', ''
            else:
                self.state, self.message = 'too_big', self.fit['why']

    def _argv(self, extra=(), *, model_path=None):
        threads = max(4, min(16, (os.cpu_count() or 8) // 2))   # about the number of performance cores; more only contend
        return [str(self.runner), '--model', str(model_path or self.path), '--ctx', str(CTX), '--threads', str(threads), *extra]

    # -- running ----------------------------------------------------------------------------------------------------------
    def ensure_running(self, on_wait=None, cancelled=lambda: False):
        """Starts the model if it is stopped and waits until it is ready. Returns None when ready, else a sentence why not."""
        with self.lock:
            if not self.enabled():
                return 'The local AI is turned off.'
            if self.state == 'ready' and self.proc and self.proc.poll() is None:
                self.last_used = time.time()
                return None
            if self.state not in ('stopped', 'loading', 'error') or not self.path or not (self.fit or {}).get('fits'):
                return self.message or 'The local AI is not set up on this computer.'
            if self.state != 'loading':
                self._spawn()
        t0 = time.time()
        # Progress is timestamped by the reader under the same lock. Check the
        # deadline and stop atomically so progress at the boundary cannot be lost.
        with self.lock:
            waiting_for = self.proc
        while True:
            with self.lock:
                if self.proc is not waiting_for:
                    return self.message or 'The local AI start was interrupted.'
                if self.state == 'ready':
                    self.last_used = time.time()
                    return None
                if self.state != 'loading':
                    return self.message or 'The local AI did not start.'
                if time.time() - max(t0, self.t_progress) >= START_WAIT:
                    # Detach atomically with the deadline check, then let the
                    # potentially slow child shutdown happen outside this lock.
                    timed_out_proc, self.proc = self.proc, None
                    self.state, self.pct, self.message = 'stopped', None, ''
                else:
                    timed_out_proc = None
                    pct = self.pct
            if timed_out_proc is not None:
                self._finish_stop(timed_out_proc, 'took too long to start')
                return 'The local AI took too long to start.'
            if cancelled():
                return 'stopped'
            if on_wait:
                on_wait(pct)
            time.sleep(0.25)

    def _spawn(self):
        import queue
        self.state, self.pct, self.message = 'loading', None, ''
        logs = paths.DATA / 'derived' / 'logs'
        logs.mkdir(parents=True, exist_ok=True)
        err = open(logs / 'local-ai.log', 'ab')
        err.write(f'\n--- {time.strftime("%Y-%m-%d %H:%M:%S")} start\n'.encode())
        err.flush()
        self.proc = subprocess.Popen(self._argv(), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=err, bufsize=0, **_quiet())
        _tie_to_this_process(self.proc)
        err.close()
        self.events = queue.Queue()
        self.t_spawn = self.t_progress = time.time()
        self.furthest = 0
        threading.Thread(target=self._read, args=(self.proc, self.events), daemon=True, name='local-ai-read').start()

    def _read(self, proc, events):
        for raw in proc.stdout:
            try:
                ev = json.loads(raw)
            except ValueError:
                continue
            kind = ev.get('ev')
            if kind == 'progress':
                with self.lock:
                    if self.proc is proc:
                        p = ev.get('p')
                        # Only a figure past the furthest so far counts, so the wait has an end: the same figure again,
                        # or a lower one and then the old one (20, 19, 20), is not a step forward.
                        if isinstance(p, (int, float)) and not isinstance(p, bool) and p > self.furthest:
                            self.furthest, self.t_progress = p, time.time()
                        self.pct = p
            elif kind == 'ready':
                with self.lock:
                    if self.proc is proc:
                        self.state, self.pct = 'ready', None
                        self.failed_loads = 0
                        self.ready_info = dict(ev, load_s=round(time.time() - self.t_spawn, 1))
                        self.last_used = time.time()
                        print('local AI: ready', json.dumps(self.ready_info), flush=True)
            elif kind == 'fit':
                pass
            elif kind == 'error' and ev.get('id') is None:
                with self.lock:
                    if self.proc is proc and self.state == 'loading':
                        self.state, self.message = 'error', _plain_error(ev)
                events.put(ev)
            else:
                events.put(ev)
        code = proc.wait()
        events.put({'ev': 'exit', 'code': code})
        with self.lock:
            if self.proc is proc:
                self.proc = None
                print(f'local AI: the program ended with code {code}', flush=True)
                if self.state == 'ready':      # it was answering or waiting: the next question starts it again
                    self.state, self.message = 'stopped', ''
                elif self.state == 'loading':
                    self.failed_loads += 1
                    if self.failed_loads < 2:  # once may be chance (it was stopped from outside): the next question tries again
                        self.state, self.message = 'stopped', ''
                    else:                      # twice in a row: it would fail the same way again
                        self.state = 'error'
                        self.message = self.message or 'The local AI could not start. Look again after closing other programs.'

    def stop(self, why=''):
        with self.lock:
            proc, self.proc = self.proc, None
            if self.state in ('ready', 'loading', 'error') and self.path and (self.fit or {}).get('fits'):
                self.state, self.pct = 'stopped', None
                self.message = ''
        self._finish_stop(proc, why)

    @staticmethod
    def _finish_stop(proc, why=''):
        if proc and proc.poll() is None:
            print(f'local AI: stopping ({why or "asked"})', flush=True)
            try:
                proc.stdin.write(b'{"op":"quit"}\n')
                proc.stdin.close()
                proc.wait(10)
            except (OSError, subprocess.TimeoutExpired, ValueError):
                proc.kill()

    def set_enabled(self, on):
        with self.lock:
            self._epoch += 1
            self.saved['enabled'] = bool(on)
            _save(self.saved)
            if on and self.state == 'off':
                self.state = 'absent'
        if on:
            threading.Thread(target=self.discover, daemon=True).start()
        else:
            self.stop('turned off')
            with self.lock:
                if not self.enabled():
                    self.state, self.pct, self.message = 'off', None, ''

    def _idle_watch(self):
        while True:
            time.sleep(min(30, IDLE_STOP / 4))
            with self.lock:
                idle = self.state == 'ready' and not self.gen_lock.locked() and time.time() - self.last_used > IDLE_STOP
            if idle:
                self.stop(f'not used for {IDLE_STOP} s')

    # -- one model turn ---------------------------------------------------------------------------------------------------
    def generate(self, segments, max_tokens, cancelled, on_text):
        """Streams one answer. on_text(piece). Returns the 'done' event, or raises RuntimeError with a plain sentence."""
        with self.gen_lock:
            with self.lock:
                proc, events = self.proc, self.events
                if not proc or self.state != 'ready':
                    raise RuntimeError(self.message or 'The local AI is not running.')
                self.next_id += 1
                rid = self.next_id
                self.last_used = time.time()
            while not events.empty():       # anything left from an answer that was stopped
                events.get_nowait()
            req = {'op': 'gen', 'id': rid, 'segments': segments, 'max_tokens': max_tokens, 'temp': 0.2, 'top_k': 64, 'top_p': 0.95,
                   'min_p': 0.05, 'seed': 1234 + rid, 'stop': ['<|tool_response>']}
            try:
                proc.stdin.write((json.dumps(req, ensure_ascii=False) + '\n').encode('utf-8'))
            except OSError:
                raise RuntimeError('The local AI stopped unexpectedly. Ask again to restart it.')
            sent_cancel = False
            import queue
            while True:
                if cancelled() and not sent_cancel:
                    sent_cancel = True
                    try:
                        proc.stdin.write(b'{"op":"cancel"}\n')
                    except OSError:
                        pass
                try:
                    ev = events.get(timeout=0.2)
                except queue.Empty:
                    continue
                kind = ev.get('ev')
                if kind == 'exit':
                    raise RuntimeError('The local AI stopped unexpectedly. Ask again to restart it.')
                if ev.get('id') != rid:
                    continue
                if kind == 'tok':
                    on_text(ev['t'])
                elif kind == 'done':
                    self.last_used = time.time()
                    return ev
                elif kind == 'error':
                    raise RuntimeError(_plain_error(ev))


LOCAL = Local()


def _apple_silicon_linux(tree='/proc/device-tree'):
    """True on Apple silicon running Linux, where the graphics share the computer's one memory as they do on a Mac: an ARM
    processor, and the kernel's device tree names the maker ("apple,t8103"). No device tree means some other computer. The
    check itself lives in engine/setup/hardware.py (setup reads the model name from the same tree), read here so the AI
    runner's fit and setup's hardware picture answer this one question identically."""
    if platform.machine() not in ('aarch64', 'arm64'):
        return False
    try:
        from engine.setup import hardware
        return hardware._apple_silicon_linux(tree) is not None
    except Exception:
        try:
            return any(c.startswith(b'apple,') for c in (Path(tree) / 'compatible').read_bytes().split(b'\0'))
        except OSError:
            return False


def judge(fit, model_size=None):
    """Does the whole of it fit this computer? llama.cpp's fit places the model on the graphics memory it finds and counts
    the rest as the computer's own memory, which it takes to be unlimited. So the computer's own memory is checked here:
    on a Mac the two are one memory; on Windows the part placed on the graphics card is not in it."""
    total = fit.get('ram_total') or 0
    dev, host = fit.get('device_bytes') or 0, fit.get('host_bytes') or 0
    devices = [m for m in fit.get('memory') or [] if m.get('kind') == 'device']
    unified = sys.platform == 'darwin' or _apple_silicon_linux()
    file_size = SIZE if model_size is None else int(model_size)
    # Windows: weights left in the mapped file (not on a graphics card, not repacked) are outside llama.cpp's count, yet in use
    # while answering. Measured with no GPU: the fit said 9.6 GB, the program held 16.5 to 26 GB.
    mapped = 0 if unified else max(0, file_size - sum(m.get('model') or 0 for m in fit.get('memory') or []))
    in_ram = dev + host if unified else host + mapped
    needs = in_ram + RESERVE
    placement = [{'device': m.get('desc') or m.get('name'), 'bytes': m['model'] + m['context'] + m['compute'], 'free': m.get('free')} for m in devices]
    placement.append({'device': 'memory' if unified else 'computer memory', 'bytes': host + mapped})
    out = {'status': fit.get('status'), 'ram_total': total, 'device_bytes': dev, 'host_bytes': host, 'needs': int(needs),
           'model_bytes': dev + host, 'placement': placement, 'host_overrides': fit.get('host_overrides'), 'n_gpu_layers': fit.get('n_gpu_layers')}
    if fit.get('status') != 'fits':
        out['fits'] = False
        out['why'] = 'The model does not fit this computer’s graphics memory together with its own memory.'
    elif total and needs > total:
        out['fits'] = False
        # Say the whole need, so it can be held against what the computer has: "needs 14.9 GB ... has 17.2 GB" read as a fit (#112).
        out['why'] = (f'The local AI needs about {_gb(needs)} of memory: {_gb(in_ram)} for the model and {_gb(RESERVE)} for everything else. '
                      f'This computer has {_gb(total)}.')
    else:
        out['fits'] = True
    return out


# ------------------------------------------------------------------------------------------------- Gemma 4 prompt format --
Q = '<|"|>'


def _arg(v):
    """format_argument from the model's chat template, for values the app writes (tool calls it saw and parsed)."""
    if v is None:
        return [['null', True]]
    if isinstance(v, bool):
        return [['true' if v else 'false', True]]
    if isinstance(v, str):
        return [[Q, True], [v, False], [Q, True]]
    if isinstance(v, (int, float)):
        return [[str(v), True]]
    if isinstance(v, dict):
        out, first = [['{', True]], True
        for k in sorted(v):
            out += ([] if first else [[',', True]]) + [[k + ':', True]] + _arg(v[k])
            first = False
        return out + [['}', True]]
    if isinstance(v, (list, tuple)):
        out = [['[', True]]
        for i, x in enumerate(v):
            out += ([[',', True]] if i else []) + _arg(x)
        return out + [[']', True]]
    return [[str(v), False]]


def _params(props, required):
    out = []
    for i, key in enumerate(sorted(props)):
        v = props[key]
        s = (',' if i else '') + key + ':{'
        parts = []
        if v.get('description'):
            parts.append(f'description:{Q}{v["description"]}{Q}')
        t = str(v.get('type', '')).upper()
        if t == 'STRING' and v.get('enum'):
            parts.append('enum:[' + ','.join(f'{Q}{e}{Q}' for e in v['enum']) + ']')
        elif t == 'ARRAY' and isinstance(v.get('items'), dict) and v['items']:
            items = []
            for ik in sorted(v['items']):
                iv = v['items'][ik]
                if iv is None:
                    continue
                items.append(f'type:{Q}{str(iv).upper()}{Q}' if ik == 'type' else f'{ik}:{iv}')
            parts.append('items:{' + ','.join(items) + '}')
        parts.append(f'type:{Q}{t}{Q}')
        out.append(s + ','.join(parts) + '}')
    return ''.join(out)


def declaration(tool):
    f = tool['function']
    p = f.get('parameters') or {}
    s = f'declaration:{f["name"]}{{description:{Q}{f["description"]}{Q}'
    if p:
        s += ',parameters:{'
        if p.get('properties'):
            s += 'properties:{' + _params(p['properties'], p.get('required') or []) + '},'
        if p.get('required'):
            s += 'required:[' + ','.join(f'{Q}{r}{Q}' for r in p['required']) + '],'
        if p.get('type'):
            s += f'type:{Q}{p["type"].upper()}{Q}}}'
    return s + '}'


def render(msgs, tools):
    """OpenAI-shaped messages to Gemma 4 segments, as the model's chat template lays them out, with thinking off.
    System messages before the model's first reply in this turn go together at the top, as the evaluation gave them:
    instructions, then the sources, then the question."""
    last_user = max((i for i, m in enumerate(msgs) if m['role'] == 'user'), default=-1)
    first_reply = next((i for i, m in enumerate(msgs) if i > last_user and m['role'] in ('assistant', 'tool')), len(msgs))
    top = [m for i, m in enumerate(msgs) if m['role'] == 'system' and i < first_reply]
    rest = [m for i, m in enumerate(msgs) if not (m['role'] == 'system' and i < first_reply)]
    seg = [['<|turn>system\n', True]]
    seg.append(['\n\n'.join(_text(m).strip() for m in top), False])
    for t in tools or []:
        seg += [['<|tool>', True], [declaration(t), True], ['<tool|>', True]]
    seg.append(['<turn|>\n', True])
    i = 0
    open_model = False      # inside a model turn that continues after tool responses
    while i < len(rest):
        m = rest[i]
        role = m['role']
        if role == 'assistant':
            if not open_model:
                seg.append(['<|turn>model\n', True])
            for c in m.get('tool_calls') or []:
                f = c['function']
                args = f.get('arguments')
                if isinstance(args, str):
                    try:
                        args = json.loads(args or '{}')
                    except ValueError:
                        args = {}
                seg += [['<|tool_call>call:' + f['name'] + '{', True]]
                for j, k in enumerate(sorted(args or {})):
                    seg += ([[',', True]] if j else []) + [[k + ':', True]] + _arg(args[k])
                seg.append(['}<tool_call|>', True])
            j = i + 1
            names = {c.get('id'): c['function']['name'] for c in m.get('tool_calls') or []}
            had_tools = False
            while j < len(rest) and rest[j]['role'] == 'tool':
                t = rest[j]
                name = names.get(t.get('tool_call_id'), 'unknown')
                seg += [['<|tool_response>response:' + name + '{value:' + Q, True], [_text(t), False], [Q + '}<tool_response|>', True]]
                had_tools = True
                j += 1
            content = _strip_thinking(_text(m)) if m.get('content') else ''
            if content:
                seg.append([content, False])
            nxt = rest[j]['role'] if j < len(rest) else None
            if had_tools and not content and nxt is None:
                open_model = True          # the answer continues in this same turn
            elif nxt == 'assistant' and (not m.get('tool_calls') or had_tools):
                open_model = True
            else:
                seg.append(['<turn|>\n', True])
                open_model = False
            i = j
            continue
        if role == 'tool':        # a tool answer with no call before it: keep it as plain context
            seg += [['<|turn>user\n', True], [_text(m).strip(), False], ['<turn|>\n', True]]
        else:
            seg += [['<|turn>' + role + '\n', True], [_text(m).strip(), False], ['<turn|>\n', True]]
        open_model = False
        i += 1
    if not open_model:
        seg.append(['<|turn>model\n<|channel>thought\n<channel|>', True])
    return seg


def _text(m):
    c = m.get('content')
    if isinstance(c, str):
        return c
    if isinstance(c, list):
        return ' '.join(p.get('text', '') for p in c if isinstance(p, dict) and p.get('type') == 'text')
    return ''


def _strip_thinking(text):
    return re.sub(r'<\|channel>.*?<channel\|>', '', text, flags=re.S).strip()


def size_of(segments):
    """A rough count of tokens, on the high side: about 3.2 characters a token for English text."""
    return sum(len(s) for s, _ in segments) / 3.2 + 8 * len(segments)


# ------------------------------------------------------------------------------------------------- Gemma's tool calls --
CALL = re.compile(r'<\|tool_call>call:([A-Za-z_][\w.-]*)\{(.*?)\}<tool_call\|>', re.S)


def parse_calls(text):
    """(text before the first call, [(name, arguments dict)]) from what the model wrote."""
    calls = []
    for m in CALL.finditer(text):
        try:
            args = _Args(m.group(2)).obj_body()
        except ValueError:
            args = {}
        calls.append((m.group(1), args))
    cut = text.find('<|tool_call>')
    return (text if cut < 0 else text[:cut]), calls


class _Args:
    """Reads Gemma's argument notation: key:value pairs, strings between <|"|> marks, numbers, true/false/null, [..] and {..}."""

    def __init__(self, s):
        self.s, self.i = s, 0

    def ws(self):
        while self.i < len(self.s) and self.s[self.i] in ' \n\t\r':
            self.i += 1

    def obj_body(self, end=None):
        out = {}
        while True:
            self.ws()
            if self.i >= len(self.s) or (end and self.s[self.i] == end):
                return out
            if self.s.startswith(Q, self.i):
                key = self.string()
            else:
                k = re.compile(r'[A-Za-z_][\w-]*').match(self.s, self.i)
                if not k:
                    raise ValueError(self.s[self.i:self.i + 20])
                key, self.i = k.group(0), k.end()
            self.ws()
            if not self.s.startswith(':', self.i):
                raise ValueError('no colon')
            self.i += 1
            out[key] = self.value()
            self.ws()
            if self.s.startswith(',', self.i):
                self.i += 1

    def string(self):
        self.i += len(Q)
        j = self.s.find(Q, self.i)
        if j < 0:
            raise ValueError('open string')
        v, self.i = self.s[self.i:j], j + len(Q)
        return v

    def value(self):
        self.ws()
        s = self.s
        if s.startswith(Q, self.i):
            return self.string()
        if s.startswith('{', self.i):
            self.i += 1
            v = self.obj_body('}')
            self.i += 1
            return v
        if s.startswith('[', self.i):
            self.i += 1
            out = []
            while True:
                self.ws()
                if s.startswith(']', self.i):
                    self.i += 1
                    return out
                out.append(self.value())
                self.ws()
                if s.startswith(',', self.i):
                    self.i += 1
        m = re.compile(r'[^,}\]]+').match(s, self.i)
        if not m:
            raise ValueError('no value')
        self.i = m.end()
        w = m.group(0).strip()
        if w in ('true', 'false'):
            return w == 'true'
        if w == 'null':
            return None
        try:
            return int(w)
        except ValueError:
            try:
                return float(w)
            except ValueError:
                return w.strip('"')


# ------------------------------------------------------------------------------------------------------------ helpers --
def _gb(n):
    return f'{n / 1e9:.1f} GB'


def _folder_name(p):
    p = Path(p)
    home = Path.home()
    folder = p.parent if p.suffix == '.gguf' else p
    try:
        rel = folder.relative_to(home)
        return str(rel) if str(rel) != '.' else 'your home folder'
    except ValueError:
        return folder.name or str(folder)


def _plain_error(ev):
    code = ev.get('code')
    return {'too_long': 'The question and its sources were too long for the local AI. Start a new chat or ask a shorter question.',
            'load': 'The local AI could not load the model file.',
            'context': 'There was not enough free memory to start the local AI. Close other programs and ask again.',
            'model_file': 'The local AI could not read the model file.'}.get(code, ev.get('msg') or 'The local AI failed.')


def _quiet():
    """No console window for the program on Windows."""
    return {'creationflags': 0x08000000} if os.name == 'nt' else {}     # CREATE_NO_WINDOW


_job = None


def _tie_to_this_process(proc):
    """Windows: the program goes when Lastbook goes, even if Lastbook is killed (a job object that kills on close).
    On a Mac it leaves when its standard input closes, which happens when Lastbook ends for any reason."""
    global _job
    if os.name != 'nt':
        return
    try:
        import ctypes
        from ctypes import wintypes
        k32 = ctypes.windll.kernel32
        k32.CreateJobObjectW.restype = wintypes.HANDLE
        k32.OpenProcess.restype = wintypes.HANDLE
        if _job is None:
            job = k32.CreateJobObjectW(None, None)

            class LIMIT(ctypes.Structure):
                _fields_ = [('PerProcessUserTimeLimit', ctypes.c_int64), ('PerJobUserTimeLimit', ctypes.c_int64), ('LimitFlags', wintypes.DWORD),
                            ('MinimumWorkingSetSize', ctypes.c_size_t), ('MaximumWorkingSetSize', ctypes.c_size_t), ('ActiveProcessLimit', wintypes.DWORD),
                            ('Affinity', ctypes.c_size_t), ('PriorityClass', wintypes.DWORD), ('SchedulingClass', wintypes.DWORD)]

            class IO(ctypes.Structure):
                _fields_ = [(n, ctypes.c_uint64) for n in ('a', 'b', 'c', 'd', 'e', 'f')]

            class EXT(ctypes.Structure):
                _fields_ = [('Basic', LIMIT), ('Io', IO), ('ProcessMemoryLimit', ctypes.c_size_t), ('JobMemoryLimit', ctypes.c_size_t),
                            ('PeakProcessMemoryUsed', ctypes.c_size_t), ('PeakJobMemoryUsed', ctypes.c_size_t)]
            info = EXT()
            info.Basic.LimitFlags = 0x2000      # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            k32.SetInformationJobObject(wintypes.HANDLE(job), 9, ctypes.byref(info), ctypes.sizeof(info))
            _job = job
        h = k32.OpenProcess(0x0101, False, proc.pid)    # PROCESS_SET_QUOTA | PROCESS_TERMINATE
        k32.AssignProcessToJobObject(wintypes.HANDLE(_job), wintypes.HANDLE(h))
        k32.CloseHandle(wintypes.HANDLE(h))
    except Exception as e:
        print('local AI: could not tie the program to Lastbook:', e, flush=True)
