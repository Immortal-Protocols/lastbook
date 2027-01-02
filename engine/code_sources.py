"""Offline code repositories as a Lastbook data source (#70-adjacent, not My documents).

Official snapshots live under library-data/code/<id>/ and may ship in a pack. User-added
repositories live in LastbookCode, beside the data folder (LastbookData), so a library update,
repair, or copy-for-someone-else never takes them. The app never fetches a repository from
the network: add a folder, a zip, or (if git is already on the computer) a git bundle.

Chat tools search_code and read_code in assistant.py read this module. HTTP /api/code is
this computer only (loopback), like /api/not-found and /api/setup/.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sqlite3
import stat
import subprocess
import threading
import time
import urllib.parse
import zipfile
from pathlib import Path

from engine.paths import DATA, LIB, ro_uri
from engine.safe_paths import parts_below, real_path, segments_ok

USER_DIR_NAME = 'LastbookCode'
OFFICIAL_DIRNAME = 'code'
CATALOG_NAME = 'catalog.json'
INDEX_NAME = 'index.sqlite'          # user FTS
OFFICIAL_INDEX_NAME = 'search.sqlite'
TREE_NAME = 'tree'
MANIFEST_NAME = 'manifest.json'

MAX_FILE_BYTES = 1 * 1024 * 1024     # one source file
MAX_REPO_BYTES = 200 * 1024 * 1024   # unpacked, after exclusions (user add)
MAX_FILES = 20000
MAX_LINE_WINDOW = 80
MAX_READ_CHARS = 3500
CHUNK_LINES = 80
CHUNK_OVERLAP = 16
MAX_BODY = 4096                      # JSON POST body

SKIP_DIRS = {
    '.git', '.hg', '.svn', '.bzr', '__pycache__', 'node_modules', 'vendor',
    '.venv', 'venv', 'dist', 'build', 'out', 'coverage', 'target', '.cache',
    '.next', '.tox', '.mypy_cache', '.pytest_cache', 'eggs', '.eggs',
    'Pods', 'DerivedData',
}
SKIP_FILE_RE = re.compile(
    r'(?:^|/)(?:package-lock\.json|yarn\.lock|pnpm-lock\.yaml|composer\.lock|'
    r'Pipfile\.lock|poetry\.lock|Cargo\.lock|go\.sum)$|'
    r'\.(?:min\.(?:js|css)|map|exe|dll|so|dylib|a|o|bin|png|jpe?g|gif|webp|ico|'
    r'bmp|ttf|otf|woff2?|eot|mp3|mp4|wav|ogg|mov|zip|gz|bz2|xz|7z|rar|pdf|'
    r'whl|egg|pyc|pyo|class|jar|wasm)$',
    re.I,
)
LANG = {
    '.py': 'python', '.pyi': 'python', '.js': 'javascript', '.mjs': 'javascript',
    '.cjs': 'javascript', '.ts': 'typescript', '.tsx': 'typescript', '.jsx': 'javascript',
    '.css': 'css', '.html': 'html', '.htm': 'html', '.md': 'markdown', '.rst': 'markdown',
    '.sh': 'shell', '.bash': 'shell', '.zsh': 'shell', '.json': 'json', '.toml': 'toml',
    '.yml': 'yaml', '.yaml': 'yaml', '.c': 'c', '.h': 'c', '.cc': 'cpp', '.cpp': 'cpp',
    '.cxx': 'cpp', '.hpp': 'cpp', '.go': 'go', '.rs': 'rust', '.java': 'java',
    '.kt': 'kotlin', '.rb': 'ruby', '.php': 'php', '.swift': 'swift', '.m': 'objc',
    '.mm': 'objc', '.cs': 'csharp', '.sql': 'sql', '.lua': 'lua', '.r': 'r',
    '.pl': 'perl', '.pm': 'perl', '.cmake': 'cmake', '.mk': 'make', '.makefile': 'make',
}
# Makefile has no suffix
SPECIAL_NAMES = {'makefile': 'make', 'dockerfile': 'docker', 'cmakelists.txt': 'cmake'}

DEF_RE = {
    'python': re.compile(r'^(?:async\s+)?(?:def|class)\s+\w+', re.M),
    'javascript': re.compile(r'^(?:export\s+)?(?:async\s+)?function\s+\w+', re.M),
    'typescript': re.compile(r'^(?:export\s+)?(?:async\s+)?function\s+\w+', re.M),
    'go': re.compile(r'^func\s+(?:\([^)]+\)\s+)?\w+', re.M),
    'c': re.compile(r'^[A-Za-z_][\w\s\*]+\s+\w+\s*\([^;]*\)\s*\{', re.M),
    'cpp': re.compile(r'^[A-Za-z_][\w\s\*:]+\s+\w+\s*\([^;]*\)\s*\{', re.M),
    'rust': re.compile(r'^(?:pub\s+)?(?:async\s+)?(?:fn|struct|enum|impl|trait)\s+\w+', re.M),
    'java': re.compile(r'^(?:public|private|protected|static|\s)+((?:class|interface|enum)\s+\w+|\w+\s+\w+\s*\()', re.M),
}

ID_RE = re.compile(r'^(?:code|mycode)-[a-z0-9]+(?:-[a-z0-9]+)*$')
TOKEN_RE = re.compile(r'[A-Za-z0-9_./-]{2,}')
_lock = threading.Lock()

FTS_SCHEMA = (
    'CREATE VIRTUAL TABLE IF NOT EXISTS code USING fts5('
    'repo UNINDEXED, path, lang, start_line UNINDEXED, end_line UNINDEXED, '
    'symbol, body, tokenize="unicode61")'
)


class Refused(ValueError):
    """The add or read was refused, with a sentence the person can be shown."""


def official_root(lib=None):
    return Path(lib or LIB).resolve() / OFFICIAL_DIRNAME


def user_root(data=None):
    """LastbookCode beside the data folder (LastbookData)."""
    return Path(data or DATA).resolve().parent / USER_DIR_NAME


def _roots(data=None, lib=None):
    return official_root(lib), user_root(data)


# --------------------------------------------------------------------- ids --
def slug(name):
    s = re.sub(r'[^a-z0-9]+', '-', (name or '').lower()).strip('-')
    return s[:40] or 'repo'


def _unique_user_id(name, existing):
    base = 'mycode-' + slug(name)
    if base not in existing:
        return base
    for i in range(2, 50):
        cand = f'{base}-{i}'
        if cand not in existing:
            return cand
    return base + '-' + hashlib.sha256(name.encode('utf-8')).hexdigest()[:6]


def looks_like_url(s):
    s = str(s or '').strip()
    if not s:
        return False
    if s.startswith('//') or '://' in s or s.startswith('git@'):
        return True
    return False


# ----------------------------------------------------------------- catalog --
def _read_json(path, default):
    try:
        return json.loads(Path(path).read_text(encoding='utf-8'))
    except (OSError, ValueError, TypeError):
        return default


def _atomic_write(path, text):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + '.tmp')
    tmp.write_text(text, encoding='utf-8')
    tmp.replace(path)


def _manifest_from_dir(folder):
    raw = _read_json(Path(folder) / MANIFEST_NAME, None)
    if not isinstance(raw, dict):
        return None
    mid = raw.get('id')
    if not isinstance(mid, str) or not ID_RE.match(mid):
        return None
    tree = Path(folder) / TREE_NAME
    if not tree.is_dir():
        return None
    return raw


def _scan_official(lib=None):
    root = official_root(lib)
    if not root.is_dir():
        return []
    found = []
    try:
        names = sorted(os.listdir(root))
    except OSError:
        return []
    for name in names:
        if name.startswith('.'):
            continue
        rec = _manifest_from_dir(root / name)
        if rec:
            rec = dict(rec, owner='library', _root=str((root / name).resolve()))
            found.append(rec)
    return found


def _user_catalog(data=None):
    root = user_root(data)
    raw = _read_json(root / CATALOG_NAME, {})
    recs = raw.get('repos') if isinstance(raw, dict) else None
    if not isinstance(recs, list):
        recs = []
    out = []
    for r in recs:
        if not isinstance(r, dict) or not isinstance(r.get('id'), str) or not ID_RE.match(r['id']):
            continue
        folder = root / r['id']
        if not (folder / TREE_NAME).is_dir():
            # listed but missing: keep the record so the UI can say it is unavailable
            out.append(dict(r, owner='user', _root=str(folder.resolve()), _missing=True))
            continue
        out.append(dict(r, owner='user', _root=str(folder.resolve())))
    return out


def _write_user_catalog(repos, data=None):
    root = user_root(data)
    clean = []
    for r in repos:
        d = {k: v for k, v in r.items() if not k.startswith('_')}
        d['owner'] = 'user'
        clean.append(d)
    _atomic_write(root / CATALOG_NAME, json.dumps({'version': 1, 'repos': clean}, indent=1, ensure_ascii=False))


def repos(data=None, lib=None):
    """Official then user repositories, as public dicts (no filesystem roots)."""
    seen = set()
    out = []
    for r in _scan_official(lib) + _user_catalog(data):
        if r['id'] in seen:
            continue
        seen.add(r['id'])
        out.append(_public(r))
    return out


def get(repo_id, data=None, lib=None):
    if not isinstance(repo_id, str) or not ID_RE.match(repo_id):
        return None
    for r in _scan_official(lib) + _user_catalog(data):
        if r['id'] == repo_id:
            return r
    return None


def _public(r):
    return {
        'id': r.get('id'),
        'name': r.get('name') or r.get('id'),
        'title': r.get('title') or r.get('name') or r.get('id'),
        'commit': r.get('commit') or '',
        'commit_date': r.get('commit_date') or '',
        'license': r.get('license') or '',
        'languages': list(r.get('languages') or []),
        'bytes': int(r.get('bytes') or 0),
        'files': int(r.get('files') or 0),
        'owner': 'library' if r.get('owner') == 'library' else 'user',
        'added_at': r.get('added_at') or '',
        'trust': 'Shipped code' if r.get('owner') == 'library' else 'Your code',
        'missing': bool(r.get('_missing')),
    }


def trust_label(r):
    return 'Shipped code' if (r or {}).get('owner') == 'library' else 'Your code'


# ----------------------------------------------------------------- files --
def lang_of(path):
    p = Path(str(path))
    special = SPECIAL_NAMES.get(p.name.lower())
    if special:
        return special
    return LANG.get(p.suffix.lower(), 'text')


def _is_text(data):
    if not data:
        return True
    if b'\0' in data[:8192]:
        return False
    try:
        data.decode('utf-8')
        return True
    except UnicodeDecodeError:
        return False


def _skip_dir(name):
    return name in SKIP_DIRS or name.startswith('.')


def _skip_file(rel):
    name = Path(rel).name
    if name.startswith('.'):
        return True
    return bool(SKIP_FILE_RE.search(rel.replace('\\', '/')))


def tree_path(rec, rel):
    """The real file under rec's tree/ for a posix relative path, or raise Refused."""
    if not rec or rec.get('_missing'):
        raise Refused('That repository is not on this computer.')
    rel = str(rel or '').replace('\\', '/').lstrip('/')
    if not rel or '..' in rel.split('/') or rel.startswith('/') or '\0' in rel:
        raise Refused('That path is not inside the repository.')
    if not segments_ok(rel):
        raise Refused('That path is not inside the repository.')
    root = Path(rec['_root']) / TREE_NAME
    candidate = root / rel
    try:
        real = real_path(candidate)
    except OSError:
        raise Refused('That path is not inside the repository.') from None
    parts = parts_below(real, real_path(root))
    if parts is None or not parts:
        raise Refused('That path is not inside the repository.')
    if not os.path.isfile(real):
        raise Refused('That file is not in the repository.')
    return Path(real)


