#!/usr/bin/env python3
"""Build a review page of the pairs where one reviewer differs from all the others, to look at them again.

Each pair opens with that reviewer's own decision already chosen, and tags show what the others said. The export
is that reviewer's whole file with whatever was changed here, in the same layout as review.html's export.

  python tools/compound_pairs/recheck.py --mine compounds.en.json \
      --other "Claude Opus 5.5=D:/.../claude-opus-5.5.jsonl" --other "Qwen 3.5 9B=llm.json" \
      --skip "acid|acidified,acid|acidifying"                  # -> review-recheck.html
"""
import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import check  # noqa: E402
import compare  # noqa: E402


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('--mine', default=str(HERE / 'compounds.en.json'), help='the reviewed file to re-check')
    ap.add_argument('--other', action='append', required=True, metavar='NAME=FILE',
                    help='another review (reviewed file or LLM answer); repeat for each')
    ap.add_argument('--skip', default='')
    ap.add_argument('--ref', default='origin/main')
    ap.add_argument('--topics-dir')
    ap.add_argument('--page', default=str(HERE / 'review-recheck.html'))
    a = ap.parse_args(argv)

    mine_path = Path(a.mine)
    reviewed = json.loads(mine_path.read_text(encoding='utf-8'))
    mine = {k: v.get('decision') for k, v in reviewed['pairs'].items()}
    others = {}
    for spec in a.other:
        name, _, path = spec.partition('=')
        if not path:
            sys.exit(f'--other needs NAME=FILE, got {spec!r}')
        others[name.strip()] = compare.load(path.strip())
    skip = {k.strip() for k in a.skip.split(',') if k.strip()}

    found = check.pairs(check.index(check.load_topics(None if a.topics_dir else a.ref, a.topics_dir)))
    items = []
    for k in sorted(mine):
        votes = {n: r.get(k) for n, r in others.items()}
        if (k in skip or mine[k] not in compare.DECIDED or k not in found
                or not all(v in compare.DECIDED for v in votes.values())):
            continue
        if len(set(votes.values())) == 1 and mine[k] not in votes.values():
            items.append(dict(key=k, bucket='recheck', old_decision=mine[k], old_in=None, others=votes, **found[k]))

    pending = {'generator': reviewed.get('generator'), 'locale': reviewed.get('locale', 'en'),
               'vocab_sha256': reviewed.get('vocab_sha256'), 'built_from': reviewed.get('built_from'),
               'source': 'recheck of ' + mine_path.name, 'reviewed_generator': reviewed.get('generator'),
               'hash_changed': False, 'gone': [], 'autosave': 'compound-pairs-recheck', 'pairs': items}
    check.write_page(Path(a.page), reviewed, pending, mine_path.name)
    print(f'{len(items)} pairs where {mine_path.name} differs from {" and ".join(others)} (who agree); '
          f'wrote {Path(a.page).name}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
