"""Where things live.

APP   read-only program files (web/, content/). In the packaged app this is PyInstaller's _internal folder.
DATA  the writable data folder holding library-data/ and derived/. Set with LASTBOOK_DATA (or server.py --data).
With LASTBOOK_DATA unset, DATA == APP: the same folder layout as running server.py from the source tree.
"""
import os
import sys
from pathlib import Path

FROZEN = bool(getattr(sys, 'frozen', False))
APP = Path(sys._MEIPASS) if FROZEN else Path(__file__).resolve().parents[1]
DATA = Path(os.environ.get('LASTBOOK_DATA') or APP).resolve()
LIB = (DATA / 'library-data').resolve()
os.environ['LASTBOOK_LIBRARY'] = str(LIB)  # engine/library.py reads this
if not FROZEN and sys.platform == 'darwin':  # pypdfium2 for running from source on this Mac; the package brings its own
    sys.path.append(str(APP / 'engine' / 'vendor-macos'))


from engine.safe_paths import ro_uri  # noqa: E402,F401  (there, so engine/library.py can use it without this module's setup)


def try_lock(f):
    """Non-blocking exclusive lock on an open file; raises OSError if another handle holds it."""
    if os.name == 'nt':
        import msvcrt
        f.seek(0)
        msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)


def unlock(f):
    if os.name == 'nt':
        import msvcrt
        f.seek(0)
        msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
    else:
        import fcntl
        fcntl.flock(f, fcntl.LOCK_UN)