def list_files(rec, limit=5000):
    if not rec or rec.get('_missing'):
        return []
    root = Path(rec['_root']) / TREE_NAME
    out = []
    if not root.is_dir():
        return out
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in sorted(dirnames) if not _skip_dir(d)]
        for name in sorted(filenames):
            path = Path(dirpath) / name
            try:
                rel = path.relative_to(root).as_posix()
            except ValueError:
                continue
            if _skip_file(rel):
                continue
            try:
                st = path.stat()
            except OSError:
                continue
            if not stat.S_ISREG(st.st_mode):
                continue
            out.append({'path': rel, 'lang': lang_of(path), 'bytes': st.st_size})
            if len(out) >= limit:
                return out
    return out


def read_file(rec, rel, start_line=1, end_line=None, cap_lines=MAX_LINE_WINDOW, cap_chars=MAX_READ_CHARS):
    path = tree_path(rec, rel)
    try:
        text = path.read_text(encoding='utf-8')
    except (OSError, UnicodeDecodeError) as e:
        raise Refused('That file cannot be read as text.') from e
    lines = text.splitlines()
    n = len(lines)
    if n == 0:
        return {'path': rel, 'start_line': 1, 'end_line': 0, 'nlines': 0, 'text': '', 'truncated': False}
    try:
        start = 1 if start_line is None else int(start_line)
        end = min(n, start + cap_lines - 1) if end_line is None else int(end_line)
    except (TypeError, ValueError):
        raise Refused('The line numbers are not valid.')
    if start < 1 or end < start or start > n:
        raise Refused(f'That line range is not in the file ({n} lines).')
    end = min(end, n, start + cap_lines - 1)
    body = '\n'.join(lines[start - 1:end])
    truncated = False
    if len(body) > cap_chars:
        body = body[:cap_chars]
        truncated = True
    return {
        'path': rel,
        'start_line': start,
        'end_line': end,
        'nlines': n,
        'text': body,
        'truncated': truncated,
        'lang': lang_of(path),
    }


