#!/usr/bin/env python3
"""Build a Great Britain region for Lastbook. Only fetch uses the network.

    python -B tools/build_region_gb.py fetch GB-WLS --root PATH
    python -B tools/build_region_gb.py build GB-WLS --root PATH
    python -B tools/build_region_gb.py check GB-WLS --root PATH

Regions share sources/ and publish separately under CODE/build/.
See docs/MAP-GB.md for the pinned editions and build-only dependency.
"""
import argparse
import csv
import hashlib
import io
import json
import os
import shutil
import sqlite3
import stat
import sys
import tempfile
import time
import urllib.request
import zipfile
from contextlib import closing
from datetime import date
from pathlib import Path
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from engine.setup import install  # noqa: E402
from tools import build_map, build_region_es as regional  # noqa: E402

OSM_TIMESTAMP = '2026-11-01T21:21:36Z'
DATE = OSM_TIMESTAMP[:10]
SNAPSHOT = DATE[2:].replace('-', '')
GEO = regional.GEO
CATALOG = 'manifest-v1.json'
MAP_FILES = ('map.sqlite', 'national.sqlite', 'national-status.json', 'places.sqlite', 'socal-cells.json')
# Display name, Geofabrik path, Code-Point country. GB-LND is the existing
# Lastbook pack id for Greater London, a smaller alternative within GB-ENG.
REGIONS = {
    'GB-ENG': ('England', 'england', 'E92000001'),
    'GB-SCT': ('Scotland', 'scotland', 'S92000003'),
    'GB-WLS': ('Wales', 'wales', 'W92000004'),
    'GB-LND': ('Greater London', 'england/greater-london', 'E92000001'),
}
POSTCODES = 'codepo_gb.zip'
NAMES = 'opname_csv_gb.zip'
OS_API = 'https://api.os.uk/downloads/v1/products/'
OGL = 'https://www.nationalarchives.gov.uk/doc/open-government-licence/version/3/'
ODBL = 'https://opendatacommons.org/licenses/odbl/1-0/'


def extract(code):
    return REGIONS[code][1].split('/')[-1] + f'-{SNAPSHOT}-free.gpkg.zip'


def geofabrik(code, size, digest):
    url = f'{regional.GEOFABRIK}/europe/united-kingdom/{REGIONS[code][1]}/{extract(code)}'
    return {'url': url, 'date': OSM_TIMESTAMP, 'size': size, 'sha256': digest, 'licence': ODBL}


