#!/usr/bin/env python3
"""Add, list or remove a code repository in LastbookCode (beside the data folder).

The app never fetches from the network. Pass a folder, a .zip, or a git bundle already
on this computer. Official pack snapshots under library-data/code/ are listed but cannot
be removed with this tool.

  python3 tools/add_code_source.py --data /path/to/LastbookData /path/to/folder-or-zip
  python3 tools/add_code_source.py --data /path/to/LastbookData --list
  python3 tools/add_code_source.py --data /path/to/LastbookData --remove mycode-example
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def main(argv=None):
    p = argparse.ArgumentParser(description='Add a local folder, zip or git bundle as a Lastbook code source.')
    p.add_argument('--data', help='data folder holding library-data/ (or set LASTBOOK_DATA)')
    p.add_argument('--list', action='store_true', help='list official and user code sources')
    p.add_argument('--remove', metavar='ID', help='remove a user-added code source by id')
    p.add_argument('--title', help='title to show in the library (defaults to the folder name)')
    p.add_argument('source', nargs='?', help='folder, .zip or git bundle already on this computer')
    args = p.parse_args(argv)
    if args.data:
        os.environ['LASTBOOK_DATA'] = str(Path(args.data).expanduser().resolve())
    # Import after LASTBOOK_DATA is set: engine.paths reads it once.
    from engine import code_sources

    try:
        if args.list:
            rows = code_sources.repos()
            if not rows:
                print('No code sources yet.')
                return 0
            for r in rows:
                loc = f"{r['id']}  {r['title']}  {r['trust']}  {r['files']} files"
                if r.get('commit'):
                    loc += f"  {r['commit'][:12]}"
                if r.get('license'):
                    loc += f"  {r['license']}"
                if r.get('missing'):
                    loc += '  (unavailable)'
                print(loc)
            return 0
        if args.remove:
            code_sources.remove(args.remove)
            print(f'Removed {args.remove}.')
            return 0
        if not args.source:
            p.error('pass a folder, zip or git bundle, or use --list / --remove')
        rec = code_sources.add(args.source, title=args.title)
        print(f"Added {rec['id']}: {rec['title']} ({rec['files']} files, {rec['bytes']} bytes).")
        return 0
    except code_sources.Refused as e:
        print(e, file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
