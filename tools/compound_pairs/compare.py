#!/usr/bin/env python3
"""Compare reviews of the guide's prefix pairs: agreement between every two, and the pairs they split on.

Each file is either a reviewed file (compounds.<locale>.json, as review.html exports it) or an LLM answer
(JSON lines {"key", "decision"}). Only pairs decided ("same"/"coincidence") in both files count; --skip leaves
named pairs out (e.g. ones a reviewer had seen before reviewing blind).

  python tools/compound_pairs/compare.py reviewer.json llm.jsonl claude.jsonl --skip "acid|acidified,acid|acidifying"
"""
import argparse
import itertools
import json
import sys
from pathlib import Path

DECIDED = ('same', 'coincidence')


def read_text_any(path):
    """An answer file as saved by whatever ran the LLM: UTF-8 (with or without BOM), UTF-16 (what Windows
    PowerShell 5.1's > and Out-File write), or the Windows ANSI codepage."""
    raw = Path(path).read_bytes()
    if raw[:2] in (b'\xff\xfe', b'\xfe\xff'):
        return raw.decode('utf-16')
    if len(raw) > 1 and raw[1:2] == b'\x00' and raw[:1] != b'\x00':
        return raw.decode('utf-16-le')
    try:
        return raw.decode('utf-8-sig')
    except UnicodeDecodeError:
        return raw.decode('cp1252', errors='replace')


def load(path):
    text = read_text_any(path)
    try:
        doc = json.loads(text)
    except json.JSONDecodeError:
        doc = None
    if isinstance(doc, dict) and 'pairs' in doc:
        return {k: v.get('decision') for k, v in doc['pairs'].items()}
    out = {}
    for o in answers(text, path):
        k, d = o['key'], str(o['decision']).strip().lower()
        if k in out and out[k] != d:
            print(f'{path}: {k} answered twice, differently; keeping the first', file=sys.stderr)
            continue
        out.setdefault(k, d)
    return out


def answers(text, path='answer'):
    """Every {"key": ..., "decision": ...} object in an LLM's answer, however it is laid out: one per line, spread
    over several lines, in a [...] list, separated by commas, inside code fences or between other text."""
    dec, pos, found, skipped = json.JSONDecoder(), 0, [], 0
    while True:
        start = text.find('{', pos)
        if start < 0:
            break
        try:
            o, end = dec.raw_decode(text, start)
        except json.JSONDecodeError:
            skipped += 1
            pos = start + 1
            continue
        if isinstance(o, dict) and 'key' in o and 'decision' in o:
            found.append(o)
        pos = end
    if skipped:
        print(f'{path}: {skipped} "{{" that did not start a JSON object, skipped', file=sys.stderr)
    return found


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('files', nargs='+')
    ap.add_argument('--skip', default='', help='comma-separated pair keys to leave out')
    ap.add_argument('--list', type=int, default=40, help='disagreements to list (0: none)')
    a = ap.parse_args(argv)
    skip = {k.strip() for k in a.skip.split(',') if k.strip()}
    reviews = {Path(f).name: load(f) for f in a.files}
    for name, r in reviews.items():
        decided = sum(1 for k, d in r.items() if d in DECIDED and k not in skip)
        same = sum(1 for k, d in r.items() if d == 'same' and k not in skip)
        print(f'{name}: {decided} decided, {same} same')
    for (na, ra), (nb, rb) in itertools.combinations(reviews.items(), 2):
        both = [k for k in ra if k not in skip and ra[k] in DECIDED and rb.get(k) in DECIDED]
        agree = sum(ra[k] == rb[k] for k in both)
        print(f'{na} vs {nb}: {agree}/{len(both)} agree ({100 * agree / len(both):.1f}%)' if both
              else f'{na} vs {nb}: nothing in common')
    keys = sorted(set().union(*reviews.values()) - skip)
    split = [k for k in keys if len({r.get(k) for r in reviews.values() if r.get(k) in DECIDED}) > 1]
    print(f'pairs with any disagreement: {len(split)}')
    names = list(reviews)
    for k in split[:a.list]:
        print(f'  {k:32} ' + '  '.join(f'{n}={reviews[n].get(k, "-")}' for n in names))
    return 0


if __name__ == '__main__':
    sys.exit(main())