# ---------------------------------------------------------------- indexing --
def _index_path(rec, data=None, lib=None):
    if rec.get('owner') == 'library':
        return official_root(lib) / OFFICIAL_INDEX_NAME
    return user_root(data) / INDEX_NAME


def _open_index(path, write=False):
    path = Path(path)
    if write:
        path.parent.mkdir(parents=True, exist_ok=True)
        con = sqlite3.connect(path)
        con.execute(FTS_SCHEMA)
        return con
    if not path.is_file():
        return None
    return sqlite3.connect(ro_uri(path), uri=True)


def _chunks_for(text, lang):
    lines = text.splitlines()
    n = len(lines)
    if n == 0:
        return
    i = 0
    while i < n:
        j = min(n, i + CHUNK_LINES)
        yield i + 1, j, '\n'.join(lines[i:j])
        if j == n:
            break
        i = max(i + CHUNK_LINES - CHUNK_OVERLAP, i + 1)


def _symbol_in(body, lang):
    rx = DEF_RE.get(lang)
    if not rx:
        return ''
    m = rx.search(body)
    return (m.group(0)[:80] if m else '')


def index_repo(rec, data=None, lib=None):
    """Rebuild FTS rows for one repository. Returns the number of chunks."""
    db = _index_path(rec, data, lib)
    with _lock:
        con = _open_index(db, write=True)
        con.execute('DELETE FROM code WHERE repo = ?', (rec['id'],))
        n = 0
        langs, total = [], 0
        if not rec.get('_missing'):
            for info in list_files(rec):
                rel = info['path']
                try:
                    raw = tree_path(rec, rel).read_bytes()
                except (OSError, Refused):
                    continue
                if len(raw) > MAX_FILE_BYTES or not _is_text(raw):
                    continue
                text = raw.decode('utf-8')
                lang = info['lang']
                langs.append(lang)
                total += len(raw)
                for a, b, body in _chunks_for(text, lang):
                    con.execute(
                        'INSERT INTO code(repo, path, lang, start_line, end_line, symbol, body) VALUES (?,?,?,?,?,?,?)',
                        (rec['id'], rel, lang, a, b, _symbol_in(body, lang), body),
                    )
                    n += 1
        con.commit()
        con.close()
    rec['bytes'] = total
    rec['files'] = len(langs)
    rec['languages'] = sorted(set(langs))
    return n


