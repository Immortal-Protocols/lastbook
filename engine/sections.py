"""Whole books saved as one web page, searched in sections.

About 350 saved web pages in the library are whole books (mostly Project Gutenberg), each stored as ONE page of up to
4.4 million characters in the keyword index (library-data/search.sqlite). A page that long holds nearly every word, so
it matched almost any question: "Modern Machine-Shop Practice" came in the top 8 for 26 of 362 unrelated emergency
questions. Here every HTML page over LONG characters is cut into sections of about SECTION characters (after a
sentence where possible), numbered 1..n, and keyword search reads those sections instead of the whole page.

search.sqlite is listed with its SHA-256 in the pack manifest, so it is never written. The sections live in a file of
their own under derived/index/ (like the meaning-based index), sections-<signature>.sqlite, holding only the sections
of long HTML pages: a `pages` FTS5 table with the same columns and tokenizer as the library's, a `long` table naming the
library rows they replace, and a `section` table (doc_id, section, start offset, rowid of its text). The signature is
the size and modification time of search.sqlite with LONG/SECTION/VERSION; when the library index changes, a new file
is built (a few seconds) in the background, started at startup (server.init) or by the next search, and older ones are
removed. A search never waits for it: until the file is ready, and whenever it cannot be built, read or searched (a
read-only data folder, a damaged file), keyword search reads the whole pages, as before.

The text cut is norm_ws(body): whitespace runs squashed to one space, as the meaning-based index reads it, so a passage's
start offset says which section it falls in (retrieval.Index relabels existing passages this way, without re-embedding).
"""
import hashlib, os, re, sqlite3, threading, time
from pathlib import Path

import engine.paths as lastbook_paths
from engine.paths import ro_uri

LONG, SECTION = 20000, 5000
VERSION = 1
IDX = lastbook_paths.DATA / 'derived' / 'index'
_lock = threading.Lock()
_bg_lock = threading.Lock()
_bg = {'thread': None}
_state = {'sig': None, 'path': None, 'skip': (), 'docs': {}, 'built': None, 'main': None, 'error': None, 'gen': 0}


def norm_ws(s):
    return re.sub(r'\s+', ' ', s or '').strip()


