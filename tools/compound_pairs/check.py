#!/usr/bin/env python3
"""List the guide's prefix pairs (ash|ashfall, war|warm) and compare them with a reviewed list (#333).

The guide search lets a search word match the start of a longer guide word. Spelling alone cannot tell a compound
(ash -> ashfall) from a coincidence (war -> warm), so each such pair in the guide text is reviewed once, by a
person, and stored in compounds.<locale>.json. This script regenerates the pairs from content/topics/*.json and
sorts them against that file:

  new        a pair the reviewed file doesn't have
  moved      a reviewed pair whose "in" (where the long word appears) changed
  gone       a reviewed pair that the guide no longer has
  unchanged  the rest
  undecided  reviewed pairs (unchanged or moved) whose decision is still "pending"

Every run diffs, and every run also compares a second, independent signal: the reviewed file's generator version
and SHA-256 of the sorted vocabulary against the current ones ("hash changed: yes/no"). The two should agree.
When they don't (the hash changed but no pair did, or the hash is the same but pairs are new, moved or gone),
that is flagged and the exit code is 2: either the reviewed file was edited by hand, or a word was added or moved
without making or changing a pair. Look at it, then --stamp records the current hash.

Each run writes pending.json (new + moved + undecided, with examples) and review.html: the reviewer page
(review_template.html) with the reviewed file and the pending pairs embedded, ready to open. Exit codes:
2 signals disagree, 1 new or moved pairs (--strict: or anything undecided), 0 otherwise.

Deterministic, no model, no network. Bump GENERATOR whenever ENDINGS, forms() or the extraction changes.
"""
import argparse
import bisect
import hashlib
import json
import re
import subprocess
import sys
import unicodedata
from pathlib import Path

GENERATOR = 2   # 1: first version. 2: web addresses reduced to their names (no "com", "gov").

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent

# The endings web/words.js (#333 rule) counts as the same word: burn/burns, dry/drying, broke/broken.
ENDINGS = frozenset(['s', 'es', 'd', 'ed', 'n', 'en', 'ing', 'er', 'ers', 'y', 'ies', 'ion', 'ions', 'al', 'ity',
                     'ness'])
# Keys whose values are identifiers, links or settings, not text anyone searches or reads.
SKIP_KEYS = frozenset(['id', 'icon', 'href', 'doc', 'zim', 'goto', 'related', 'mode', 'page'])

SENTENCE = re.compile(r'(?<=[.!?])\s+(?=[A-Z0-9"(])')   # ". Next" but not "e.g. boil" or "U.S. guide"


def is_latin(ch):
    return 'LATIN' in unicodedata.name(ch, '')


def fold(s):
    """words.js fold(): lower-case, NFKD, drop marks after Latin letters, NFC, final sigma to sigma."""
    s = unicodedata.normalize('NFKD', s.lower())
    out, prev_latin = [], False
    for ch in s:
        if unicodedata.category(ch).startswith('M'):
            if prev_latin:
                continue
        else:
            prev_latin = is_latin(ch)
        out.append(ch)
    return unicodedata.normalize('NFC', ''.join(out)).replace('ς', 'σ')


def split_words(text):
    """words.js splitWords() for scripts written with spaces: split wherever there's no letter, mark or number
    (\\p{L}\\p{M}\\p{N}), then fold each part. No segmenter: Latin text splits the same either way."""
    out, cur = [], []
    for ch in str(text) + ' ':
        if unicodedata.category(ch)[0] in 'LMN':
            cur.append(ch)
        elif cur:
            f = fold(''.join(cur))
            if f:
                out.append(f)
            cur = []
    return out


def forms(w):
    """words.js forms(): the word, then the word with one common ending off (stopped: stop, choking: choke)."""
    out = [w]

    def add(f, n):
        if len(f) >= n and f not in out:
            out.append(f)

    def cut(end):
        return w[:-len(end)] if w.endswith(end) else None

    if (f := cut('ies')) is not None:
        add(f + 'y', 4)
    elif (f := cut('es')) is not None and re.search(r'(?:s|x|z|ch|sh)$', f):
        add(f, 3)
    elif (f := cut('s')) is not None and not f.endswith('s'):
        add(f, 3)
    for end in ('ed', 'ing'):
        if (f := cut(end)) is None:
            continue
        add(f, 4)
        add(f + 'e', 4)
        if re.search(r'([^aeiou])\1$', f):
            add(f[:-1], 4)
    return out


