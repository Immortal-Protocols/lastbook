#!/usr/bin/env python3
"""Build Greater London for Lastbook. Only fetch uses the network.

    python -B tools/build_region_gb_london.py fetch --root PATH
    python -B tools/build_region_gb_london.py build --root PATH
    python -B tools/build_region_gb_london.py check --root PATH

Use a dedicated build folder. Its sources/ can be shared across rebuilds.
See docs/MAP-GB-LND.md for the pinned editions and build-only dependency.
"""
import argparse
import csv
import hashlib
import io
import json
import shutil
import sqlite3
import sys
import tempfile
import time
import urllib.request
import zipfile
from contextlib import closing
from pathlib import Path
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from engine.setup import install  # noqa: E402
from tools import build_map, build_region_es as regional  # noqa: E402

REGION = 'GB-LND'  # Lastbook pack id for Greater London, not an ISO subdivision.
TITLE = 'Greater London'
DATE = '2026-11-01'
GEO = regional.GEO
ARCHIVE = f'Lastbook-Map-{REGION}.zip'
CATALOG = 'manifest-v1.json'
MAP_FILES = ('map.sqlite', 'national.sqlite', 'national-status.json', 'places.sqlite', 'socal-cells.json')
PREVIEW = {'library-data/catalog.json': [], 'library-data/summary.json': {}, 'pack.json': {'map': REGION}}
OSM = 'greater-london-261101-free.gpkg.zip'
POSTCODES = 'codepo_gb.zip'
NAMES = 'opname_csv_gb.zip'
OS_API = 'https://api.os.uk/downloads/v1/products/'
OGL = 'https://www.nationalarchives.gov.uk/doc/open-government-licence/version/3/'
ODBL = 'https://opendatacommons.org/licenses/odbl/1-0/'
SOURCES = {
    OSM: {
        'url': 'https://download.geofabrik.de/europe/united-kingdom/england/greater-london/' + OSM,
        'date': '2026-11-01T21:21:36Z', 'size': 214590324, 'licence': ODBL,
        'sha256': '3a9a1d291b3adc129cdc0691315a53d09dffd18fd6b8a4cada5ba8e822c20cc8',
    },
    POSTCODES: {
        'url': OS_API + 'CodePointOpen/downloads?area=GB&format=CSV&redirect',
        'path': '/downloads/CodePointOpen/2026-11/allGB/CSV/' + POSTCODES,
        'date': '2026-11', 'size': 14470875, 'licence': OGL,
        'sha256': '2b1718d5f63d4eabb44c61c7b801586908f0cc7cf820844affa97ed2ce4c439a',
    },
    NAMES: {
        'url': OS_API + 'OpenNames/downloads?area=GB&format=CSV&redirect',
        'path': '/downloads/OpenNames/2026-10/allGB/CSV/' + NAMES,
        'date': '2026-10', 'size': 103312081, 'licence': OGL,
        'sha256': '81ee5ba2c96d8fe5ddbf83fb4f9928e8740563618c6c5eb9376280b399a74532',
    },
}
# The wording, including the final punctuation, differs in the two Doc/licence.txt files.
CREDIT = f"""© OpenStreetMap contributors (via Geofabrik). https://www.openstreetmap.org/copyright
Open Database License (ODbL) 1.0: {ODBL}
Open Government Licence v3.0: {OGL}
Code-Point Open:
Contains Ordnance Survey data © Crown copyright and database right 2026.
Contains Royal Mail data © Royal Mail copyright and database right 2026.
Contains National Statistics data © Crown copyright and database right 2026.
OS Open Names:
Contains OS data © Crown Copyright and database rights 2026.
Contains Royal Mail data © Royal Mail copyright and database right 2026.
Contains National Statistics data © Crown copyright and database right 2026"""


def verify_source(path, spec):
    if not path.is_file() or path.stat().st_size != spec['size']:
        raise ValueError(f'{path.name} missing or wrong size. Check the pinned edition.')
    if regional.sha256(path) != spec['sha256']:
        raise ValueError(f'{path.name} does not match the pinned SHA-256.')