def cut(text, size=SECTION):
    """(start offset, text) of each section of normalized text: about `size` characters, ending after a sentence ('. ')
    in the second half of the piece where there is one, else at a space."""
    out, i = [], 0
    while i < len(text):
        j = min(len(text), i + size)
        if j < len(text):
            k = text.rfind('. ', i + size // 2, j)
            if k > 0:
                j = k + 1
            else:
                sp = text.rfind(' ', i + size // 2, j)
                j = sp if sp > 0 else j
        piece = text[i:j].strip()
        if piece:
            out.append((i, piece))
        i = j
    return out


def section_of(starts, offset):
    """1-based number of the section an offset falls in, given the sections' start offsets in order."""
    lo, hi = 0, len(starts) - 1
    while lo < hi:  # last start <= offset
        mid = (lo + hi + 1) // 2
        if starts[mid] <= offset:
            lo = mid
        else:
            hi = mid - 1
    return lo + 1


def signature(main_db):
    st = Path(main_db).stat()
    return f'{st.st_size}:{st.st_mtime_ns}:{LONG}:{SECTION}:{VERSION}'


def _file_for(sig, folder):
    return Path(folder) / f"sections-{hashlib.sha256(sig.encode()).hexdigest()[:12]}.sqlite"


def build(main_db, kind_of, out):
    """Write the sections file `out` from the library index main_db. kind_of(doc_id) -> catalog kind. Returns a summary."""
    t0 = time.time()
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(out.name + f'.{os.getpid()}.{threading.get_ident()}.tmp')
    if tmp.exists():
        tmp.unlink()
    src = sqlite3.connect(ro_uri(main_db), uri=True)
    db = sqlite3.connect(tmp)
    n_pages = n_sections = 0
    try:
        db.executescript('''PRAGMA journal_mode=OFF; PRAGMA synchronous=OFF;
          CREATE VIRTUAL TABLE pages USING fts5(doc_id UNINDEXED,title,collection,category,path UNINDEXED,page UNINDEXED,body,tokenize="unicode61");
          CREATE TABLE long(rowid_main INTEGER PRIMARY KEY, doc_id TEXT, page INTEGER, nsections INTEGER);
          CREATE TABLE section(doc_id TEXT, sec INTEGER, start INTEGER, fts_rowid INTEGER, PRIMARY KEY(doc_id, sec));
          CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT);''')
        rows = [(r, d) for r, d in src.execute('SELECT rowid, doc_id FROM pages WHERE length(body) > ?', (LONG,)) if kind_of(d) == 'html']
        if rows:  # only a web page saved whole, as one page: one with pages of its own keeps their numbers
            npages = dict(src.execute('SELECT doc_id, count(*) FROM pages GROUP BY doc_id').fetchall())
            rows = [(r, d) for r, d in rows if npages.get(d) == 1]
        for rowid, doc in rows:
            title, coll, cat, path, page, body = src.execute(
                'SELECT title, collection, category, path, page, body FROM pages WHERE rowid=?', (rowid,)).fetchone()
            secs = cut(norm_ws(body))
            for n, (start, text) in enumerate(secs, 1):
                cur = db.execute('INSERT INTO pages(doc_id,title,collection,category,path,page,body) VALUES (?,?,?,?,?,?,?)',
                                 (doc, title, coll, cat, path, n, text))
                db.execute('INSERT INTO section VALUES (?,?,?,?)', (doc, n, start, cur.lastrowid))
            db.execute('INSERT INTO long VALUES (?,?,?,?)', (rowid, doc, int(page or 1), len(secs)))
            n_pages += 1
            n_sections += len(secs)
        db.execute("INSERT INTO pages(pages) VALUES('optimize')")
        summary = {'long_pages': n_pages, 'sections': n_sections, 'seconds': round(time.time() - t0, 2)}
        db.executemany('INSERT INTO meta VALUES (?,?)', [(k, str(v)) for k, v in summary.items()])
        db.commit()
    except BaseException:
        db.close()
        tmp.unlink(missing_ok=True)
        raise
    finally:
        db.close()
        src.close()
    try:
        os.replace(tmp, out)
    except OSError:  # another process built the same file meanwhile and has it open: use theirs
        tmp.unlink(missing_ok=True)
        if not out.exists():
            raise
    return summary


def _current(sig, main_db):
    return _state['sig'] == sig and _state['main'] == str(main_db) and (_state['path'] is None or _state['path'].exists())


def _set(**kw):
    """Change the state; a change of file (or to none) moves the generation on, so cached search answers are dropped."""
    if kw.get('path') != _state['path']:
        kw['gen'] = _state['gen'] + 1
    _state.update(kw)


def generation():
    """Changes whenever searches start or stop reading a sections file (server.find caches by it)."""
    return _state['gen']


def _read(path):
    """(rowids replaced, {doc_id: (page, nsections)}) from a sections file, after checking its search table answers a
    query: a file whose metadata reads but whose FTS5 table is damaged must not hide the whole pages."""
    con = sqlite3.connect(ro_uri(path), uri=True)
    try:
        skip = tuple(r[0] for r in con.execute('SELECT rowid_main FROM long'))
        docs = {d: (p, n) for d, p, n in con.execute('SELECT doc_id, page, nsections FROM long')}
        if docs:
            con.execute("SELECT rowid FROM pages WHERE pages MATCH 'the OR a' LIMIT 1").fetchall()
            con.execute('SELECT count(*) FROM section s JOIN pages p ON p.rowid = s.fts_rowid').fetchone()
        return skip, docs
    finally:
        con.close()


def ready(main_db, kind_of):
    """The current sections file for main_db if it is ready, else None at once: a search never waits for a build. When
    it is not ready, ensure() is started in the background (one at a time), and searches read whole pages meanwhile."""
    try:
        sig = signature(main_db)
    except OSError:
        return None
    if _current(sig, main_db):
        return _state['path']
    with _bg_lock:
        t = _bg['thread']
        if t is None or not t.is_alive():
            t = _bg['thread'] = threading.Thread(target=ensure, args=(main_db, kind_of), daemon=True, name='lastbook-sections')
            t.start()
    return None


def wait(timeout=None):
    """Wait for a background build started by ready() (tests, and before a data folder is removed)."""
    t = _bg['thread']
    if t is not None:
        t.join(timeout)


def ensure(main_db, kind_of, folder=None):
    """The current sections file for main_db, built if missing (this call waits for the build; searches use ready()).
    None when it cannot be had (keyword search then runs on the library index alone, whole pages as before)."""
    try:
        sig = signature(main_db)
    except OSError:
        return None
    if _current(sig, main_db):
        return _state['path']
    with _lock:
        if _current(sig, main_db):  # also a failure for this signature: not tried again on every search
            return _state['path']
        folder = Path(folder or IDX)
        out = _file_for(sig, folder)
        try:
            built = None
            if not out.exists():
                built = build(main_db, kind_of, out)
            try:
                skip, docs = _read(out)
            except sqlite3.Error:
                if built is not None:
                    raise
                out.unlink()   # an older file that cannot be searched: built again once
                built = build(main_db, kind_of, out)
                skip, docs = _read(out)
        except (OSError, sqlite3.Error) as e:
            _set(sig=sig, path=None, skip=(), docs={}, main=str(main_db), error=f'{type(e).__name__}: {e}'[:200])
            return None
        stale = [p for p in folder.glob('sections-*.tmp') if time.time() - p.stat().st_mtime > 3600]   # a build that was stopped
        for old in list(folder.glob('sections-*.sqlite')) + stale:  # files for an earlier library index
            if old != out:
                try:
                    old.unlink()
                except OSError:
                    pass  # open in another process; removed next time
        _set(sig=sig, path=out, skip=skip, docs=docs, built=built, main=str(main_db), error=None)
        return out


def _failed(path, e):
    """A sections file stopped answering in the middle of use: searches go back to whole pages for this library index
    (and the file is built again when the library index changes)."""
    with _lock:
        if _state['path'] == path:
            _set(path=None, skip=(), docs={}, error=f'{type(e).__name__}: {e}'[:200])


def status():
    return {k: _state.get(k) for k in ('path', 'built', 'error')} | {'long_pages': len(_state['docs'])}


def sectioned(doc_id):
    """Number of sections of a document read in sections, else 0. Valid after ensure()."""
    v = _state['docs'].get(doc_id)
    return v[1] if v else 0


def is_long(main_db, doc_id):
    """True when build() cuts this document into sections: a web page saved whole, as one page of the library index, over
    LONG characters (the caller checks the kind). Read from the library index, so it holds while no sections file can.
    Best effort: False when the library index can't be read either, so the page still opens, only unlabelled (#403)."""
    try:
        con = sqlite3.connect(ro_uri(main_db), uri=True)
        try:
            n, longest = con.execute('SELECT count(*), max(length(body)) FROM pages WHERE doc_id=?', (doc_id,)).fetchone()
            return n == 1 and (longest or 0) > LONG
        finally:
            con.close()
    except sqlite3.Error:
        return False


def query(main_db, kind_of, select, order, match, limit, ids=None):
    """Rows of  SELECT <select> FROM pages WHERE pages MATCH ? ORDER BY <order> LIMIT ?  over the library index, with
    the rows of long HTML pages replaced by their sections (whose page is the section number).

    The two tables are ranked by `order` (a bm25 call) each and merged by it. bm25 scores from two FTS5 tables are only
    roughly comparable (each uses its own document count and average length), so the merge is approximate; it measured
    well enough (docs/TRIAGE-SEARCH.md). Raises sqlite3.OperationalError for a bad MATCH, as the plain query does.

    ids (a JSON list from server.search_ids), when given, keeps only those documents in the query itself, so the LIMIT
    counts only rows the caller can use (a broad word would fill the LIMIT with manual pages, and the Videos tab would
    find nothing).

    Never waits for the sections file (ready()), and when it cannot be searched the whole pages are searched instead:
    the library index answers on its own, as before."""
    path = ready(main_db, kind_of)
    skip = _state['skip'] if path else ()
    only, args = ('', ()) if ids is None else (' AND doc_id IN (SELECT value FROM json_each(?))', (ids,))
    sql = f'SELECT {select}, {order} FROM pages WHERE pages MATCH ?{{w}} ORDER BY {order} LIMIT ?'

    def library(skip):
        where = f" AND rowid NOT IN ({','.join(str(int(r)) for r in skip)})" if skip else ''
        con = sqlite3.connect(ro_uri(main_db), uri=True)
        try:
            return con.execute(sql.format(w=where + only), (match,) + args + (limit,)).fetchall()
        finally:
            con.close()

    rows = library(skip)   # a bad MATCH raises here, before the sections file is read
    if path:
        try:
            con = sqlite3.connect(ro_uri(path), uri=True)
            try:
                more = con.execute(sql.format(w=only), (match,) + args + (limit,)).fetchall()
            finally:
                con.close()
        except sqlite3.Error as e:   # the same MATCH worked on the library index: the sections file is at fault
            _failed(path, e)
            return [r[:-1] for r in library(())]
        rows += more
        rows.sort(key=lambda r: r[-1])
    return [r[:-1] for r in rows[:limit]]


def texts(doc_id):
    """The sections' texts of a document read in sections, in order, else None. Valid after ensure()."""
    path = _state['path']
    if not path or doc_id not in _state['docs']:
        return None
    try:
        con = sqlite3.connect(ro_uri(path), uri=True)
        try:
            return [b for (b,) in con.execute('SELECT p.body FROM section s JOIN pages p ON p.rowid = s.fts_rowid '
                                              'WHERE s.doc_id=? ORDER BY s.sec', (doc_id,))] or None
        finally:
            con.close()
    except sqlite3.Error as e:   # the reader shows the whole page instead
        _failed(path, e)
        return None


def text(doc_id, sec):
    path = _state['path']
    if not path or doc_id not in _state['docs']:
        return None
    try:
        con = sqlite3.connect(ro_uri(path), uri=True)
        try:
            r = con.execute('SELECT p.body FROM section s JOIN pages p ON p.rowid = s.fts_rowid WHERE s.doc_id=? AND s.sec=?',
                            (doc_id, int(sec))).fetchone()
            return r[0] if r else None
        finally:
            con.close()
    except sqlite3.Error as e:
        _failed(path, e)
        return None


def starts(path, doc_id):
    """Start offsets of a document's sections, in order, from a sections file."""
    con = sqlite3.connect(ro_uri(path), uri=True)
    try:
        return [s for (s,) in con.execute('SELECT start FROM section WHERE doc_id=? ORDER BY sec', (doc_id,))]
    finally:
        con.close()


def long_rows(path):
    """(rowid in the library index, doc_id, page) of every long HTML page in a sections file."""
    con = sqlite3.connect(ro_uri(path), uri=True)
    try:
        return con.execute('SELECT rowid_main, doc_id, page FROM long').fetchall()
    finally:
        con.close()