def _fts_expr(query, op='AND'):
    tokens = TOKEN_RE.findall(query or '')
    parts = []
    for t in tokens:
        t = t.replace('"', '').strip('.-')
        if len(t) < 2:
            continue
        parts.append('"' + t + '"')
    if not parts:
        return '', []
    return (' ' + op + ' ').join(parts), parts


def search(query, repo=None, path_glob=None, lang=None, limit=6, data=None, lib=None):
    """Lexical search over official and user indexes. Each hit is a dict."""
    limit = max(1, min(8, int(limit or 6)))
    expr, parts = _fts_expr(query, 'AND')
    if not expr:
        return []
    like = None
    if path_glob:
        # * is a glob; % and _ would be LIKE wildcards, so they are taken literally.
        like = path_glob.replace('\\', '/').replace('%', r'\%').replace('_', r'\_').replace('*', '%')
    hits = []
    for rec in ( [get(repo, data, lib)] if repo else _scan_official(lib) + _user_catalog(data) ):
        if not rec or rec.get('_missing'):
            continue
        db = _index_path(rec, data, lib)
        rows = _query_index(db, expr, rec['id'] if repo else None, like, lang, limit)
        if len(rows) < 3 and ' AND ' in expr:
            or_expr, _ = _fts_expr(query, 'OR')
            more = _query_index(db, or_expr, rec['id'] if repo else None, like, lang, limit)
            seen = {(r[0], r[2], r[3]) for r in rows}
            for r in more:
                if (r[0], r[2], r[3]) not in seen:
                    rows.append(r)
        for r in rows:
            hits.append((r, rec))
    # Reciprocal rank, one list per repo then overall, so two FTS corpora can be mixed.
    ranked = []
    for i, (row, rec) in enumerate(hits):
        path, lang_, start, end, symbol, snip, score = row
        ranked.append((i, score, rec, path, lang_, start, end, symbol, snip))
    ranked.sort(key=lambda x: (x[1] if x[1] is not None else 0, x[0]))
    out = []
    seen = set()
    for _, score, rec, path, lang_, start, end, symbol, snip in ranked:
        key = (rec['id'], path, start, end)
        if key in seen:
            continue
        seen.add(key)
        out.append({
            'doc_id': rec['id'],
            'repo': rec['id'],
            'name': rec.get('name') or rec['id'],
            'title': rec.get('title') or rec.get('name') or rec['id'],
            'path': path,
            'lang': lang_,
            'start_line': start,
            'end_line': end,
            'symbol': symbol or '',
            'excerpt': re.sub(r'\s+', ' ', snip or '')[:900],
            'commit': rec.get('commit') or '',
            'license': rec.get('license') or '',
            'kind': 'code',
            'trust': trust_label(rec),
            'publisher': trust_label(rec),
            'year': (rec.get('commit_date') or '')[:4] or None,
            'page': None,
            't': None,
            'notes': f"{trust_label(rec)}. Locator: {locator({'name': rec.get('name') or rec['id'], 'commit': rec.get('commit') or '', 'path': path, 'start_line': start, 'end_line': end})}",
        })
        if len(out) >= limit:
            break
    return out


