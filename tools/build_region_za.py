#!/usr/bin/env python3
"""Build a South African street map from a local Geofabrik GeoPackage ZIP.

This runs on the build machine, never in the app. No download or publication.
See docs/MAP-ZA.md.
"""
import argparse
from contextlib import closing
from datetime import date
import json
from pathlib import Path
import re
import shutil
import sqlite3
import sys
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from engine.setup import install
from tools import build_region_es as regions

CODE = 'ZA'
TITLE = 'South Africa'
CREDIT = '© OpenStreetMap contributors (ODbL 1.0)'
SOURCE = 'https://download.geofabrik.de/africa/south-africa/'
CONTENTS = 'Streets, buildings, water, named places and mapped help points'
OUT = ROOT / 'derived/regions/south-africa'


def build(source, expected, data_as_of, out):
    source, out = Path(source).resolve(), Path(out).resolve()
    if not re.fullmatch(r'[0-9a-f]{64}', expected):
        raise ValueError('Supply the SHA-256 of the dated Geofabrik ZIP.')
    stamp = date.fromisoformat(data_as_of)
    if stamp.isoformat() != data_as_of or stamp < date(1980, 1, 1):
        raise ValueError('Supply a snapshot date in YYYY-MM-DD form.')
    snapshot = f'south-africa-{data_as_of[2:].replace("-", "")}-free.gpkg.zip'
    if source.name != snapshot:
        raise ValueError(f'Use the dated South Africa extract: {snapshot}.')
    if regions.sha256(source) != expected:
        raise ValueError('Source ZIP SHA-256 does not match.')
    out.mkdir(parents=True, exist_ok=True)
    # A new staging directory means a broken build cannot replace an earlier archive.
    with tempfile.TemporaryDirectory(dir=out) as tmp:
        work = Path(tmp)
        geo = work / CODE / regions.GEO
        geo.mkdir(parents=True)
        gpkg = work / 'south-africa.gpkg'
        with zipfile.ZipFile(source) as z:
            names = [n for n in z.namelist()
                     if Path(n).name == 'south-africa.gpkg' and not n.endswith('/')]
            if len(names) != 1:
                raise ValueError('Expected exactly one south-africa.gpkg in the ZIP.')
            # Read the named member, not arbitrary archive paths.
            with z.open(names[0]) as member, gpkg.open('wb') as f:
                shutil.copyfileobj(member, f, 1024 * 1024)
        metadata = {'source': SOURCE + snapshot, 'source_sha256': expected,
                    'data_as_of': data_as_of, 'credit': CREDIT}
        regions.region_databases(gpkg, geo, TITLE, metadata)
        gpkg.unlink()
        with closing(sqlite3.connect(geo / 'national.sqlite')) as db:
            # Use the actual feature envelope, not an administrative boundary claim.
            bounds = db.execute('SELECT MIN(minx),MIN(miny),MAX(maxx),MAX(maxy) FROM feat_idx').fetchone()
            if not (bounds[0] is not None and 0 < bounds[0] < bounds[2] < 50
                    and -50 < bounds[1] < bounds[3] < 0):
                raise ValueError('Feature bounds are not in southern Africa.')
        entry = regions.pack_map(work, CODE, TITLE, bounds, CONTENTS,
                                 country=CODE, credit=CREDIT, data_as_of=data_as_of)
        # This is a review catalog, not a release manifest served by Lastbook.
        catalog = work / 'map-review.json'
        catalog.write_text(json.dumps({'source': metadata, 'map': entry}, indent=2,
                                      ensure_ascii=False) + '\n', encoding='utf-8')
        archive = entry['files'][0]['name']
        (work / archive).replace(out / archive)
        catalog.replace(out / catalog.name)
        return entry


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('--sha256', required=True)
    parser.add_argument('--data-as-of', required=True)
    parser.add_argument('--out', type=Path, default=OUT)
    args = parser.parse_args()
    try:
        build(args.source, args.sha256, args.data_as_of, args.out)
    except (OSError, ValueError, zipfile.BadZipFile, sqlite3.Error, install.Refused) as error:
        parser.exit(1, f'{error}\n')


if __name__ == '__main__':
    main()
