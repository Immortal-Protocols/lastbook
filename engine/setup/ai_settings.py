"""The AI's own settings, changed in Library and local AI: how hard a model server thinks, the folder the local AI's file is
looked for in first, and how long the local AI waits without a question before it stops.

The file holds only what the person changed. A setting that is not in it follows the environment variable or, without one,
Lastbook's own value, so taking a setting out of the file is how it goes back.
"""
import json
import os
import threading

from .. import paths
from .install import _write_json

KEYS = ('reasoning_effort', 'model_dir', 'idle_s')
_lock = threading.Lock()     # two saves at once must not lose each other's change


def defaults():
    """What applies while the person has not changed a setting."""
    idle = os.environ.get('LASTBOOK_AI_IDLE_S') or ''
    # Some servers' thinking models (Ollama's gemma4) spend a whole round's tokens thinking at 'low'; 'none' answers straight away.
    return {'reasoning_effort': os.environ.get('SURVIVAL_REASONING_EFFORT') or 'low',
            'model_dir': os.environ.get('LASTBOOK_MODEL_DIR') or None,
            'idle_s': int(idle) if idle.isdecimal() and int(idle) else 15 * 60}


def _valid(key, value):
    """The value as it is kept, or ValueError in words the page shows."""
    if key == 'idle_s':
        if type(value) is not int or not 10 <= value <= 86400:
            raise ValueError('The time before the local AI stops is a whole number of seconds, from 10 to 86400 (one day).')
        return value
    if key not in KEYS or not isinstance(value, str) or not value.strip():
        raise ValueError('Lastbook has no such AI setting.')
    return value.strip()


def _file(library):
    return library / 'derived' / 'llm' / 'config.json'     # beside the local AI's state.json; install.carry_over takes both to an upgraded library


def _read(library):
    """The file as it is. A missing or damaged one holds nothing. One that cannot be opened raises OSError, so that a save
    never replaces settings nobody could see."""
    try:
        d = json.loads(_file(library).read_text(encoding='utf-8'))
    except (FileNotFoundError, ValueError):
        return {}
    return d if isinstance(d, dict) else {}


def _saved(library):
    """What the person changed. A value edited by hand into something that does not work counts as not changed."""
    out = {}
    for key, value in _read(library).items():
        try:
            out[key] = _valid(key, value)
        except ValueError:
            pass
    return out


def get(key):
    """The setting in use now, in the library this server has open. A file that cannot be opened never stops an answer: the default applies."""
    try:
        return _saved(paths.DATA).get(key, defaults()[key])
    except OSError:
        return defaults()[key]


def state(library):
    """For the page: what the person changed, and what applies to the rest."""
    return {'saved': _saved(library), 'default': defaults()}


def save(library, change):
    """Save the settings named in `change` and leave the others alone. None takes one out of the file: its default applies again."""
    change = {key: None if value is None and key in KEYS else _valid(key, value) for key, value in change.items()}
    with _lock:
        file, d = _file(library), {**_read(library), **change}
        file.parent.mkdir(parents=True, exist_ok=True)
        _write_json(file, {key: value for key, value in d.items() if value is not None})
    return state(library)