def _query_index(db, expr, repo_id, like, lang, limit):
    con = _open_index(db, write=False)
    if con is None:
        return []
    sql = ('SELECT path, lang, start_line, end_line, symbol, '
           "snippet(code, 6, '', '', ' … ', 24), bm25(code) "
           'FROM code WHERE code MATCH ?')
    args = [expr]
    if repo_id:
        sql += ' AND repo = ?'
        args.append(repo_id)
    if lang:
        sql += ' AND lang = ?'
        args.append(lang)
    if like:
        sql += r" AND path LIKE ? ESCAPE '\'"
        args.append(like)
    sql += ' ORDER BY bm25(code) LIMIT ?'
    args.append(limit)
    try:
        rows = con.execute(sql, args).fetchall()
    except sqlite3.OperationalError:
        rows = []
    con.close()
    return rows


def locator(d):
    """Human locator: name@commit12:path#Lx-Ly."""
    name = d.get('name') or d.get('repo') or d.get('doc_id') or 'repo'
    commit = (d.get('commit') or '')[:12]
    path = d.get('path') or ''
    a, b = d.get('start_line'), d.get('end_line')
    loc = f'{name}@{commit}:{path}' if commit else f'{name}:{path}'
    if a and b:
        loc += f'#L{a}-L{b}' if b != a else f'#L{a}'
    elif a:
        loc += f'#L{a}'
    return loc


def source_known(s, data=None, lib=None):
    if not s or s.get('kind') != 'code':
        return False
    rec = get(s.get('doc_id') or s.get('repo') or '', data, lib)
    if not rec or rec.get('_missing'):
        return False
    commit = s.get('commit')
    if commit:
        have = rec.get('commit') or ''
        if have and not (have.startswith(str(commit)) or str(commit).startswith(have[:12])):
            return False
    rel = s.get('path') or ''
    try:
        path = tree_path(rec, rel)
        text = path.read_text(encoding='utf-8')
    except (Refused, OSError, UnicodeDecodeError):
        return False
    n = len(text.splitlines())
    start, end = s.get('start_line'), s.get('end_line')
    if start is not None:
        if not isinstance(start, int) or isinstance(start, bool) or start < 1 or start > n:
            return False
    if end is not None:
        if not isinstance(end, int) or isinstance(end, bool) or end < (start or 1) or end > n:
            return False
    return True


