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
from threading import Thread as _WriterThread
import time
from pathlib import Path

from engine import paths

FILE = 'gemma-4-26B-A4B-it-UD-Q4_K_M.gguf'
SIZE = 16_947_541_728
SHA256 = 'f2c28b3dc4776931ac6f879e11f203dec637ea0f14267a86ec8f6165f63f293f'
NAME = 'Gemma 4 26B A4B (Unsloth 4-bit, UD-Q4_K_M)'
SOURCE = 'unsloth/gemma-4-26B-A4B-it-GGUF, revision c099eb48e663fd284577b04978a94ffccb261841'
CTX = 16384               # tokens the model holds: the system prompt, sources, the conversation and the answer
RESERVE = 2.5 * 2**30     # memory left for the system and the rest of Lastbook beyond what llama.cpp measures for the model
IDLE_STOP = int(os.environ.get('LASTBOOK_AI_IDLE_S') or 15 * 60)   # seconds without a question before the model is stopped, to give its memory back
START_WAIT = 600          # longest a question waits for a load that has stopped getting further; each step forward starts the wait again


def _seconds(name, default):
    try:
        value = float(os.environ.get(name, default))
        return value if 0 < value < 86400 else default
    except (TypeError, ValueError):
        return default


QUEUE_WAIT = _seconds('LASTBOOK_AI_QUEUE_S', 30)
ROUND_WAIT = _seconds('LASTBOOK_AI_ROUND_S', 300)
PROMPT_STALL = _seconds('LASTBOOK_AI_PROMPT_STALL_S', 180)
TOKEN_STALL = _seconds('LASTBOOK_AI_TOKEN_STALL_S', 60)
CANCEL_GRACE = _seconds('LASTBOOK_AI_CANCEL_GRACE_S', 3)
# FIRST_WAIT and NEXT_WAIT also cap silence in their respective phases.
FIRST_WAIT = _seconds('LASTBOOK_AI_FIRST_WAIT_S', 600)
SLOWEST_READ = 5          # estimated tokens a second for the overall prompt allowance
NEXT_WAIT = _seconds('LASTBOOK_AI_NEXT_WAIT_S', 300)
CANCEL_WAIT = _seconds('LASTBOOK_AI_CANCEL_WAIT_S', 60)


class GenerationError(RuntimeError):
    def __init__(self, message, code, request_id=None):
        super().__init__(message)
        self.code, self.request_id = code, request_id

STATE_FILE = paths.DATA / 'derived' / 'llm' / 'state.json'   # where the file was found, its check, the on/off setting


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


