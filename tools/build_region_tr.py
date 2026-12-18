#!/usr/bin/env python3
"""Türkiye (eu-tr): one nationwide detailed map set from Geofabrik's OpenStreetMap GeoPackage.

  python3 tools/build_region_tr.py fetch   # downloads the source (about 1.55 GB) into derived/regions/eu-tr/source/
  python3 tools/build_region_tr.py build   # writes derived/regions/eu-tr/data/ and Lastbook-Map-eu-tr.zip beside it
  python3 tools/build_region_tr.py demo    # adds an empty library beside data/, then prints the command below
  python3 server.py --data derived/regions/eu-tr/demo --no-index   # the map and the place finder, offline

The id is the one packaging/europe-countries.json already gives Türkiye, eu-tr, so the set can never take a US
state's code. Its box is that file's box (Geofabrik's extract polygon) plus the same 0.15 degree margin a state gets.
Today a country build from packaging/build_packs.py is the low-zoom base only; this adds the OpenStreetMap detail:
streets, buildings, water, land use, rail, named places and help points, through tools/build_map.py unchanged.

Geofabrik publishes one Türkiye extract, so there is nothing to merge. The extract and region steps are the Spain
builder's (tools/build_region_es.py). Only fetch uses the network. Everything stays under derived/regions/eu-tr/, so
no existing map set is touched. A build writes all three outputs (data/, the ZIP and catalog-entry.json) into
build.new/ and checks them there. Only then does it switch them in, together; if a move fails, it puts the previous
build back. So a build that fails or stops leaves the last good build whole and consistent.

Not included: street addresses (there is no open national address register; see docs/MAPS.md), terrain and crops.
"""
import argparse
import json
import math
import os
import shutil
import sqlite3
import sys
import tempfile
import urllib.request
import zipfile
from contextlib import closing
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from engine.setup import install  # noqa: E402
from tools import build_region_es  # noqa: E402

CODE = 'eu-tr'
TITLE = 'Türkiye'
BASE = ROOT / 'derived' / 'regions' / CODE
SOURCE = BASE / 'source'
DATA = BASE / 'data'
GEO = build_region_es.GEO
# Geofabrik keeps the first-of-month snapshots longer than the daily ones.
DATE = '2026-11-01'
EXTRACT = 'europe/turkey/turkey'
SOURCE_SHA256 = 'ef5d0dd3d3b46048251712d7a1cecf740c11e808233e2fa1f31a4a56c4b53fd8'
CREDIT = '© OpenStreetMap contributors (ODbL 1.0)'
CONTENTS = 'Streets, buildings, water, named places and help points'
MARGIN = 0.15
ARCHIVE = f'Lastbook-Map-{CODE}.zip'
OUTPUTS = ('data', ARCHIVE, 'catalog-entry.json')    # one build: switched in together or not at all


def source_url():
    return f'{build_region_es.GEOFABRIK}/{EXTRACT}-{DATE[2:].replace("-", "")}-free.gpkg.zip'


def source_path():
    return SOURCE / source_url().rsplit('/', 1)[-1]


def country_box():
    """packaging/europe-countries.json's box for eu-tr, widened by the margin and rounded outward to 0.01 degree."""
    countries = json.loads((ROOT / 'packaging' / 'europe-countries.json').read_text(encoding='utf-8'))['countries']
    west, south, east, north = countries[CODE]['box']
    return (math.floor((west - MARGIN) * 100) / 100, math.floor((south - MARGIN) * 100) / 100,
            math.ceil((east + MARGIN) * 100) / 100, math.ceil((north + MARGIN) * 100) / 100)


def fetch():
    source = source_path()
    if source.is_file() and build_region_es.sha256(source) == SOURCE_SHA256:
        return
    SOURCE.mkdir(parents=True, exist_ok=True)
    print(f'Fetching {source_url()}', flush=True)
    with tempfile.TemporaryDirectory(dir=SOURCE) as work:
        staged = Path(work) / source.name
        with urllib.request.urlopen(source_url(), timeout=90) as response, staged.open('wb') as f:
            shutil.copyfileobj(response, f, 1024 * 1024)
        if build_region_es.sha256(staged) != SOURCE_SHA256:
            raise ValueError(f'{source.name} does not match the pinned SHA-256.')
        staged.replace(source)


def index_dotless_i(places):
    """Indexes each name with ı also with i, so "Sanliurfa" typed in ASCII finds Şanlıurfa.

    SQLite's unicode61 tokenizer folds ş, ğ, ü, ö, ç and İ to ASCII but keeps the dotless ı apart from i.
    place_fts takes its text from the place table, so the place table keeps the name as written and only the search
    index gets the second spelling. A later 'rebuild' of place_fts would drop it; this runs after the build's own
    rebuild."""
    with closing(sqlite3.connect(places)) as db, db:
        db.execute("INSERT INTO place_fts(place_fts) VALUES ('delete-all')")
        db.execute("""INSERT INTO place_fts(rowid, name, detail)
            SELECT id, CASE WHEN instr(name, 'ı') THEN name || ' ' || replace(name, 'ı', 'i') ELSE name END, detail
            FROM place""")