# ----------------------------------------------------------------- add/remove --
def _copy_tree(src, dest, budget=MAX_REPO_BYTES):
    """Copy a source tree into dest, applying exclusions and size caps. Returns (files, bytes)."""
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    used = 0
    files = 0
    src = Path(src)
    for dirpath, dirnames, filenames in os.walk(src):
        dirnames[:] = [d for d in dirnames if not _skip_dir(d)]
        rel_dir = Path(dirpath).relative_to(src)
        for name in filenames:
            rel = (rel_dir / name).as_posix() if str(rel_dir) != '.' else name
            if _skip_file(rel):
                continue
            path = Path(dirpath) / name
            try:
                st = path.stat()
            except OSError:
                continue
            if not stat.S_ISREG(st.st_mode):
                continue
            if st.st_size > MAX_FILE_BYTES:
                continue
            try:
                data = path.read_bytes()
            except OSError:
                continue
            if not _is_text(data):
                continue
            used += len(data)
            if used > budget:
                raise Refused(f'That folder is larger than {MAX_REPO_BYTES // (1024 * 1024)} MB after skipping binaries and folders that are not source. Choose a smaller tree.')
            if files + 1 > MAX_FILES:
                raise Refused('That folder has too many files to add.')
            target = dest / rel
            if parts_below(real_path(target.parent if target.parent.exists() else dest), real_path(dest)) is None and target.parent != dest:
                # target.parent may not exist yet; check after mkdir against dest
                pass
            target.parent.mkdir(parents=True, exist_ok=True)
            # zip-slip / walk escape: the destination must stay under dest
            if parts_below(real_path(target.parent), real_path(dest)) is None and Path(real_path(target.parent)) != Path(real_path(dest)):
                raise Refused('That folder could not be copied safely.')
            target.write_bytes(data)
            files += 1
    return files, used


def _extract_zip(zpath, dest):
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    used = 0
    files = 0
    with zipfile.ZipFile(zpath) as zf:
        for info in zf.infolist():
            name = info.filename.replace('\\', '/')
            if name.endswith('/') or info.is_dir():
                continue
            parts = [p for p in name.split('/') if p and p != '.']
            if not parts or '..' in parts or parts[0].startswith('/'):
                continue
            # drop a single top-level folder if the zip is a repo snapshot
            rel = '/'.join(parts)
            if any(_skip_dir(p) for p in parts[:-1]) or _skip_file(rel):
                continue
            if info.file_size > MAX_FILE_BYTES:
                continue
            if used + max(info.file_size, 0) > MAX_REPO_BYTES:
                raise Refused(f'That zip is larger than {MAX_REPO_BYTES // (1024 * 1024)} MB of source. Choose a smaller archive.')
            data = zf.read(info)
            if not _is_text(data):
                continue
            used += len(data)
            if files + 1 > MAX_FILES:
                raise Refused('That zip has too many files to add.')
            target = dest / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            if parts_below(real_path(target.parent), real_path(dest)) is None and Path(real_path(target.parent)) != Path(real_path(dest)):
                raise Refused('That zip could not be extracted safely.')
            target.write_bytes(data)
            files += 1
    # If everything sat in one top-level folder, hoist it (repo-root.zip layout).
    try:
        kids = [p for p in dest.iterdir() if not p.name.startswith('.')]
    except OSError:
        kids = []
    if len(kids) == 1 and kids[0].is_dir():
        top = kids[0]
        tmp = dest / ('.hoist-' + top.name)
        top.rename(tmp)
        for p in tmp.iterdir():
            p.rename(dest / p.name)
        tmp.rmdir()
    return files, used


def _unpack_bundle(bundle, dest):
    git = shutil.which('git')
    if not git:
        raise Refused('A git bundle can be added only when git is already installed on this computer. Add a folder or a zip instead.')
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    # Local file only: git clone of a path, never a URL.
    bundle = Path(bundle).resolve()
    if not bundle.is_file() or looks_like_url(str(bundle)):
        raise Refused('That git bundle is not a file on this computer.')
    try:
        subprocess.run(
            [git, 'clone', '--', str(bundle), str(dest)],
            check=True, capture_output=True, text=True, encoding='utf-8', timeout=120,
        )
    except (subprocess.CalledProcessError, OSError, subprocess.TimeoutExpired) as e:
        raise Refused('That git bundle could not be unpacked.') from e
    gitdir = dest / '.git'
    if gitdir.exists():
        shutil.rmtree(gitdir, ignore_errors=True)
    return dest