# ---- reading the guide -------------------------------------------------------------------------------------------

def file_key(name):
    """Sort key for topic file names, the same on every system: NFC (macOS file systems hand back NFD names),
    then code points. Not Path ordering, which ignores case on Windows only."""
    return unicodedata.normalize('NFC', name)


def load_topics(ref=None, topics_dir=None):
    """[(filename, data)] in file_key order: from a git ref (default) or a folder on disk."""
    if topics_dir:
        files = [p for p in Path(topics_dir).iterdir() if p.is_file() and p.suffix.lower() == '.json']
        files.sort(key=lambda p: file_key(p.name))
        return [(file_key(p.name), json.loads(p.read_bytes().decode('utf-8-sig'))) for p in files]
    git = ['git', '-C', str(ROOT), '-c', 'core.quotepath=off']
    # -z: names NUL-separated and never quoted or escaped, whatever characters they have.
    listing = subprocess.run(git + ['ls-tree', '-z', '--name-only', ref, '--', 'content/topics/'], check=True,
                             capture_output=True).stdout.decode('utf-8')
    names = [n for n in listing.split('\0') if n.lower().endswith('.json')]
    out = []
    for n in sorted(names, key=lambda n: file_key(n.rsplit('/', 1)[-1])):
        raw = subprocess.run(git + ['show', f'{ref}:{n}'], check=True, capture_output=True).stdout
        out.append((file_key(n.rsplit('/', 1)[-1]), json.loads(raw.decode('utf-8-sig'))))
    return out


def texts_in_place(topics):
    """Every searchable or readable string with where it sits: (topic id, choice id or None, text, key, list, i).
    key is the JSON key the string is under; for a string in a list (keywords, phrases…), list and i are that
    list and its position, else None."""
    for _, t in topics:
        tid = t.get('id', '?')
        out = []

        def walk(o, cid, key):
            if isinstance(o, dict):
                for k, v in o.items():
                    if k in SKIP_KEYS:
                        continue
                    if k == 'choices' and isinstance(v, list):
                        for c in v:
                            walk(c, c.get('id') if isinstance(c, dict) else cid, k)
                    else:
                        walk(v, cid, k)
            elif isinstance(o, list):
                for i, v in enumerate(o):
                    if isinstance(v, str):
                        out.append((tid, cid, v, key, o, i))
                    else:
                        walk(v, cid, key)
            elif isinstance(o, str):
                out.append((tid, cid, o, key, None, None))

        walk(t, None, None)
        yield from out


def texts(topics):
    """Every searchable or readable string, with where it is: (topic id, choice id or None, text)."""
    for tid, cid, text, *_ in texts_in_place(topics):
        yield tid, cid, text


# Web addresses are not words: "Ready.gov" and "Weld.com" would make "gov" and "com" guide words and pair "com"
# with combined, comfort, community… The scheme, "www." and the domain ending are dropped before splitting, so
# "Ready.gov" still gives "ready" and "https://www.weld.com/first-aid" gives "weld first aid". Generator 2.
WEB_PREFIX = re.compile(r'(?i)\b(?:https?|ftp)://|\bwww\.')
WEB_SUFFIX = re.compile(r'(?i)(?<=[^\W_])(?:\.(?:com|org|gov|net|edu|int|mil|info|io|co|eu|uk|us|ca|au|nz|in|de|fr|'
                        r'es|it|nl|ch|jp|br|mx|ar|cl|pt|za|ng|ke|ph)\b)+(?!\.?[^\W_])')


def words_of(text):
    """split_words() of a guide text with web addresses reduced to their names."""
    return split_words(WEB_SUFFIX.sub('', WEB_PREFIX.sub(' ', text)))


# Where the best example sentence for a word comes from: guide prose first, then headings, then search hints
# (keywords, phrases…), which are fragments. Examples are for the reviewer only: they never change pairs or hash.
PROSE_KEYS = frozenset(['note', 'text', 'intro', 'short', 'hint', 'goal'])
HEADING_KEYS = frozenset(['label', 'title'])
GOOD_LENGTH = (6, 35)   # words; a sentence in this range is preferred, nearest IDEAL_LENGTH first
IDEAL_LENGTH = 16


def rank_of(key, n):
    tier = 0 if key in PROSE_KEYS else 1 if key in HEADING_KEYS else 2
    return tier, 0 if GOOD_LENGTH[0] <= n <= GOOD_LENGTH[1] else 1, abs(n - IDEAL_LENGTH)