def fetch(root):
    sources = root / 'sources'
    sources.mkdir(parents=True, exist_ok=True)
    for name, spec in SOURCES.items():
        target = sources / name
        if target.exists():
            verify_source(target, spec)
            continue
        print(f'Fetching {name}', flush=True)
        with tempfile.TemporaryDirectory(dir=sources) as tmp:
            path = Path(tmp) / name
            with urllib.request.urlopen(spec['url'], timeout=120) as response, path.open('wb') as out:
                # OS issues expiring signed links. Pin the dated path, never the token.
                if 'path' in spec and urlsplit(response.url).path != spec['path']:
                    raise ValueError(f'{name}: OS no longer serves the pinned edition.')
                shutil.copyfileobj(response, out, 1024 * 1024)
            verify_source(path, spec)
            path.replace(target)


def grid_converter():
    """British National Grid to lon, lat. Fix the operation even if local PROJ grids differ."""
    from pyproj import Transformer

    # Inverse British National Grid, OSGB36 to WGS 84 (6), then decimal degrees.
    return Transformer.from_pipeline(
        '+proj=pipeline +step +inv +proj=tmerc +lat_0=49 +lon_0=-2 +k=0.9996012717 '
        '+x_0=400000 +y_0=-100000 +ellps=airy +step +proj=push +v_3 '
        '+step +proj=cart +ellps=airy +step +proj=helmert +x=446.448 +y=-125.157 +z=542.06 '
        '+rx=0.15 +ry=0.247 +rz=0.842 +s=-20.489 +convention=position_vector '
        '+step +inv +proj=cart +ellps=WGS84 +step +proj=pop +v_3 '
        '+step +proj=unitconvert +xy_in=rad +xy_out=deg'
    ).transform


def csv_rows(path, prefix):
    with zipfile.ZipFile(path) as archive:
        for name in sorted(archive.namelist()):
            if name.startswith(prefix) and name.endswith('.csv'):
                with io.TextIOWrapper(archive.open(name), encoding='utf-8-sig', newline='') as stream:
                    yield from csv.reader(stream)


def os_places(sources):
    to_lonlat = grid_converter()
    # DC is the district, including the City of London. Post towns cross the boundary.
    for row in csv_rows(sources / POSTCODES, 'Data/CSV/'):
        if not row[8].startswith('E09'):
            continue
        code = ''.join(row[0].upper().split())
        lon, lat = to_lonlat(int(row[2]), int(row[3]))
        # server.places searches name AND detail as a single FTS index. One pin for both spellings.
        yield f'{code[:-3]} {code[-3:]}', 'postcode', code, lat, lon, 2, 'Code-Point Open'

    # All London rows in the pinned edition are in the TQ and TL grid squares.
    for row in csv_rows(sources / NAMES, ('Data/TQ', 'Data/TL')):
        if row[27] != 'London' or row[7] == 'Postcode':
            continue
        name, local_type = row[2], row[7]
        kind = 'road' if local_type.endswith('Road') else local_type.lower()
        detail = ', '.join(dict.fromkeys(v for v in (row[4], row[18], row[21], row[16]) if v and v != name))
        lon, lat = to_lonlat(int(row[8]), int(row[9]))
        yield name, kind, detail, lat, lon, 2 if row[6] == 'populatedPlace' else 4, 'OS Open Names'


