#!/usr/bin/env python3
"""Write the input for an LLM review of the guide's prefix pairs: LLM_PROMPT.md, then one line per pair.

Built from the guide text only (check.py's generator), never from compounds.<locale>.json, so it can't carry a
person's decisions into a blind comparison. Optional --chunk N writes N-pair files (llm_input.01.txt, …), each
with the prompt, for models with a small context.

  python tools/compound_pairs/llm_input.py                     # origin/main -> llm_input.txt
  python tools/compound_pairs/llm_input.py --chunk 100

Answers (JSON lines, {"key", "decision"}) can be compared with compare.py.
"""
import argparse
import sys
import unicodedata
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import check  # noqa: E402


# Plain ASCII only, prompt and input alike: Windows PowerShell 5.1 pipes text to programs (ollama, llama.cpp) as
# ASCII and turns anything else into "?". Guide punctuation gets an ASCII stand-in, accents are dropped (cafe),
# and whatever is left becomes "?". Pair keys can't be changed (compare.py matches them), so a key that isn't
# ASCII stops the script.
ASCII_STANDIN = {'…': '...', '—': ' - ', '–': '-', '‐': '-', '‑': '-', '−': '-', '→': '->', '⟶': '->', '←': '<-',
                 '‘': "'", '’': "'", '‚': "'", '“': '"', '”': '"', '„': '"', '«': '"', '»': '"', '°': ' deg',
                 '×': 'x', '·': '-', '•': '-', ' ': ' ', ' ': ' ', '½': '1/2', '¼': '1/4', '¾': '3/4',
                 'ß': 'ss', 'æ': 'ae', 'Æ': 'AE', 'ø': 'o', 'Ø': 'O', 'œ': 'oe', 'Œ': 'OE', 'ł': 'l', 'Ł': 'L'}


def to_ascii(s):
    s = ''.join(ASCII_STANDIN.get(ch, ch) for ch in str(s))
    s = ''.join(ch for ch in unicodedata.normalize('NFKD', s) if not unicodedata.combining(ch))
    return s.encode('ascii', 'replace').decode('ascii')


def lines(found):
    flat = lambda s: ' '.join(to_ascii(s or '').split())  # noqa: E731  one ASCII line each
    bad = [k for k in found if not k.isascii()]
    if bad:
        raise SystemExit(f'pair keys that are not ASCII would reach the LLM as "?": {bad[:10]}')
    return [f'{k} -- long: {flat(v["example"])} -- short: {flat(v["example_short"])}' for k, v in found.items()]


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('--ref', default='origin/main')
    ap.add_argument('--topics-dir')
    ap.add_argument('--out', default=str(HERE / 'llm_input.txt'))
    ap.add_argument('--chunk', type=int, default=0, help='pairs per file (0: one file)')
    a = ap.parse_args(argv)

    found = check.pairs(check.index(check.load_topics(None if a.topics_dir else a.ref, a.topics_dir)))
    prompt = to_ascii((HERE / 'LLM_PROMPT.md').read_text(encoding='utf-8').rstrip('\n'))
    body = lines(found)
    out = Path(a.out)
    size = a.chunk or len(body) or 1
    parts = [body[i:i + size] for i in range(0, len(body), size)] or [[]]
    for n, part in enumerate(parts, 1):
        path = out if len(parts) == 1 else out.with_name(f'{out.stem}.{n:02d}{out.suffix}')
        path.write_bytes((prompt + '\n\n' + '\n'.join(part) + '\n').encode('ascii'))   # raises if not ASCII
        print(f'wrote {path.name}: {len(part)} pairs')
    return 0


if __name__ == '__main__':
    sys.exit(main())