def examples_in(text, key, items, i):
    """{word: (rank, example)} for one text; over the guide, each word's lowest rank wins."""
    if items is not None:
        # A list of hints: the item with its neighbours, so a bare "overheated" shows what it sits among.
        lo, hi = max(0, i - 3), min(len(items), i + 4)
        shown = ', '.join(x for x in items[lo:hi] if isinstance(x, str))
        example = f'{key}: ' + ('… ' if lo else '') + shown + (' …' if hi < len(items) else '')
        ws = words_of(text)
        return dict.fromkeys(ws, (rank_of(key, len(ws)), example))
    out = {}
    for s in SENTENCE.split(text):
        ws = words_of(s)
        for w in ws:
            out.setdefault(w, (rank_of(key, len(ws)), s.strip()))   # first sentence that has the word
    return out


def index(topics):
    """word -> {"in": sorted ids, "example": the best sentence that has it (see examples_in, rank_of)}.
    Ties keep the first in file order, so the choice is the same on every run and system."""
    words = {}
    for tid, cid, text, key, items, i in texts_in_place(topics):
        where = f'{tid}/{cid}' if cid else tid
        found = examples_in(text, key, items, i)
        for w in dict.fromkeys(words_of(text)):
            e = words.setdefault(w, {'in': set(), 'example': None, 'rank': None})
            e['in'].add(where)
            rank, example = found.get(w) or (rank_of(key, len(words_of(text))), text.strip())
            if e['rank'] is None or rank < e['rank']:
                e['rank'], e['example'] = rank, example
    for e in words.values():
        del e['rank']
    return words


def searchable(w):
    """A short word worth a pair: 3+ characters with a letter (no 112|1122)."""
    return len(w) >= 3 and any(c.isalpha() for c in w)


def pairs(words):
    """{"short|long": {...}} for every guide word that starts a longer guide word with more than an ending after it."""
    vocab = sorted(words)
    out = {}
    for short in vocab:
        if not searchable(short):
            continue
        i = bisect.bisect_right(vocab, short)
        while i < len(vocab) and vocab[i].startswith(short):
            long = vocab[i]
            i += 1
            rest = long[len(short):]
            if rest in ENDINGS or short in forms(long):
                continue
            out[f'{short}|{long}'] = {
                'in': sorted(words[long]['in']),
                'example': words[long]['example'],
                'example_short': words[short]['example'],
                # the leftover is a guide word of 3+ characters too (ash|ashfall: fall); not "a" or "le"
                'split': len(rest) >= 3 and rest in words,
            }
    # By the whole key, in code points, as review.html sorts them ("appear|appearance" before "app|appear").
    return dict(sorted(out.items()))


def vocab_sha(words):
    return hashlib.sha256('\n'.join(sorted(words)).encode('utf-8')).hexdigest()


# ---- comparing ---------------------------------------------------------------------------------------------------

DECIDED = ('same', 'coincidence')


def compare(found, reviewed_pairs):
    buckets = {'new': [], 'moved': [], 'gone': [], 'unchanged': [], 'undecided': []}
    for key in sorted(found):
        old = reviewed_pairs.get(key)
        if old is None:
            buckets['new'].append(key)
        elif sorted(old.get('in', [])) != found[key]['in']:
            buckets['moved'].append(key)
        else:
            buckets['unchanged'].append(key)
        if old is not None and old.get('decision') not in DECIDED:
            buckets['undecided'].append(key)
    buckets['gone'] = sorted(k for k in reviewed_pairs if k not in found)
    return buckets


def pending_doc(found, reviewed_pairs, buckets, meta):
    items = []
    for b in ('new', 'moved'):
        for k in buckets[b]:
            items.append(dict(key=k, bucket=b, old_decision=reviewed_pairs.get(k, {}).get('decision'),
                              old_in=reviewed_pairs.get(k, {}).get('in'), **found[k]))
    moved = set(buckets['moved'])
    for k in buckets['undecided']:
        if k not in moved:
            items.append(dict(key=k, bucket='undecided', old_decision=None, old_in=None, **found[k]))
    return dict(meta, gone=buckets['gone'], pairs=items)


VERSION_FILE = 'packaging/lastbook_setup.py'   # VERSION = '1.1.19', what the installers ship as
VERSION_LINE = re.compile(r"^VERSION\s*=\s*['\"]([^'\"]+)['\"]", re.M)