def build_databases(sources, geo):
    geo.mkdir(parents=True)
    metadata = {'source': SOURCES[OSM]['url'], 'source_sha256': SOURCES[OSM]['sha256'],
                'data_as_of': DATE, 'credit': CREDIT}
    with tempfile.TemporaryDirectory(dir=geo.parent) as tmp:
        gpkg = Path(tmp) / 'greater-london.gpkg'
        with zipfile.ZipFile(sources / OSM) as archive, archive.open(gpkg.name) as src, gpkg.open('wb') as dst:
            shutil.copyfileobj(src, dst, 1024 * 1024)
        # R-tree insertions revisit pages all over the file. Build this city-sized
        # index in memory, then write the finished database sequentially.
        with read_db(gpkg) as source, closing(sqlite3.connect(':memory:')) as national:
            features = build_map.build(source, national, metadata)
            regional.build_places(national, geo / 'places.sqlite', TITLE)
            with closing(sqlite3.connect(geo / 'national.sqlite')) as out:
                national.backup(out)
        regional.finish_databases(geo, metadata, features)
    print('Indexing London postcodes and names', flush=True)
    with closing(sqlite3.connect(geo / 'places.sqlite')) as db, db:
        db.executemany('INSERT INTO place(name,kind,detail,lat,lon,rank,source) VALUES (?,?,?,?,?,?,?)',
                       os_places(sources))
        db.execute("INSERT INTO place_fts(place_fts) VALUES ('rebuild')")
        db.execute("INSERT INTO place_fts(place_fts,rank) VALUES ('integrity-check',1)")


def read_db(path):
    return closing(sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True))


def receipt(data):
    files = {(GEO / name).as_posix(): (data / GEO / name).stat().st_size for name in MAP_FILES}
    # Match the coverage box the app displays, computed from the actual help points.
    with read_db(data / GEO / 'national.sqlite') as db:
        bounds = list(db.execute('SELECT min(lon),min(lat),max(lon),max(lat) FROM poi').fetchone())
    return {'name': REGION, 'title': TITLE, 'country': 'GB', 'bounds': bounds, 'data_as_of': DATE,
            'sources': SOURCES, 'credit': CREDIT, 'files': files, 'bytes': sum(files.values())}


def catalog(archive, total):
    # Like Spain, an archive catalog. Only a publisher can supply a real download URL.
    file = {'name': ARCHIVE, 'kind': 'zip', 'size': archive.stat().st_size, 'sha256': regional.sha256(archive)}
    entry = {'id': REGION, 'title': TITLE, 'kind': 'region', 'available': True, 'installed_bytes': total,
             'includes': 'Streets, buildings, water, help points, place names and postcodes', 'files': [file]}
    return {'version': 1, 'published': DATE, 'maps': [entry]}


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + '\n', encoding='utf-8', newline='\n')


def package(work):
    data = work / 'data'
    info = receipt(data)
    write_json(data / 'map-set.json', info)
    # Demo-only files for --data. Setup installs maps into an existing library.
    (data / 'library-data').mkdir()
    for rel, value in PREVIEW.items():
        write_json(data / rel, value)
    archive = work / ARCHIVE
    print('Packaging ' + ARCHIVE, flush=True)
    with zipfile.ZipFile(archive, 'w') as z:
        for rel in (*info['files'], 'map-set.json'):
            item = zipfile.ZipInfo(rel, (2026, 11, 1, 0, 0, 0))
            item.compress_type = zipfile.ZIP_DEFLATED
            item.create_system = 3
            with (data / rel).open('rb') as src, z.open(item, 'w', force_zip64=True) as dst:
                shutil.copyfileobj(src, dst, 1024 * 1024)
    write_json(work / CATALOG, catalog(archive, install.map_bytes(data)))


