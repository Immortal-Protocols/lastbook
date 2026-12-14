#!/usr/bin/env python3
"""Turn a downloaded Geofabrik GeoPackage ZIP into a Lastbook map for Setup."""
import argparse
import json
import re
import shutil
import sqlite3
import sys
import tempfile
import zipfile
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from engine.setup import install, manifest  # noqa: E402
from tools import region_map  # noqa: E402

PRESETS = {
    'na-mx': ('MX', 'México', 'north-america/mexico/mexico'),
    'na-cr': ('CR', 'Costa Rica', 'central-america/costa-rica/costa-rica'),
}
CREDIT = '© OpenStreetMap contributors (ODbL 1.0), via Geofabrik'
INCLUDES = 'Streets, buildings, water, named places and help points from OpenStreetMap'


def build(code, source, output, *, name=None):
    if code in PRESETS:
        country, title, expected = PRESETS[code]
        title = name or title
    else:
        country, title, expected = code.upper(), name, None
        if not re.fullmatch(r'[A-Z]{2}', country) or not title or not title.strip():
            raise ValueError('Supply a two-letter country code and --name, or use na-mx or na-cr.')
        code = next((preset for preset, (iso, _, _) in PRESETS.items() if iso == country),
                    f'country-{country.lower()}')
        if code in PRESETS:
            expected = PRESETS[code][2]
    title = title.strip()
    output = output.resolve()
    if output.exists():
        raise FileExistsError(f'{output} already exists. Choose a new output folder.')
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        work = Path(tmp)
        geo = work / code / region_map.GEO
        geo.mkdir(parents=True)
        with zipfile.ZipFile(source) as archive:
            readme = archive.read('README').decode('utf-8')
            snapshot = re.search(r'\bdata as of (\d{4}-\d{2}-\d{2})T\d{2}:\d{2}:\d{2}Z\b', readme)
            if not snapshot:
                raise ValueError('The Geofabrik README has no OpenStreetMap snapshot date.')
            data_as_of = snapshot[1]
            origin = re.search(r'^https://download\.geofabrik\.de/((?:[a-z0-9-]+/)+[a-z0-9-]+)-latest-free\.gpkg\.zip\s*$',
                               readme, re.MULTILINE)
            if not origin or (expected and origin[1] != expected):
                raise ValueError('The Geofabrik README does not identify the expected extract.')
            filename = origin[1].rsplit('/', 1)[-1]
            gpkg = work / (filename + '.gpkg')
            with archive.open(gpkg.name) as src, gpkg.open('wb') as dst:
                shutil.copyfileobj(src, dst, 1024 * 1024)
        metadata = {
            'source': origin[0].strip(),
            'source_sha256': region_map.sha256(source), 'data_as_of': data_as_of, 'credit': CREDIT,
        }
        region_map.region_databases(gpkg, geo, title, metadata)
        gpkg.unlink()
        with closing(sqlite3.connect((geo / 'national.sqlite').as_uri() + '?mode=ro', uri=True)) as db:
            bounds = db.execute('SELECT min(minx), min(miny), max(maxx), max(maxy) FROM feat_idx').fetchone()
        entry = region_map.pack_map(work, code, title, bounds, INCLUDES,
                                    country=country, data_as_of=data_as_of, credit=CREDIT, kind='country')
        file = entry['files'][0]
        file['url'] = f'https://downloads.lastbook.org/maps/{data_as_of}/{file["name"]}'
        catalog = {'version': 1, 'published': data_as_of, 'maps': [entry]}
        if manifest.validate(catalog) is None:
            raise ValueError('The generated map entry did not pass Setup manifest validation.')
        release = work / 'release'
        release.mkdir()
        (work / file['name']).rename(release / file['name'])
        (release / 'manifest-v1.json').write_text(json.dumps(catalog, ensure_ascii=False, indent=2) + '\n',
                                                  encoding='utf-8')
        release.rename(output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('country', help='two-letter ISO country code, or na-mx or na-cr')
    parser.add_argument('source', type=Path, help='local Geofabrik free GeoPackage ZIP')
    parser.add_argument('output', type=Path, help='new directory for the Lastbook ZIP and manifest entry')
    parser.add_argument('--name', help='country name displayed in Setup (required with a two-letter code)')
    args = parser.parse_args()
    try:
        build(args.country, args.source, args.output, name=args.name)
    except (OSError, ValueError, KeyError, zipfile.BadZipFile, sqlite3.Error, install.Refused) as error:
        parser.exit(1, f'{error}\n')


if __name__ == '__main__':
    main()