SOURCES = {
    extract('GB-ENG'): geofabrik(
        'GB-ENG', 3146474680, '13992081c7992c7e9b442b08c2dbaf64211cbbf8e78f65ac4cf03fbf2a195f92'),
    extract('GB-SCT'): geofabrik(
        'GB-SCT', 628496319, '3e47eb5de0737b5465e08d34789e67e71b25acb7b28d14fb3f25e6faae8e3b71'),
    extract('GB-WLS'): geofabrik(
        'GB-WLS', 297867241, 'b1c5d3ec774c33edcdd6a6790a8c3a01a06f481d65fd0a5bd75dc0908c56d625'),
    extract('GB-LND'): geofabrik(
        'GB-LND', 214590324, '3a9a1d291b3adc129cdc0691315a53d09dffd18fd6b8a4cada5ba8e822c20cc8'),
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


def sources_for(code):
    return {name: SOURCES[name] for name in (extract(code), POSTCODES, NAMES)}


def verify_source(path, spec):
    if not path.is_file() or path.stat().st_size != spec['size']:
        raise ValueError(f'{path.name} missing or wrong size. Check the pinned edition.')
    if regional.sha256(path) != spec['sha256']:
        raise ValueError(f'{path.name} does not match the pinned SHA-256.')


def fetch(root, code):
    sources = root / 'sources'
    sources.mkdir(parents=True, exist_ok=True)
    for name, spec in sources_for(code).items():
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


def map_bounds(db):
    # build_map indexes the WGS 84 envelope of every retained GeoPackage feature.
    bounds = db.execute('SELECT min(minx),min(miny),max(maxx),max(maxy) FROM feat_idx').fetchone()
    if None in bounds:
        raise ValueError('Extract has no mapped geometry.')
    return list(bounds)


def os_places(sources, code, bounds):
    to_lonlat = grid_converter()
    west, south, east, north = bounds
    _, region_path, country = REGIONS[code]
    country_uri = '/country/' + region_path.split('/')[0]
    # Cross-border features can widen the box. Also require the OS country and,
    # for London, its administrative districts (post towns cross the boundary).
    for row in csv_rows(sources / POSTCODES, 'Data/CSV/'):
        if row[4] != country or (code == 'GB-LND' and not row[8].startswith('E09')):
            continue
        # Some units have no position. A zero pair is not a real grid point.
        if not row[2] or not row[3] or row[2:4] == ['0', '0']:
            continue
        postcode = ''.join(row[0].upper().split())
        lon, lat = to_lonlat(int(row[2]), int(row[3]))
        if west <= lon <= east and south <= lat <= north:
            # The app searches both name and detail. One pin covers both spellings.
            yield f'{postcode[:-3]} {postcode[-3:]}', 'postcode', postcode, lat, lon, 2, 'Code-Point Open'

    for row in csv_rows(sources / NAMES, 'Data/'):
        if row[7] == 'Postcode' or not row[30].endswith(country_uri):
            continue
        if code == 'GB-LND' and row[27] != 'London':
            continue
        lon, lat = to_lonlat(int(row[8]), int(row[9]))
        if not (west <= lon <= east and south <= lat <= north):
            continue
        kind = 'road' if row[7].endswith('Road') else row[7].lower()
        rank = 2 if row[6] == 'populatedPlace' else 4
        # server.places prioritizes matching names over details. Give both OS
        # names an exact match while showing the alternative at the same point.
        names = dict.fromkeys(filter(None, (row[2], row[4])))
        for name in names:
            detail = dict.fromkeys(v for v in (*names, row[18], row[21], row[16]) if v and v != name)
            yield name, kind, ', '.join(detail), lat, lon, rank, 'OS Open Names'


def build_databases(sources, geo, code):
    geo.mkdir(parents=True)
    osm = extract(code)
    metadata = {'source': SOURCES[osm]['url'], 'source_sha256': SOURCES[osm]['sha256'],
                'data_as_of': DATE, 'credit': CREDIT}
    with tempfile.TemporaryDirectory(dir=geo.parent) as tmp:
        gpkg = Path(tmp) / (REGIONS[code][1].split('/')[-1] + '.gpkg')
        with zipfile.ZipFile(sources / osm) as archive, archive.open(gpkg.name) as src, gpkg.open('wb') as dst:
            shutil.copyfileobj(src, dst, 1024 * 1024)
        # R-tree inserts revisit pages all over the file. Keep the two small
        # extracts in memory and give the larger ones a bounded disk cache.
        small = code in ('GB-LND', 'GB-WLS')
        dest = geo / 'national.sqlite'
        with read_db(gpkg) as source, closing(sqlite3.connect(':memory:' if small else dest)) as national:
            if not small:
                national.execute('PRAGMA cache_size=-524288')
            features = build_map.build(source, national, metadata)
            bounds = map_bounds(national)
            regional.build_places(national, geo / 'places.sqlite', REGIONS[code][0])
            if small:
                dest.write_bytes(national.serialize())
        regional.finish_databases(geo, metadata, features)
    print(f'Indexing {code} postcodes and names', flush=True)
    with closing(sqlite3.connect(geo / 'places.sqlite')) as db, db:
        db.execute('PRAGMA cache_size=-131072')
        db.execute('PRAGMA temp_store=MEMORY')
        db.executemany('INSERT INTO place(name,kind,detail,lat,lon,rank,source) VALUES (?,?,?,?,?,?,?)',
                       os_places(sources, code, bounds))
        db.execute("INSERT INTO place_fts(place_fts) VALUES ('rebuild')")
        db.execute("INSERT INTO place_fts(place_fts,rank) VALUES ('integrity-check',1)")


def read_db(path):
    return closing(sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True))


def receipt(data, code):
    files = {(GEO / name).as_posix(): (data / GEO / name).stat().st_size for name in MAP_FILES}
    with read_db(data / GEO / 'national.sqlite') as db:
        bounds = map_bounds(db)
    return {'name': code, 'title': REGIONS[code][0], 'country': 'GB', 'bounds': bounds, 'data_as_of': DATE,
            'sources': sources_for(code), 'credit': CREDIT, 'files': files, 'bytes': sum(files.values())}


def catalog(archive, total, code):
    # Like Spain, an archive catalog. Only a publisher can supply a real download URL.
    file = {'name': archive.name, 'kind': 'zip', 'size': archive.stat().st_size, 'sha256': regional.sha256(archive)}
    entry = {'id': code, 'title': REGIONS[code][0], 'kind': 'region', 'available': True, 'installed_bytes': total,
             'includes': 'Streets, buildings, water, help points, place names and postcodes', 'files': [file]}
    return {'version': 1, 'published': DATE, 'maps': [entry]}