def _git_meta(src):
    """Commit and date from a local checkout, if git is present. Never talks to a remote."""
    git = shutil.which('git')
    if not git or not (Path(src) / '.git').exists():
        return '', ''
    try:
        commit = subprocess.run(
            [git, '-C', str(src), 'rev-parse', 'HEAD'],
            check=True, capture_output=True, text=True, encoding='utf-8', timeout=10,
        ).stdout.strip()
        date = subprocess.run(
            [git, '-C', str(src), 'log', '-1', '--format=%cs'],
            check=True, capture_output=True, text=True, encoding='utf-8', timeout=10,
        ).stdout.strip()
        if re.fullmatch(r'[0-9a-f]{7,40}', commit):
            return commit, date
    except (subprocess.CalledProcessError, OSError, subprocess.TimeoutExpired):
        return '', ''
    return '', ''


def _license_of(tree):
    tree = Path(tree)
    for name in ('LICENSE', 'LICENSE.txt', 'LICENSE.md', 'COPYING', 'COPYING.txt', 'LICENCE', 'LICENCE.txt'):
        p = tree / name
        if p.is_file():
            try:
                text = p.read_text(encoding='utf-8', errors='replace')[:4000]
            except OSError:
                return '', ''
            spdx = ''
            m = re.search(r'SPDX-License-Identifier:\s*([A-Za-z0-9.+-]+)', text)
            if m:
                spdx = m.group(1)
            elif re.search(r'\bMIT License\b', text):
                spdx = 'MIT'
            elif re.search(r'Apache License,?\s+Version 2', text):
                spdx = 'Apache-2.0'
            elif re.search(r'GNU GENERAL PUBLIC LICENSE\s+Version 3', text, re.I):
                spdx = 'GPL-3.0'
            elif re.search(r'GNU GENERAL PUBLIC LICENSE\s+Version 2', text, re.I):
                spdx = 'GPL-2.0'
            elif re.search(r'GNU LESSER GENERAL PUBLIC LICENSE', text, re.I):
                spdx = 'LGPL-2.1'
            return spdx, name
    return '', ''


def add(source, data=None, lib=None, title=None):
    """Import a local folder, zip, or git bundle into LastbookCode. Returns the public manifest."""
    if looks_like_url(source):
        raise Refused('Lastbook cannot fetch a repository from the network. Add a folder, a zip or a git bundle already on this computer.')
    src = Path(source).expanduser()
    try:
        src = src.resolve()
    except OSError as e:
        raise Refused('That path could not be opened.') from e
    if not src.exists():
        raise Refused('That folder, zip or bundle was not found.')
    kind = 'dir'
    if src.is_file():
        name = src.name.lower()
        if name.endswith('.zip'):
            kind = 'zip'
        elif name.endswith('.bundle') or name.endswith('.git'):
            kind = 'bundle'
        else:
            raise Refused('Add a folder, a .zip file, or a git bundle.')
    elif not src.is_dir():
        raise Refused('Add a folder, a .zip file, or a git bundle.')

    uroot = user_root(data)
    try:
        uroot.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        raise Refused(f'Lastbook could not create the Code sources folder at {uroot}. Choose a data folder in a place you can save to.') from e

    existing = {r['id'] for r in _scan_official(lib) + _user_catalog(data)}
    base_name = src.stem if kind != 'dir' else src.name
    repo_id = _unique_user_id(base_name, existing)
    dest_root = uroot / repo_id
    dest_tree = dest_root / TREE_NAME
    if dest_root.exists():
        shutil.rmtree(dest_root)
    dest_tree.mkdir(parents=True, exist_ok=True)
    tmp_unpack = None
    try:
        if kind == 'zip':
            files, used = _extract_zip(src, dest_tree)
            commit, commit_date = '', ''
        elif kind == 'bundle':
            tmp_unpack = dest_root / '.unpack'
            _unpack_bundle(src, tmp_unpack)
            commit, commit_date = _git_meta(tmp_unpack)
            files, used = _copy_tree(tmp_unpack, dest_tree)
            shutil.rmtree(tmp_unpack, ignore_errors=True)
            tmp_unpack = None
        else:
            commit, commit_date = _git_meta(src)
            files, used = _copy_tree(src, dest_tree)
        if files == 0:
            raise Refused('No readable source files were found in that folder or archive.')
        license_id, license_file = _license_of(dest_tree)
        rec = {
            'id': repo_id,
            'name': slug(base_name),
            'title': title or base_name,
            'commit': commit,
            'commit_date': commit_date,
            'license': license_id,
            'license_file': license_file,
            'languages': [],
            'bytes': used,
            'files': files,
            'owner': 'user',
            'added_at': time.strftime('%Y-%m-%d'),
            'excludes': sorted(SKIP_DIRS),
            '_root': str(dest_root.resolve()),
        }
        index_repo(rec, data, lib)
        rec.pop('_missing', None)
        with _lock:
            catalog = [r for r in _user_catalog(data) if r['id'] != repo_id]
            catalog.append(rec)
            _write_user_catalog(catalog, data)
        return _public(rec)
    except Exception:
        if tmp_unpack:
            shutil.rmtree(tmp_unpack, ignore_errors=True)
        shutil.rmtree(dest_root, ignore_errors=True)
        raise