def git_out(*args):
    """stdout of a git command in the repo, or None (no git, not a repo, unknown ref)."""
    try:
        r = subprocess.run(['git', '-C', str(ROOT), *args], capture_output=True)
    except OSError:
        return None
    return r.stdout.decode('utf-8').strip() if r.returncode == 0 else None


def built_from(a):
    """Which Lastbook the list was built from, as far as git knows: {"version", "describe", "commit", "dirty"}.
    From a ref: that commit. From a folder inside this repo: HEAD, and dirty when the folder has uncommitted
    changes. From a folder elsewhere: nothing is known, all null."""
    info = {'version': None, 'describe': None, 'commit': None, 'dirty': False}
    if a.topics_dir:
        p = Path(a.topics_dir).resolve()
        try:
            rel = p.relative_to(ROOT).as_posix()
        except ValueError:
            return info
        ref = 'HEAD'
        info['dirty'] = bool(git_out('status', '--porcelain', '--', rel))
        text = (ROOT / VERSION_FILE).read_text(encoding='utf-8') if (ROOT / VERSION_FILE).is_file() else ''
    else:
        ref = a.ref
        text = git_out('show', f'{ref}:{VERSION_FILE}') or ''
    m = VERSION_LINE.search(text)
    info['version'] = m.group(1) if m else None
    info['commit'] = git_out('rev-parse', '--verify', '--quiet', f'{ref}^{{commit}}')
    info['describe'] = git_out('describe', '--tags', '--abbrev=7', ref)
    if info['version'] is None and info['describe']:
        info['version'] = re.sub(r'^v|-\d+-g[0-9a-f]+$', '', info['describe'])
    return info


def built_label(b):
    """'Lastbook 1.1.19 (v1.1.19-5-g70a0acc, commit 70a0acc29f1e)', or what's known of it."""
    if not b or not (b.get('version') or b.get('commit')):
        return 'unknown Lastbook version (topics from outside this repo)'
    extra = [x for x in (b.get('describe'), b.get('commit') and 'commit ' + b['commit'][:12],
                         b.get('dirty') and 'with uncommitted topic changes') if x]
    return f"Lastbook {b.get('version') or '?'}" + (f" ({', '.join(extra)})" if extra else '')


def write_json(path, doc):
    """UTF-8, LF line ends on every system, one space of indent: the layout review.html exports, byte for byte."""
    path.write_bytes((json.dumps(doc, ensure_ascii=False, indent=1) + '\n').encode('utf-8'))


DATA_SLOT = '/*DATA*/null'


def write_page(path, reviewed, pending, reviewed_name, template_path=None):
    """review_template.html with the reviewed file and the pending pairs embedded, so it opens ready to review.
    "<" is escaped in the JSON so no text in the guide can close the <script> it sits in. The template is read
    with universal newlines, so a CRLF checkout (core.autocrlf) still gives an LF page, the same bytes everywhere."""
    template = (template_path or HERE / 'review_template.html').read_text(encoding='utf-8')
    if template.count(DATA_SLOT) != 1:
        raise SystemExit(f'review_template.html must contain {DATA_SLOT} exactly once')
    data = json.dumps({'reviewed': reviewed, 'pending': pending, 'file': reviewed_name}, ensure_ascii=False)
    data = data.replace('<', '\\u003c').replace('\u2028', '\\u2028').replace('\u2029', '\\u2029')
    path.write_bytes(template.replace(DATA_SLOT, data).encode('utf-8'))