def check_databases(geo):
    for name in ('map.sqlite', 'national.sqlite', 'places.sqlite'):
        with read_db(geo / name) as db:
            if db.execute('PRAGMA integrity_check').fetchall() != [('ok',)]:
                raise ValueError(f'{name}: integrity check failed.')
            if name == 'places.sqlite':
                for kind in ('postcode', 'road'):
                    row = db.execute('SELECT id,name,detail FROM place WHERE kind=? LIMIT 1', (kind,)).fetchone()
                    if not row:
                        raise ValueError(f'No {kind} entries.')
                    if kind == 'postcode':
                        for query in (row[1], row[1].replace(' ', '')):
                            if not db.execute('SELECT 1 FROM place_fts WHERE rowid=? AND place_fts MATCH ?',
                                              (row[0], query)).fetchone():
                                raise ValueError('Postcode missing from place_fts.')
                continue
            meta = dict(db.execute('SELECT key,value FROM meta'))
            if meta.get('credit') != CREDIT or meta.get('source_sha256') != SOURCES[OSM]['sha256']:
                raise ValueError(f'{name}: bad map credits or source.')
            count = db.execute('SELECT count(*) FROM feat').fetchone()[0]
            if db.execute('SELECT count(*) FROM feat_idx').fetchone()[0] != count:
                raise ValueError('Incomplete spatial index.')
            poi = db.execute('SELECT count(*) FROM poi').fetchone()[0]
            if name == 'national.sqlite':
                layers = {r[0] for r in db.execute('SELECT DISTINCT layer FROM feat')}
                status = json.loads((geo / 'national-status.json').read_text(encoding='utf-8'))
                if not poi or not {'road', 'water', 'bldg', 'place'} <= layers:
                    raise ValueError('Missing London map layers or help points.')
                if status.get('state') != 'complete' or status.get('features') != count:
                    raise ValueError('Incorrect national map status.')


def validate(work):
    print('Checking databases, archive and catalog', flush=True)
    data, archive = work / 'data', work / ARCHIVE
    for rel, value in PREVIEW.items():
        if json.loads((data / rel).read_text(encoding='utf-8')) != value:
            raise ValueError(f'Incorrect preview metadata: {rel}')
    check_databases(data / GEO)
    info = install.check_map(data)
    if info != receipt(data):
        raise ValueError('Incorrect GB map receipt.')
    total = info['bytes'] + (data / 'map-set.json').stat().st_size
    if json.loads((work / CATALOG).read_text(encoding='utf-8')) != catalog(archive, total):
        raise ValueError('Archive catalog does not match the map.')
    _, unpacked = install.check_zip(archive, total, install.map_member)
    with zipfile.ZipFile(archive) as z:
        if unpacked != total or set(z.namelist()) != {*info['files'], 'map-set.json'}:
            raise ValueError('Unexpected ZIP members or size.')
        for rel in z.namelist():
            with z.open(rel) as member:
                if hashlib.file_digest(member, 'sha256').hexdigest() != regional.sha256(data / rel):
                    raise ValueError(f'ZIP member differs from data: {rel}')
    print(f'{ARCHIVE}: {archive.stat().st_size:,} bytes, {total:,} installed', flush=True)


def build(root):
    # Move one directory so a new ZIP can never appear alongside an older catalog.
    live, stage, backup = root / 'build', root / 'build.new', root / 'build.old'
    if backup.exists() and not live.exists():
        backup.rename(live)  # interrupted after the first rename
    if backup.exists() or (live.exists() and install.map_name(live / 'data') != REGION):
        raise ValueError('Check existing build or build.old before replacing it.')
    for name, spec in SOURCES.items():
        verify_source(root / 'sources' / name, spec)
    stage.mkdir()  # refuse to clobber another build
    try:
        build_databases(root / 'sources', stage / 'data' / GEO)
        package(stage)
        validate(stage)
        if live.exists():
            live.rename(backup)
        try:
            stage.rename(live)
        except BaseException:
            if backup.exists():
                backup.rename(live)
            raise
    except BaseException:
        shutil.rmtree(stage, ignore_errors=True)
        raise
    if backup.exists():
        shutil.rmtree(backup)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('fetch', 'build', 'check'))
    parser.add_argument('--root', required=True, type=Path)
    args = parser.parse_args()
    root = args.root.resolve()
    start = time.monotonic()
    try:
        if args.action == 'fetch':
            fetch(root)
        elif args.action == 'build':
            build(root)
        else:
            validate(root / 'build')
    except (OSError, ValueError, ImportError, sqlite3.Error, zipfile.BadZipFile, install.Refused) as exc:
        parser.exit(1, str(exc).encode('ascii', 'backslashreplace').decode() + '\n')
    print(f'{args.action} complete in {time.monotonic() - start:.1f} s')


if __name__ == '__main__':
    main()
