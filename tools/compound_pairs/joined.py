#!/usr/bin/env python3
"""Write the pairs reviewed as "same" into web/words.js (JOINED, #333).

    python3 -B tools/compound_pairs/joined.py [--check]

The guide search counts a search word that starts a longer guide word as half a match, unless the longer word is
only the short one with an ending, or a compound of it that the guide uses for the same thing (ash/ashfall). Those
compounds are the pairs compounds.en.json marks "same". This copies them into the JOINED block of web/words.js.
--check writes nothing and exits 1 if the block is out of date. Optional: no contributor test runs this.
"""
import json, re, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
WORDS = HERE.parents[1] / 'web' / 'words.js'
BLOCK = re.compile(r'(  // JOINED begin[^\n]*\n)(.*?)(  // JOINED end\n)', re.S)


def block(pairs):
    same = sorted(k for k, v in pairs.items() if v.get('decision') == 'same')
    lines, line = [], ''
    for k in same:
        item = f"'{k}', "
        if len(line) + len(item) > 112:
            lines.append('    ' + line.rstrip())
            line = ''
        line += item
    if line:
        lines.append('    ' + line.rstrip().rstrip(','))
    return '  const JOINED = new Set([\n' + '\n'.join(lines) + '\n  ]);\n', len(same)


def main():
    pairs = json.loads((HERE / 'compounds.en.json').read_text(encoding='utf-8'))['pairs']
    text = WORDS.read_text(encoding='utf-8')
    m = BLOCK.search(text)
    if not m:
        sys.exit('web/words.js has no JOINED begin/end block')
    new, n = block(pairs)
    if m.group(2) == new:
        print(f'JOINED is up to date ({n} pairs)')
        return
    if '--check' in sys.argv:
        sys.exit(f'JOINED is out of date: run python3 -B tools/compound_pairs/joined.py ({n} pairs reviewed "same")')
    WORDS.write_text(text[:m.start(2)] + new + text[m.end(2):], encoding='utf-8', newline='\n')
    print(f'wrote {n} pairs to JOINED in web/words.js')
    print('web/words.js changed: in the same PR, raise words.js?v= in web/index.html and SHELL in web/sw.js, '
          'or installed copies keep the old JOINED')


if __name__ == '__main__':
    main()