def source_name(a):
    """The git ref, or the topics folder relative to the repo (never a full local path: pending.json gets shared)."""
    if not a.topics_dir:
        return a.ref
    p = Path(a.topics_dir).resolve()
    try:
        return p.relative_to(ROOT).as_posix()
    except ValueError:
        return p.name


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('--locale', default='en')
    ap.add_argument('--ref', default='origin/main', help='git ref to read content/topics/ from (default origin/main)')
    ap.add_argument('--topics-dir', help='read *.json from this folder instead of git')
    ap.add_argument('--reviewed', help='reviewed file (default compounds.<locale>.json next to this script)')
    ap.add_argument('--pending', help='where to write pending.json (default next to the reviewed file)')
    ap.add_argument('--page', help='where to write review.html (default next to the reviewed file)')
    ap.add_argument('--strict', action='store_true', help='also exit 1 while reviewed pairs are undecided')
    ap.add_argument('--seed', action='store_true',
                    help='write the reviewed file from scratch with every pair "pending" (refuses to overwrite)')
    ap.add_argument('--stamp', action='store_true',
                    help='record the current hash and generator in the reviewed file and drop gone pairs; '
                         'refused while pairs are new or moved')
    a = ap.parse_args(argv)

    reviewed_path = Path(a.reviewed) if a.reviewed else HERE / f'compounds.{a.locale}.json'
    # pending.json and review.html go next to the reviewed file unless told otherwise.
    pending_path = Path(a.pending) if a.pending else reviewed_path.parent / 'pending.json'
    page_path = Path(a.page) if a.page else reviewed_path.parent / 'review.html'
    reviewed = (json.loads(reviewed_path.read_text(encoding='utf-8')) if reviewed_path.exists()
                else {'generator': None, 'vocab_sha256': None, 'pairs': {}})
    rp = reviewed.get('pairs', {})

    words = index(load_topics(a.ref if not a.topics_dir else None, a.topics_dir))
    sha = vocab_sha(words)
    built = built_from(a)

    if a.seed:
        if reviewed_path.exists():
            sys.exit(f'{reviewed_path.name} exists; not overwriting it')
        found = pairs(words)
        doc = {'generator': GENERATOR, 'locale': a.locale, 'vocab_sha256': sha, 'built_from': built,
               'pairs': {k: {'decision': 'pending', 'in': v['in']} for k, v in sorted(found.items())}}
        write_json(reviewed_path, doc)
        print(f'seeded {reviewed_path.name}: {len(found)} pairs, all pending')
        return 0

    found = pairs(words)
    b = compare(found, rp)
    hash_changed = reviewed.get('generator') != GENERATOR or reviewed.get('vocab_sha256') != sha
    pairs_changed = bool(b['new'] or b['moved'] or b['gone'])

    if a.stamp:
        if b['new'] or b['moved']:
            sys.exit(f'not stamping: {len(b["new"])} new and {len(b["moved"])} moved pairs need review first')
        gone = set(b['gone'])
        write_json(reviewed_path, {'generator': GENERATOR, 'locale': reviewed.get('locale', a.locale),
                                   'vocab_sha256': sha, 'built_from': built,
                                   'pairs': {k: v for k, v in sorted(rp.items()) if k not in gone}})
        print(f'stamped {reviewed_path.name}: hash and generator {GENERATOR} recorded, {len(gone)} gone pairs dropped')
        return 0

    meta = {'generator': GENERATOR, 'locale': a.locale, 'vocab_sha256': sha, 'built_from': built,
            'source': source_name(a),
            'reviewed_generator': reviewed.get('generator'), 'hash_changed': hash_changed}
    pending = pending_doc(found, rp, b, meta)
    write_json(pending_path, pending)
    write_page(page_path, reviewed, pending, reviewed_path.name)

    split = sum(1 for v in found.values() if v['split'])
    print(f'built from: {built_label(built)}')
    print(f'hash changed: {"yes" if hash_changed else "no"}')
    print(f'pairs {len(found)} (leftover is a guide word: {split}); new {len(b["new"])}, moved {len(b["moved"])}, '
          f'gone {len(b["gone"])}, unchanged {len(b["unchanged"])}; undecided {len(b["undecided"])}')
    if reviewed.get('generator') not in (None, GENERATOR):
        print(f'note: reviewed file is from generator {reviewed.get("generator")}, this is {GENERATOR}')
    for bucket in ('new', 'moved', 'gone'):
        for k in b[bucket][:20]:
            print(f'  {bucket:5} {k}')
    disagree = None
    if hash_changed and not pairs_changed:
        disagree = ('the hash changed but no pair is new, moved or gone: a word was added, dropped or the reviewed '
                    'file edited without changing any pair. Check, then --stamp records the new hash.')
    elif not hash_changed and pairs_changed:
        disagree = ('the hash is the same but pairs are new, moved or gone: a word moved between topics, or the '
                    'reviewed file was edited by hand. Review the pairs (review.html), then export.')
    if disagree:
        print(f'DISAGREE: {disagree}')
    print(f'wrote {pending_path.name} and {page_path.name}')
    if disagree:
        return 2
    if b['new'] or b['moved']:
        return 1
    return 1 if a.strict and b['undecided'] else 0


if __name__ == '__main__':
    # A console that can't show a word (cp1252, LANG=C on an old Python) prints \u escapes instead of crashing.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure'):
            stream.reconfigure(errors='backslashreplace')
    sys.exit(main())