def json_bytes(value):
    return (json.dumps(value, indent=2, ensure_ascii=False) + '\n').encode('utf-8')


def preview(code):
    return {'library-data/catalog.json': [], 'library-data/summary.json': {}, 'pack.json': {'map': code}}


def package(work, code):
    data = work / 'data'
    info = receipt(data, code)
    (data / 'map-set.json').write_bytes(json_bytes(info))
    # Demo-only files for --data. Setup installs maps into an existing library.
    (data / 'library-data').mkdir()
    for rel, value in preview(code).items():
        (data / rel).write_bytes(json_bytes(value))
    archive = work / f'Lastbook-Map-{code}.zip'
    print('Packaging ' + archive.name, flush=True)
    timestamp = date.fromisoformat(DATE).timetuple()[:6]
    with zipfile.ZipFile(archive, 'w') as z:
        for rel in (*info['files'], 'map-set.json'):
            item = zipfile.ZipInfo(rel, timestamp)
            item.compress_type = zipfile.ZIP_DEFLATED
            item.create_system = 3
            with (data / rel).open('rb') as src, z.open(item, 'w', force_zip64=True) as dst:
                shutil.copyfileobj(src, dst, 1024 * 1024)
    (work / CATALOG).write_bytes(json_bytes(catalog(archive, install.map_bytes(data), code)))


def check_databases(geo, code):
    for name in ('map.sqlite', 'national.sqlite', 'places.sqlite'):
        with read_db(geo / name) as db:
            db.execute('PRAGMA cache_size=-131072')
            db.execute('PRAGMA temp_store=MEMORY')
            if db.execute('PRAGMA integrity_check').fetchall() != [('ok',)]:
                raise ValueError(f'{name}: integrity check failed.')
            if name == 'places.sqlite':
                for kind, source in [('postcode', 'Code-Point Open'), ('road', 'OS Open Names')]:
                    row = db.execute('SELECT id,name FROM place WHERE kind=? AND source=? LIMIT 1',
                                     (kind, source)).fetchone()
                    if not row:
                        raise ValueError(f'No {kind} entries.')
                    if kind == 'postcode':
                        for query in (row[1], row[1].replace(' ', '')):
                            if not db.execute('SELECT 1 FROM place_fts WHERE rowid=? AND place_fts MATCH ?',
                                              (row[0], query)).fetchone():
                                raise ValueError('Postcode missing from place_fts.')
                continue
            meta = dict(db.execute('SELECT key,value FROM meta'))
            source = SOURCES[extract(code)]
            if (meta.get('credit') != CREDIT or meta.get('source_sha256') != source['sha256']
                    or meta.get('source') != source['url'] or meta.get('data_as_of') != DATE):
                raise ValueError(f'{name}: bad map credits or source.')
            count = db.execute('SELECT count(*) FROM feat').fetchone()[0]
            if db.execute('SELECT count(*) FROM feat_idx').fetchone()[0] != count:
                raise ValueError('Incomplete spatial index.')
            poi = db.execute('SELECT count(*) FROM poi').fetchone()[0]
            if name == 'national.sqlite':
                layers = {r[0] for r in db.execute('SELECT DISTINCT layer FROM feat')}
                status = json.loads((geo / 'national-status.json').read_text(encoding='utf-8'))
                if not poi or not {'road', 'water', 'bldg', 'place'} <= layers:
                    raise ValueError(f'Missing {code} map layers or help points.')
                if status.get('state') != 'complete' or status.get('features') != count:
                    raise ValueError('Incorrect national map status.')


def validate(work, code):
    print('Checking databases, archive and catalog', flush=True)
    data, archive = work / 'data', work / f'Lastbook-Map-{code}.zip'
    check_replaceable(work, code)
    check_databases(data / GEO, code)
    info = install.check_map(data)
    if info != receipt(data, code):
        raise ValueError('Incorrect GB map receipt.')
    if json.loads((data / GEO / 'socal-cells.json').read_text(encoding='utf-8')) != []:
        raise ValueError('Unexpected base map cells.')
    total = info['bytes'] + (data / 'map-set.json').stat().st_size
    if json.loads((work / CATALOG).read_text(encoding='utf-8')) != catalog(archive, total, code):
        raise ValueError('Archive catalog does not match the map.')
    _, unpacked = install.check_zip(archive, total, install.map_member)
    with zipfile.ZipFile(archive) as z:
        if unpacked != total or set(z.namelist()) != {*info['files'], 'map-set.json'}:
            raise ValueError('Unexpected ZIP members or size.')
        for rel in z.namelist():
            with z.open(rel) as member:
                if hashlib.file_digest(member, 'sha256').hexdigest() != regional.sha256(data / rel):
                    raise ValueError(f'ZIP member differs from data: {rel}')
    print(f'{archive.name}: {archive.stat().st_size:,} bytes, {total:,} installed', flush=True)