def map_set(data, bounds):
    """Writes map-set.json for the files under data/derived/geo and checks the set as setup would."""
    files = {p.relative_to(data).as_posix(): p.stat().st_size for p in sorted((data / GEO).iterdir())}
    info = {'name': CODE, 'title': TITLE, 'country': 'TR', 'bounds': list(bounds), 'credit': CREDIT,
            'data_as_of': DATE, 'files': files, 'bytes': sum(files.values())}
    (data / 'map-set.json').write_text(json.dumps(info, ensure_ascii=False) + '\n', encoding='utf-8')
    install.check_map(data)
    return info


def pack(data, archive):
    """Zips the set the way setup unpacks a map, and returns its catalog entry."""
    info = install.check_map(data)
    total = info['bytes'] + (data / 'map-set.json').stat().st_size
    timestamp = date.fromisoformat(DATE).timetuple()[:6]
    staged = archive.with_name(archive.name + '.partial')
    with zipfile.ZipFile(staged, 'w') as z:
        for rel in (*info['files'], 'map-set.json'):
            item = zipfile.ZipInfo(rel, timestamp)
            item.compress_type = zipfile.ZIP_DEFLATED
            with (data / rel).open('rb') as src, z.open(item, 'w', force_zip64=True) as dst:
                shutil.copyfileobj(src, dst, 1024 * 1024)
    if install.check_zip(staged, total, install.map_member)[1] != total:
        raise ValueError(f'{archive.name} unpacked size disagrees with map-set.json.')
    staged.replace(archive)
    file = {'name': archive.name, 'size': archive.stat().st_size, 'sha256': build_region_es.sha256(archive),
            'kind': 'zip'}
    print(f'{file["name"]}: {file["size"]:,} bytes', flush=True)
    return {'id': CODE, 'title': TITLE, 'kind': 'country', 'available': True, 'installed_bytes': total,
            'includes': CONTENTS, 'files': [file]}


def build():
    source = source_path()
    if not source.is_file() or build_region_es.sha256(source) != SOURCE_SHA256:
        raise ValueError(f'{source.name} is missing or has changed. Run fetch first.')

    def databases(geo):
        with tempfile.TemporaryDirectory(dir=BASE) as tmp:
            gpkg = Path(tmp) / 'source.gpkg'
            with zipfile.ZipFile(source) as z, z.open(EXTRACT.rsplit('/', 1)[-1] + '.gpkg') as entry, \
                    gpkg.open('wb') as f:
                shutil.copyfileobj(entry, f, 1024 * 1024)
            build_region_es.region_databases(gpkg, geo, TITLE, {
                'source': source_url(), 'source_sha256': SOURCE_SHA256, 'data_as_of': DATE, 'credit': CREDIT,
            })

    print(f'Building {TITLE} ({CODE})', flush=True)
    publish(BASE, databases)


def publish(base, databases):
    """Builds data/, the ZIP and catalog-entry.json in base/build.new/, checks them, then switches all three in.

    databases(geo) writes national.sqlite, places.sqlite and the other files of derived/geo/. A failure before the
    switch leaves base as it was (build.new/ stays to look at, and the next build clears it)."""
    new = base / 'build.new'
    shutil.rmtree(new, ignore_errors=True)
    (new / 'data' / GEO).mkdir(parents=True)
    databases(new / 'data' / GEO)
    index_dotless_i(new / 'data' / GEO / 'places.sqlite')
    map_set(new / 'data', country_box())
    entry = pack(new / 'data', new / ARCHIVE)
    (new / 'catalog-entry.json').write_text(json.dumps(entry, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    switch(base, new)


def switch(base, new):
    """Moves the outputs in new/ into base, keeping the previous ones in build.old/ until all have moved.

    Renames within one folder, so each move is one step; if any fails, the moves made so far are undone."""
    old = base / 'build.old'
    if old.exists() and any(old.iterdir()):
        raise ValueError(f'{old} holds a previous build from a switch that could not be undone. '
                         'Move its files back beside it, or remove it, then build again.')
    old.mkdir(exist_ok=True)
    moved_old, moved_new = [], []
    try:
        for name in OUTPUTS:
            if (base / name).exists():
                os.replace(base / name, old / name)
                moved_old.append(name)
        for name in OUTPUTS:
            os.replace(new / name, base / name)
            moved_new.append(name)
    except OSError:
        for name in reversed(moved_new):
            os.replace(base / name, new / name)
        for name in reversed(moved_old):
            os.replace(old / name, base / name)
        old.rmdir()     # empty now; if a move back failed, it still holds the previous build and stays
        raise
    shutil.rmtree(old)
    shutil.rmtree(new)


def demo():
    """A data folder for trying the map on its own: the app also needs a library, so this adds an empty one."""
    folder = BASE / 'demo'
    (folder / 'library-data').mkdir(parents=True, exist_ok=True)
    (folder / 'library-data' / 'catalog.json').write_text('[]\n', encoding='utf-8')
    link = folder / 'derived'
    if not link.exists():
        try:
            link.symlink_to(Path('..') / 'data' / 'derived', target_is_directory=True)
        except OSError:       # Windows without symlink rights: a copy works the same
            shutil.copytree(DATA / 'derived', link)
    print(f'python3 server.py --data {folder.relative_to(ROOT)} --no-index')


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('step', choices=('fetch', 'build', 'demo'))
    step = parser.parse_args().step
    try:
        {'fetch': fetch, 'build': build, 'demo': demo}[step]()
    except (OSError, ValueError, zipfile.BadZipFile, sqlite3.Error, install.Refused) as error:
        parser.exit(1, f'{error}\n')


if __name__ == '__main__':
    main()