def remove(repo_id, data=None, lib=None):
    rec = get(repo_id, data, lib)
    if not rec:
        raise Refused('That code source is not on this computer.')
    if rec.get('owner') == 'library':
        raise Refused('Shipped library code cannot be removed here. It is part of the library pack.')
    dest = Path(rec['_root'])
    with _lock:
        # drop FTS rows first
        db = _index_path(rec, data, lib)
        con = _open_index(db, write=True)
        con.execute('DELETE FROM code WHERE repo = ?', (repo_id,))
        con.commit()
        con.close()
        catalog = [r for r in _user_catalog(data) if r['id'] != repo_id]
        _write_user_catalog(catalog, data)
    if dest.exists() and dest.resolve().parent == user_root(data).resolve():
        shutil.rmtree(dest, ignore_errors=True)
    return True


# ----------------------------------------------------------------- HTTP API --
def _loopback(h):
    return h.client_address[0] in ('127.0.0.1', '::1', '::ffff:127.0.0.1') or str(h.client_address[0]).startswith('::ffff:127.')


def handle(h, method, path):
    """Answers /api/code... on a BaseHTTPRequestHandler. This computer only."""
    from engine.setup.api import _send_json
    if not _loopback(h):
        return _send_json(h, {'error': 'Code sources are only open on this computer.'}, 403)
    parts = [p for p in path.split('/') if p]
    # ['api', 'code'] or ['api', 'code', repo] or ['api', 'code', repo, 'file'] or add/remove
    if len(parts) < 2 or parts[0] != 'api' or parts[1] != 'code':
        return _send_json(h, {'error': 'not found'}, 404)
    rest = parts[2:]
    if method in ('GET', 'HEAD') and not rest:
        return _send_json(h, {'repos': repos()})
    if method in ('GET', 'HEAD') and rest and rest[-1] != 'file' and rest[0] not in ('add', 'remove'):
        rec = get(rest[0])
        if not rec:
            return _send_json(h, {'error': 'not found'}, 404)
        pub = _public(rec)
        pub['files_list'] = list_files(rec)
        return _send_json(h, pub)
    if method in ('GET', 'HEAD') and len(rest) >= 2 and rest[-1] == 'file':
        rec = get(rest[0])
        if not rec:
            return _send_json(h, {'error': 'not found'}, 404)
        qs = {k: v[0] for k, v in urllib.parse.parse_qs(urllib.parse.urlsplit(h.path).query).items()}
        try:
            start = int(qs['start']) if qs.get('start') else 1
            end = int(qs['end']) if qs.get('end') else None
            got = read_file(rec, qs.get('path') or '', start, end, cap_lines=400, cap_chars=200_000)
        except (Refused, ValueError) as e:
            return _send_json(h, {'error': str(e)}, 400)
        got['repo'] = rec['id']
        got['title'] = rec.get('title') or rec.get('name')
        got['commit'] = rec.get('commit') or ''
        got['trust'] = trust_label(rec)
        got['locator'] = locator({**got, 'name': rec.get('name') or rec['id'], 'commit': rec.get('commit') or ''})
        return _send_json(h, got)
    if method != 'POST':
        return _send_json(h, {'error': 'not found'}, 404)
    try:
        n = int(h.headers.get('Content-Length') or 0)
        body = json.loads(h.rfile.read(n) if 0 < n <= MAX_BODY else b'{}')
    except (ValueError, TypeError):
        body = None
    if not isinstance(body, dict):
        return _send_json(h, {'error': 'bad request'}, 400)
    if rest == ['add']:
        try:
            return _send_json(h, {'repo': add(str(body.get('path') or ''))})
        except Refused as e:
            return _send_json(h, {'error': str(e)}, 400)
    if rest == ['remove']:
        try:
            remove(str(body.get('id') or body.get('repo') or ''))
            return _send_json(h, {'ok': True})
        except Refused as e:
            return _send_json(h, {'error': str(e)}, 400)
    return _send_json(h, {'error': 'not found'}, 404)