def mark_checked(path, sha256):
    """For setup: it has just checked this file's SHA-256 while downloading it, so the AI need not read it again.
    sha256 is the digest setup computed; it must be the published one, or nothing is recorded."""
    p = Path(path)
    if p.name != FILE or p.stat().st_size != SIZE or str(sha256).lower() != SHA256:
        raise ValueError('not the model file')
    LOCAL.saved['checked'] = _stamp(p)
    _save(LOCAL.saved)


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
        self.state, self.pct, self.message = 'absent', None, ''
        self.path, self.fit, self.ready_info = None, None, None
        self.proc, self.events, self.last_used = None, None, 0
        self.t_progress = 0       # when the load last got further (it started, or its percentage passed the furthest so far)
        self.furthest = 0         # the highest percentage this load has reported
        self.next_id = 0
        self.failed_loads = 0     # loads in a row that ended before the model was ready
        self.saved = _load()
        self.runner = runner_path()
        self._started = False

    # -- what the app shows -----------------------------------------------------------------------------------------------
    def status(self):
        with self.lock:
            fit = self.fit or {}
            return {'name': NAME, 'file': FILE, 'size': SIZE, 'state': self.state, 'pct': self.pct, 'message': self.message,
                    'found_at': self.path and _folder_name(self.path), 'enabled': self.enabled(), 'runtime': bool(self.runner),
                    'needs_bytes': fit.get('needs'), 'ram_total': fit.get('ram_total'), 'placement': fit.get('placement'),
                    'load_s': (self.ready_info or {}).get('load_s'), 'places': [_folder_name(p) for p in places()[:6]]}

    def enabled(self):
        return getattr(self, 'saved', {}).get('enabled', True)

    def available(self):
        """True when a question can be answered: running, or ready to start."""
        return self.enabled() and self.state in ('ready', 'stopped', 'loading')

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
            if not self.runner:
                self.state, self.message = 'error', 'This copy of Lastbook has no local AI runtime.'
                return
            self.state, self.pct, self.message = 'absent', None, ''
        found, wrong = None, None
        for folder in places():
            p = folder / FILE
            try:
                if not p.is_file():
                    continue
                size = p.stat().st_size
            except OSError:
                continue
            if size == SIZE:
                found = p
                break
            wrong = wrong or (p, size)
        if not found:
            with self.lock:
                if not self.enabled():
                    return
                if wrong:
                    p, size = wrong
                    done = size < SIZE
                    self.state = 'wrong'
                    self.message = (f'The file in {_folder_name(p)} is {_gb(size)} of {_gb(SIZE)}. ' +
                                    ('The download may not have finished.' if done else 'It is not the file Lastbook expects.'))
                else:
                    self.state = 'absent'
            return
        stamp = _stamp(found)
        if self.saved.get('checked') != stamp:
            if not self._check(found):
                return
            self.saved['checked'] = stamp
            _save(self.saved)
        with self.lock:
            if not self.enabled():
                return
            self.path = found
        self._measure()

    def _check(self, p):
        with self.lock:
            if not self.enabled():     # turned off since discover began: leave it off
                return False
            self.state, self.pct, self.message = 'checking', 0, ''
        h = hashlib.sha256()
        done = 0
        try:
            with open(p, 'rb') as f:
                while chunk := f.read(8 * 2**20):
                    h.update(chunk)
                    done += len(chunk)
                    self.pct = int(done * 100 / SIZE)
        except OSError as e:
            with self.lock:
                if self.enabled():
                    self.state, self.pct, self.message = 'wrong', None, f'Lastbook could not read the model file ({type(e).__name__}).'
            return False
        if h.hexdigest() != SHA256:
            with self.lock:
                if self.enabled():
                    self.state, self.pct = 'wrong', None
                    self.message = f'The file in {_folder_name(p)} has the right size but different contents. Download it again.'
            return False
        return self.enabled()

    def _measure(self):
        """llama.cpp's fitting decides where each part of the model goes; this then checks the whole fits this computer."""
        with self.lock:
            if not self.enabled():
                return
            self.state, self.pct, self.message = 'measuring', None, ''
        try:
            out = subprocess.run(self._argv(['--measure']), stdin=subprocess.DEVNULL, capture_output=True, timeout=180, **_quiet())
            fit = next((json.loads(l) for l in out.stdout.decode('utf-8', 'replace').splitlines() if l.startswith('{"ev":"fit"')), None)
        except (OSError, subprocess.SubprocessError, ValueError) as e:
            fit, out = None, None
            print('local AI: measuring failed:', type(e).__name__, e, flush=True)
        with self.lock:
            if not self.enabled():
                return
            if not fit:
                self.state, self.message = 'error', 'The local AI program could not read the model file.'
                if out is not None:
                    print('local AI: measure output:', out.stdout[-2000:], out.stderr[-3000:], flush=True)
                return
            self.fit = judge(fit)
            print('local AI: fit', json.dumps(self.fit), flush=True)
            if self.fit['fits']:
                self.state, self.message = 'stopped', ''
            else:
                self.state, self.message = 'too_big', self.fit['why']

    def _argv(self, extra=()):
        threads = max(4, min(16, (os.cpu_count() or 8) // 2))   # about the number of performance cores; more only contend
        return [str(self.runner), '--model', str(self.path), '--ctx', str(CTX), '--threads', str(threads), *extra]

    # -- running ----------------------------------------------------------------------------------------------------------
    def ensure_running(self, on_wait=None, cancelled=lambda: False, deadline=None):
        """Starts the model if it is stopped and waits until it is ready. Returns None when ready, else a sentence why not."""
        if cancelled():
            return 'stopped'
        stale_proc = None
        with self.lock:
            if not self.enabled():
                return 'The local AI is turned off.'
            if self.state == 'ready' and self.proc and self.proc.poll() is None:
                self.last_used = time.time()
                return None
            if self.state not in ('stopped', 'loading', 'error') or not self.path or not (self.fit or {}).get('fits'):
                return self.message or 'The local AI is not set up on this computer.'
            if self.state == 'loading':
                if getattr(self, 't_progress', None) is None:
                    self.t_progress = getattr(self, 't_spawn', None) or time.time()
                if time.time() - self.t_progress >= START_WAIT:
                    stale_proc, self.proc = self.proc, None
                    self.state, self.pct, self.message = 'stopped', None, ''
        if stale_proc is not None:
            self._finish_stop(stale_proc, 'took too long to start')
        if deadline is not None and time.monotonic() >= deadline:
            return 'The local AI reached the time limit. Open the source pages below, or try a shorter question.'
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
            waiting_for = self.proc
        # Progress is timestamped per spawned loader under self.lock, so caller
        # deadlines stay separate from the process-wide START_WAIT stall budget.
        while True:
            with self.lock:
                if self.proc is not waiting_for:
                    return self.message or 'The local AI start was interrupted.'
                if self.state == 'ready':
                    self.last_used = time.time()
                    return None
                if self.state != 'loading':
                    return self.message or 'The local AI did not start.'
                if time.time() - self.t_progress >= START_WAIT:
                    # Detach atomically with the stall check, then let the
                    # potentially slow child shutdown happen outside this lock.
                    timed_out_proc, self.proc = self.proc, None
                    self.state, self.pct, self.message = 'stopped', None, ''
                else:
                    timed_out_proc = None
                    pct = self.pct
            if timed_out_proc is not None:
                self._finish_stop(timed_out_proc, 'took too long to start')
                return 'The local AI took too long to start.'
            if deadline is not None and time.monotonic() >= deadline:
                return 'The local AI reached the time limit. Open the source pages below, or try a shorter question.'
            if cancelled():
                return 'stopped'
            if on_wait:
                on_wait(pct)
            time.sleep(0.25)

    def _spawn(self):
        import queue
        logs = paths.DATA / 'derived' / 'logs'
        proc = None
        try:
            logs.mkdir(parents=True, exist_ok=True)
            with (logs / 'local-ai.log').open('ab') as err:
                err.write(f'\n--- {time.strftime("%Y-%m-%d %H:%M:%S")} start\n'.encode())
                err.flush()
                proc = subprocess.Popen(self._argv(), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=err, bufsize=0, **_quiet())
            self.proc = proc
            self.state, self.pct, self.message = 'loading', None, ''
            _tie_to_this_process(proc)
            self.events = queue.Queue()
            self.t_spawn = self.t_progress = time.time()
            self.furthest = 0
            threading.Thread(target=self._read, args=(proc, self.events), daemon=True, name='local-ai-read').start()
        except (OSError, RuntimeError):
            if proc is not None:
                self._retire(proc, 'startup failed')
                for stream in (proc.stdin, proc.stdout):
                    try:
                        stream.close()
                    except OSError:
                        pass
            self.proc = self.events = self.ready_info = None
            self.state, self.pct = 'stopped', None
            self.message = 'The local AI could not start. Open the source pages below, or try again.'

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
        self.saved['enabled'] = bool(on)
        _save(self.saved)
        if on:
            with self.lock:
                if self.state == 'off':
                    self.state = 'absent'
            threading.Thread(target=self.discover, daemon=True).start()
        else:
            self.stop('turned off')
            with self.lock:
                self.state, self.message = 'off', ''

    def _idle_watch(self):
        while True:
            time.sleep(min(30, IDLE_STOP / 4))
            with self.lock:
                idle = self.state == 'ready' and not self.gen_lock.locked() and time.time() - self.last_used > IDLE_STOP
            if idle:
                self.stop(f'not used for {IDLE_STOP} s')

    # -- one model turn ---------------------------------------------------------------------------------------------------
    def _retire(self, proc, why):
        """A runner that did not finish cannot safely service the next conversation."""
        with self.lock:
            if self.proc is proc:
                self.proc = None
                if self.state != 'off':
                    self.state, self.pct, self.message = 'stopped', None, ''
        if proc and proc.poll() is None:
            print(f'local AI: retiring runner ({why})', flush=True)
            try:
                proc.kill()
                proc.wait(timeout=10)      # its memory is given back before another starts
            except (OSError, subprocess.TimeoutExpired):
                pass

    _drop = _retire

    def generate(self, segments, max_tokens, cancelled, on_text, on_event=None, deadline=None):
        """One bounded turn. Queued cancellation never interrupts someone else's answer.

        Native progress is request-correlated and contains only phases, counts and timings.
        A timed-out/abandoned process is retired before releasing the conversation lock.
        """
        import queue
        started = time.monotonic()
        deadline = deadline if deadline is not None else float('inf')
        with self.lock:
            self.next_id += 1
            rid = self.next_id
        acquired, proc, terminal = False, None, False
        queue_ms = 0

        def report(phase, **fields):
            event = dict(phase=phase, request_id=rid, **fields)
            if os.environ.get('LASTBOOK_AI_TRACE_PHASES') == '1':
                # Opt-in diagnostics survive a closed SSE connection. Never log tokens, prompts,
                # native messages, paths, tool arguments or unrestricted event dictionaries.
                allowed = ('phase', 'request_id', 'reason', 'code', 'queue_ms', 'total_ms', 'prompt_ms',
                           'gen_ms', 'first_token_ms', 'n_prompt', 'n_reused', 'n_processed', 'n_gen')
                trace = {k: event[k] for k in allowed if k in event}
                trace.update(at_monotonic_s=round(time.monotonic(), 6), at_unix_s=round(time.time(), 6))
                print('local AI phase: ' + json.dumps(trace, separators=(',', ':')), flush=True)
            if on_event:
                on_event(event)

        def failure(code, message, **fields):
            report('error', code=code, **fields, queue_ms=queue_ms if acquired else int((time.monotonic() - started) * 1000), total_ms=int((time.monotonic() - started) * 1000))
            raise GenerationError(message, code, rid)

        def stopped(reason='cancel', native=None):
            elapsed = int((time.monotonic() - started) * 1000)
            fields = {k: native[k] for k in ('prompt_ms', 'gen_ms', 'n_prompt', 'n_reused', 'n_gen') if k in (native or {})}
            fields.update(reason=reason, queue_ms=queue_ms if acquired else elapsed, total_ms=elapsed)
            report('cancelled', **fields)
            return dict(ev='done', id=rid, **fields)

        report('queued')
        try:
            while not acquired:
                if cancelled():
                    return stopped()
                now = time.monotonic()
                if now >= deadline:
                    failure('deadline', 'The local AI reached the time limit. Open the source pages below, or try a shorter question.')
                if now - started >= QUEUE_WAIT:
                    failure('queue_timeout', 'The local AI is busy with another question. Open the source pages below, or try again shortly.')
                acquired = self.gen_lock.acquire(timeout=min(0.1, deadline - now, QUEUE_WAIT - (now - started)))
            queue_ms = int((time.monotonic() - started) * 1000)
            if cancelled():
                return stopped()
            # A previous queued answer may have retired its runner after our caller checked readiness.
            why = self.ensure_running(cancelled=cancelled, deadline=deadline)
            if why == 'stopped':
                return stopped()
            if why:
                failure('deadline' if time.monotonic() >= deadline else 'unavailable', why)
            with self.lock:
                proc, events = self.proc, self.events
                if not proc or self.state != 'ready':
                    failure('unavailable', self.message or 'The local AI is not running.')
                self.last_used = time.time()
            read_budget = prompt_read_seconds(segments)
            deadline = min(deadline, time.monotonic() + ROUND_WAIT + read_budget)
            while True:
                try:
                    events.get_nowait()  # only old request events; this request has not been sent
                except queue.Empty:
                    break
            req = {'op': 'gen', 'id': rid, 'segments': segments, 'max_tokens': max_tokens, 'temp': 0.2, 'top_k': 64, 'top_p': 0.95,
                   'min_p': 0.05, 'seed': 1234 + rid, 'stop': ['<|tool_response>']}
            line = (json.dumps(req, ensure_ascii=False) + '\n').encode('utf-8')

            def send():
                try:
                    proc.stdin.write(line)
                except (OSError, ValueError):
                    events.put({'ev': 'exit'})
            # On its own thread: a question larger than the pipe holds would otherwise block a stuck runner forever.
            writer = _WriterThread(target=send, daemon=True, name='local-ai-write')
            writer.start()
            writer.join(0.05)
            phase = 'prompt'
            report(phase, queue_ms=queue_ms)
            # Prompt size extends the overall deadline. The time allowed without progress is independent.
            prompt_limit = min(PROMPT_STALL, FIRST_WAIT)
            next_limit = min(TOKEN_STALL, NEXT_WAIT)
            cancel_limit = min(CANCEL_GRACE, CANCEL_WAIT)
            limit, quiet, since_stop = prompt_limit, 0.0, 0.0
            processed = 0
            seen = time.monotonic()
            cancel_at, cancel_reason, sent_cancel = None, None, False
            while True:
                now = time.monotonic()
                step, seen = min(max(0.0, now - seen), 1.0), now      # a computer that slept did not use up the wait
                quiet += step
                if cancel_at is not None:
                    since_stop += step
                if cancel_at is None:
                    if cancelled():
                        cancel_reason = 'cancel'
                    elif now >= deadline:
                        cancel_reason = 'deadline'
                    elif quiet >= limit:
                        cancel_reason = 'stall'
                    if cancel_reason:
                        cancel_at = now
                        report('cancelling', reason=cancel_reason, queue_ms=queue_ms, total_ms=int((now - started) * 1000))
                if cancel_at is not None:
                    if not sent_cancel and not writer.is_alive():     # never into the middle of the question
                        sent_cancel = True
                        try:
                            proc.stdin.write((json.dumps({'op': 'cancel', 'id': rid}) + '\n').encode())
                        except (OSError, ValueError):
                            pass
                    if since_stop >= cancel_limit:                    # more of the answer never extends a Stop deadline
                        self._retire(proc, cancel_reason)
                        terminal = True
                        if cancel_reason == 'cancel':
                            return stopped()
                        if cancel_reason == 'stall':
                            failure('stall', 'The local AI stopped responding, so Lastbook shut it down. Open the source pages below, or ask again to restart it.')
                        failure(cancel_reason, 'The local AI reached the time limit. Open the source pages below, or try a shorter question.')
                try:
                    ev = events.get(timeout=0.1)
                except queue.Empty:
                    continue
                kind = ev.get('ev')
                if kind == 'exit':
                    if cancel_reason == 'cancel':
                        terminal = True
                        return stopped()
                    failure('runner_exit', 'The local AI stopped unexpectedly. Ask again to restart it.')
                if ev.get('id') != rid:
                    continue
                if kind == 'phase':
                    native_phase = ev.get('phase', phase)
                    if phase == 'prompt':
                        if native_phase == 'generation':
                            phase, limit, quiet = 'generation', next_limit, 0.0
                        elif native_phase == 'prompt':
                            count = ev.get('n_processed')
                            if type(count) is int and count > processed:
                                processed, quiet = count, 0.0
                    allowed = ('n_prompt', 'n_reused', 'n_processed', 'prompt_ms', 'gen_ms')
                    report(native_phase, queue_ms=queue_ms, **{k: ev[k] for k in allowed if k in ev})
                elif kind == 'tok':
                    limit, quiet = next_limit, 0.0
                    if phase != 'generation':  # works with an older runner too
                        phase = 'generation'
                        report(phase, queue_ms=queue_ms)
                    if cancel_at is None and not cancelled():
                        on_text(ev['t'])
                elif kind in ('done', 'error'):
                    terminal = True
                    self.last_used = time.time()
                    if cancel_reason and cancel_reason != 'cancel':
                        if cancel_reason == 'stall':
                            failure('stall', 'The local AI stopped responding, so this answer was cancelled. Open the source pages below, or ask again.')
                        failure(cancel_reason, 'The local AI reached the time limit. Open the source pages below, or try a shorter question.')
                    if kind == 'error' and cancel_reason != 'cancel':
                        failure(ev.get('code') or 'native_error', _plain_error(ev))
                    if cancel_reason == 'cancel' or ev.get('reason') == 'cancel':
                        return stopped(native=ev)
                    ev.update(queue_ms=queue_ms, total_ms=int((time.monotonic() - started) * 1000))
                    allowed = ('reason', 'queue_ms', 'total_ms', 'prompt_ms', 'gen_ms', 'first_token_ms', 'n_prompt', 'n_reused', 'n_gen')
                    if ev.get('reason') == 'length':
                        report('incomplete', code='output_limit', **{k: ev[k] for k in allowed if k in ev})
                        return ev
                    report('complete', **{k: ev[k] for k in allowed if k in ev})
                    return ev
        finally:
            if proc is not None and not terminal:
                self._retire(proc, 'request interrupted')
            if acquired:
                self.gen_lock.release()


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


def judge(fit):
    """Does the whole of it fit this computer? llama.cpp's fit places the model on the graphics memory it finds and counts
    the rest as the computer's own memory, which it takes to be unlimited. So the computer's own memory is checked here:
    on a Mac the two are one memory; on Windows the part placed on the graphics card is not in it."""
    total = fit.get('ram_total') or 0
    dev, host = fit.get('device_bytes') or 0, fit.get('host_bytes') or 0
    devices = [m for m in fit.get('memory') or [] if m.get('kind') == 'device']
    unified = sys.platform == 'darwin' or _apple_silicon_linux()
    # Windows: weights left in the mapped file (not on a graphics card, not repacked) are outside llama.cpp's count, yet in use
    # while answering. Measured with no GPU: the fit said 9.6 GB, the program held 16.5 to 26 GB.
    mapped = 0 if unified else max(0, SIZE - sum(m.get('model') or 0 for m in fit.get('memory') or []))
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


def prompt_read_seconds(segments):
    return size_of(segments) / SLOWEST_READ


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