def check_path(path, directory):
    info = path.lstat()
    # Also refuse Windows directory junctions and other reparse points.
    if path.is_symlink() or getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise ValueError(f'Unexpected link in build: {path}')
    if not (stat.S_ISDIR if directory else stat.S_ISREG)(info.st_mode):
        raise ValueError(f'Unexpected file type in build: {path}')


def check_replaceable(work, code):
    """Only a complete, unmodified preview library is disposable."""
    check_path(work, directory=True)
    dirs = {'data', 'data/library-data', 'data/derived', 'data/derived/geo'}
    files = {f'Lastbook-Map-{code}.zip', CATALOG, 'data/map-set.json'}
    files.update('data/derived/geo/' + name for name in MAP_FILES)
    files.update('data/' + name for name in preview(code))

    def fail(error):
        raise error

    for folder, subdirs, names in os.walk(work, followlinks=False, onerror=fail):
        for entries, allowed, directory in ((subdirs, dirs, True), (names, files, False)):
            for name in entries:
                path = Path(folder) / name
                rel = path.relative_to(work).as_posix()
                if rel not in allowed:
                    raise ValueError(f'Unexpected path in preview: {path}')
                check_path(path, directory)
                allowed.remove(rel)
    if dirs or files or (install.map_set(work / 'data') or {}).get('name') != code:
        raise ValueError(f'Incomplete or unrelated preview: {work}')
    for rel, value in preview(code).items():
        if (work / 'data' / rel).read_bytes() != json_bytes(value):
            raise ValueError(f'Modified preview metadata: {rel}')


def ascii_text(message):
    return str(message).encode('ascii', 'backslashreplace').decode()


def build(root, code):
    pins = sources_for(code)
    region = root / code
    region.mkdir(parents=True, exist_ok=True)
    live, stage, previous = region / 'build', region / 'build.new', region / 'build.old'

    def preflight():
        check_path(region, directory=True)
        if os.path.lexists(previous):
            raise ValueError(f'Inspect and remove {previous} before rebuilding.')
        if os.path.lexists(live):
            check_replaceable(live, code)
            return True
        return False

    preflight()
    for name, spec in pins.items():
        verify_source(root / 'sources' / name, spec)
    stage.mkdir()  # refuse to clobber another build
    try:
        build_databases(root / 'sources', stage / 'data' / GEO, code)
        package(stage, code)
        validate(stage, code)
        # A long build gives the user time to add files to the live preview.
        replacing = preflight()
        if replacing:
            live.rename(previous)
        try:
            stage.rename(live)
        except BaseException:
            if replacing:
                previous.rename(live)
            raise
    except BaseException:
        shutil.rmtree(stage, ignore_errors=True)
        raise
    # Publication succeeded. A locked old file must never roll back the new map.
    if replacing:
        try:
            shutil.rmtree(previous)
        except OSError as exc:
            print(ascii_text(f'Warning: {code} published. Inspect and remove {previous}: {exc}'),
                  file=sys.stderr)
            return {'retained_old': str(previous), 'cleanup_error': str(exc)}
    return {}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('action', choices=('fetch', 'build', 'check'))
    parser.add_argument('code', choices=REGIONS)
    parser.add_argument('--root', required=True, type=Path)
    args = parser.parse_args()
    root = args.root.resolve()
    start = time.monotonic()
    try:
        if args.action == 'fetch':
            fetch(root, args.code)
        elif args.action == 'build':
            build(root, args.code)
        else:
            validate(root / args.code / 'build', args.code)
    except (OSError, ValueError, ImportError, sqlite3.Error, zipfile.BadZipFile, install.Refused) as exc:
        parser.exit(1, ascii_text(exc) + '\n')
    print(f'{args.action} complete in {time.monotonic() - start:.1f} s')


if __name__ == '__main__':
    main()
