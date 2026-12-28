#!/usr/bin/env python3
"""Build Austria's offline map and independent address index (docs/MAP-AT.md).

    python -B tools/build_region_at.py fetch --out PATH
    python -B tools/build_region_at.py build --out PATH

Only fetch uses the network. PATH holds sources/ and a single replaceable build/.
"""
import argparse
import csv
import hashlib
import io
import json
import os
import re
import shutil
import sqlite3
import sys
import tempfile
import time
import unicodedata
import urllib.request
import zipfile
from contextlib import closing
from datetime import date
from pathlib import Path
from typing import NamedTuple

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from engine import address_search  # noqa: E402
from engine.setup import install  # noqa: E402
from tools import build_map, build_places_gpkg, build_region_es as es  # noqa: E402

CODE = 'eu-at'
COUNTRY = json.loads((ROOT / 'packaging/europe-countries.json').read_text(encoding='utf-8'))['countries'][CODE]
TITLE = COUNTRY['title']
# Same country envelope and margin as packaging/build_packs.py.
BOUNDS = [round(x + pad, 4) for x, pad in zip(COUNTRY['box'], (-.15, -.15, .15, .15))]
STATES = ('Burgenland', 'Kärnten', 'Niederösterreich', 'Oberösterreich', 'Salzburg',
          'Steiermark', 'Tirol', 'Vorarlberg', 'Wien')
MAP_FILES = tuple(f'derived/geo/{name}' for name in
                  ('map.sqlite', 'national.sqlite', 'national-status.json', 'places.sqlite', 'socal-cells.json'))
ADDRESS = 'derived/geo/addresses/AT.sqlite'
MAP_ZIP = 'Lastbook-Map-eu-at.zip'
ADDRESS_ZIP = 'Lastbook-Addresses-AT.zip'
CATALOG = 'manifest-v1.json'
OSM_CREDIT = '© OpenStreetMap contributors via Geofabrik (ODbL 1.0, https://opendatacommons.org/licenses/odbl/1-0/)'
BEV_CREDIT = '© Österreichisches Adressregister, Stichtagsdaten vom 01.04.2026'
BEV_TERMS = (BEV_CREDIT + ' (BEV, CC BY 4.0, https://creativecommons.org/licenses/by/4.0/). '
             'Filtered, reprojected, grouped and indexed for Lastbook.')


class Source(NamedTuple):
    day: str
    url: str
    size: int
    sha256: str

    @property
    def name(self):
        return self.url.rsplit('/', 1)[1]

    def check(self, path):
        if not path.is_file() or path.stat().st_size != self.size or es.sha256(path) != self.sha256:
            raise ValueError(f'{self.name} missing or wrong size/SHA-256. Check sources/ before running fetch.')


OSM = Source('2026-11-01', 'https://download.geofabrik.de/europe/austria/austria-261101-free.gpkg.zip',
             1510193708, '3bab6eb0dd6071c9118fe29f7fe6c9c20fd212cceb3f583a389bef21d18e2c65')
BEV = Source('2026-04-01', 'https://data.bev.gv.at/download/Adressregister/Archiv_Adressregister/'
             'Adresse_Relationale_Tabellen_Stichtagsdaten_20260401.zip',
             98187906, '687b7075efd5834fb130ad458f51bd7f686f38a23b75b45c53b7ba3c6c4e529b')


def fetch(root):
    sources = root / 'sources'
    sources.mkdir(parents=True, exist_ok=True)
    for pin in (OSM, BEV):
        path = sources / pin.name
        if path.exists():
            pin.check(path)
            continue
        print(f'Fetching {pin.name}', flush=True)
        with tempfile.TemporaryDirectory(dir=sources) as tmp:
            staged = Path(tmp) / pin.name
            with urllib.request.urlopen(pin.url, timeout=120) as response, staged.open('wb') as out:
                shutil.copyfileobj(response, out, 1024 * 1024)
            pin.check(staged)
            staged.replace(path)


def projections():
    # Keep PROJ offline and use the Austrian MGI transformation bundled with the wheel.
    from pyproj import Transformer, network
    network.set_network_enabled(False)
    return {str(zone): Transformer.from_crs(zone, 4326, always_xy=True).transform
            for zone in (31254, 31255, 31256)}


def address_rows(archive):
    def rows(name):
        with archive.open(name + '.csv') as stream, io.TextIOWrapper(stream, 'utf-8-sig', newline='') as text:
            yield from csv.DictReader(text, delimiter=';')

    transform = projections()
    streets = {r['SKZ']: (r['STRASSENNAME'], address_search.normalize_de(r['STRASSENNAME']), r['ZUSTELLORT'])
               for r in rows('STRASSE')}
    localities = {r['OKZ']: r['ORTSNAME'] for r in rows('ORTSCHAFT')}
    west, south, east, north = BOUNDS
    for row in rows('ADRESSE'):
        # Never turn a plot number or a range into a single, guessed house.
        number = row['HNR_ADR_ZUSAMMEN'].strip()
        if row['GNRADRESSE'] != '0' or not re.fullmatch(r'[0-9]+ ?[a-zA-Z]?', number):
            continue
        street, norm, city = streets[row['SKZ']]
        if not norm or not city or not re.fullmatch('[0-9]{4}', row['PLZ']):
            continue
        lon, lat = transform[row['EPSG']](float(row['RW']), float(row['HW']))
        if not (west <= lon <= east and south <= lat <= north):
            raise ValueError('Address outside the Austria envelope')
        district = localities[row['OKZ']].removeprefix(city + ',').strip()
        yield (number.replace(' ', '').upper(), street, norm, city, 'AT-' + row['GKZ'][0], row['PLZ'],
               round(lat, 6), round(lon, 6), '' if district == city else district)


def build_addresses(source, path):
    print('Indexing BEV addresses', flush=True)
    path.parent.mkdir(parents=True)
    # Build in memory, then write once to avoid random writes on external drives.
    with zipfile.ZipFile(source) as archive, closing(sqlite3.connect(':memory:')) as db:
        # Berlin's de-1 schema, with the number first in the index for street-prefix lookups.
        db.executescript('''PRAGMA page_size=8192; PRAGMA temp_store=MEMORY;
            CREATE TABLE addr(num TEXT, street TEXT, norm TEXT, city TEXT, state TEXT, zip TEXT,
                              lat REAL, lon REAL, district TEXT);
            CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT);''')
        db.executemany('INSERT INTO addr VALUES (?,?,?,?,?,?,?,?,?)', address_rows(archive))
        count = db.total_changes
        db.execute('CREATE INDEX addr_num_norm ON addr(num,norm)')
        db.execute('CREATE INDEX addr_zip ON addr(zip)')
        db.executemany('INSERT INTO meta VALUES (?,?)', [
            ('region', 'AT'), ('norm', address_search.DE_NORM), ('count', str(count)),
            ('source', BEV_CREDIT), ('credit', BEV_TERMS), ('data_as_of', BEV.day),
            ('url', BEV.url), ('source_sha256', BEV.sha256)])
        db.commit()
        path.write_bytes(db.serialize())
    print(f'{count} addresses', flush=True)


GERMAN = str.maketrans({'ä': 'ae', 'ö': 'oe', 'ü': 'ue', 'ß': 'ss', 'Ä': 'Ae', 'Ö': 'Oe', 'Ü': 'Ue', 'ẞ': 'SS'})


def add_places(data):
    """Keep local display names. unicode61 folds accents but misses ae, oe, ue and ss."""
    with closing(sqlite3.connect(data / es.GEO / 'places.sqlite', uri=True)) as db, db:
        db.executescript('PRAGMA temp_store=MEMORY; PRAGMA journal_mode=OFF; PRAGMA synchronous=OFF;')
        db.execute('ATTACH DATABASE ? AS bev', ((data / ADDRESS).as_uri() + '?mode=ro',))
        # Spain's place writer displays "national_capital" as "national capital".
        db.create_function('place_rank', 1, lambda kind: build_places_gpkg.RANK.get(kind.replace(' ', '_'), 5))
        db.execute('UPDATE place SET rank=place_rank(kind) WHERE rank=1')
        add = 'INSERT INTO place(name,kind,detail,lat,lon,rank,source) '
        # The row with the smallest rowid is a real location in each group, even for
        # winding streets and disjoint postal areas whose centre lies elsewhere.
        street_detail = "zip||' '||city||CASE WHEN district='' THEN '' ELSE ', '||district END"
        for key, fields in [('zip,city', "zip,'postcode area',city,lat,lon,2"),
                            ('street,zip,city,district', f"street,'street',{street_detail},lat,lon,3")]:
            db.execute(add + f'SELECT {fields},? FROM bev.addr WHERE rowid IN '
                       f'(SELECT min(rowid) FROM bev.addr GROUP BY {key}) ORDER BY rowid', (BEV_CREDIT,))
        db.create_function('state_name', 1, lambda code: STATES[int(code[-1]) - 1])
        # Prefer the mapped city centre over a state of the same name (Wien, Salzburg).
        db.execute(add + """SELECT state_name(state),'state','Austria',avg(lat),avg(lon),2,?
                            FROM bev.addr GROUP BY state""", (BEV_CREDIT,))
        db.execute(add + "SELECT 'Österreich','country','Austria',avg(lat),avg(lon),1,? FROM bev.addr", (BEV_CREDIT,))

        def alias(name, detail):
            text = unicodedata.normalize('NFC', name + ' ' + detail)
            alternate = ' '.join(word.translate(GERMAN) for word in text.split() if word != word.translate(GERMAN))
            return f'{detail} ({alternate})' if alternate else detail

        db.create_function('alias', 2, alias)
        db.execute('UPDATE place SET detail=alias(name,detail)')
        db.execute("INSERT INTO place_fts(place_fts) VALUES ('rebuild')")
        db.execute("INSERT INTO place_fts(place_fts,rank) VALUES ('integrity-check',1)")


def build_databases(sources, work):
    data = work / 'data'
    geo = data / es.GEO
    geo.mkdir(parents=True)
    build_addresses(sources / BEV.name, data / ADDRESS)
    print('Extracting Austria GeoPackage', flush=True)
    gpkg = work / 'austria.gpkg'
    with zipfile.ZipFile(sources / OSM.name) as archive, archive.open(gpkg.name) as src, gpkg.open('wb') as dst:
        shutil.copyfileobj(src, dst, 8 * 1024 * 1024)
    meta = {'source': OSM.url, 'source_sha256': OSM.sha256, 'data_as_of': OSM.day, 'credit': OSM_CREDIT}
    with closing(sqlite3.connect(gpkg.as_uri() + '?mode=ro', uri=True)) as source, \
            closing(sqlite3.connect(geo / 'national.sqlite')) as national:
        # Limit scattered writes to the R-tree on external build drives.
        source.execute('PRAGMA mmap_size=2147418112')
        national.executescript('PRAGMA page_size=65536; PRAGMA cache_size=-786432; PRAGMA temp_store=MEMORY;')
        features = build_map.build(source, national, meta)
        es.build_places(national, geo / 'places.sqlite', TITLE)
    gpkg.unlink()
    es.finish_databases(geo, meta, features)
    add_places(data)


def check_databases(data):
    counts = {}
    for rel in (*MAP_FILES, ADDRESS):
        if not rel.endswith('.sqlite'):
            continue
        print(f'Checking {rel}', flush=True)
        with closing(sqlite3.connect((data / rel).as_uri() + '?mode=ro', uri=True)) as db:
            db.execute('PRAGMA cache_size=-262144')
            if db.execute('PRAGMA integrity_check').fetchall() != [('ok',)]:
                raise ValueError(f'Failed SQLite integrity check: {rel}')
            if rel == ADDRESS:
                meta = dict(db.execute('SELECT * FROM meta'))
                counts['addresses'] = db.execute('SELECT count(*) FROM addr').fetchone()[0]
                if (meta.get('norm') != address_search.DE_NORM or meta.get('source') != BEV_CREDIT
                        or meta.get('source_sha256') != BEV.sha256 or meta.get('data_as_of') != BEV.day
                        or meta.get('count') != str(counts['addresses'])):
                    raise ValueError('Bad address metadata')
            elif rel.endswith('/places.sqlite'):
                counts['places'] = db.execute('SELECT count(*) FROM place').fetchone()[0]
                kinds = {row[0] for row in db.execute('SELECT DISTINCT kind FROM place')}
                if not {'postcode area', 'street'} <= kinds or not db.execute(
                        "SELECT 1 FROM place_fts WHERE place_fts MATCH 'Oesterreich'").fetchone():
                    raise ValueError('Missing Austrian places or German spellings in FTS')
            else:
                if dict(db.execute('SELECT * FROM meta')).get('source_sha256') != OSM.sha256:
                    raise ValueError('Wrong map source')
                for table in ('feat', 'feat_idx', 'poi'):
                    db.execute(f'SELECT 1 FROM {table} LIMIT 1')
                if rel.endswith('/national.sqlite'):
                    layers = {row[0] for row in db.execute('SELECT DISTINCT layer FROM feat')}
                    counts['features'] = db.execute('SELECT count(*) FROM feat').fetchone()[0]
                    counts['pois'] = db.execute('SELECT count(*) FROM poi').fetchone()[0]
                    indexed = db.execute('SELECT count(*) FROM feat_idx').fetchone()[0]
                    if not {'road', 'bldg', 'place', 'water'} <= layers or indexed != counts['features']:
                        raise ValueError('Incomplete map or spatial index')
    status = json.loads((data / es.GEO / 'national-status.json').read_text(encoding='utf-8'))
    if not all(counts.values()) or status.get('state') != 'complete' or status.get('features') != counts['features']:
        raise ValueError('Empty database or incomplete national status')
    return counts


def receipt(data):
    sizes = {rel: (data / rel).stat().st_size for rel in MAP_FILES}
    return {'name': CODE, 'title': TITLE, 'country': 'AT', 'bounds': BOUNDS,
            'credit': OSM_CREDIT + ' · ' + BEV_TERMS, 'data_as_of': OSM.day,
            'sources': [pin._asdict() for pin in (OSM, BEV)], 'files': sizes, 'bytes': sum(sizes.values())}


def pack_zip(work, filename, members, day):
    # Spain's pack_map hardcodes ES and takes every direct child of derived/geo.
    # Setup requires addresses in a separate archive with exactly one member.
    print(f'Packing {filename}', flush=True)
    stamp = date.fromisoformat(day).timetuple()[:6]
    with (work / filename).open('wb', buffering=4 * 1024 * 1024) as output, zipfile.ZipFile(output, 'w') as archive:
        for rel in members:
            item = zipfile.ZipInfo(rel, stamp)
            item.compress_type = zipfile.ZIP_DEFLATED
            with (work / 'data' / rel).open('rb') as src, archive.open(item, 'w', force_zip64=True) as dest:
                shutil.copyfileobj(src, dest, 1024 * 1024)


def catalog(work, counts):
    def entry(code, kind, filename, members, includes):
        path = work / filename
        return {'id': code, 'title': TITLE, 'kind': kind, 'available': True, 'includes': includes,
                'installed_bytes': sum((work / 'data' / rel).stat().st_size for rel in members),
                'files': [{'name': filename, 'size': path.stat().st_size, 'sha256': es.sha256(path), 'kind': 'zip'}]}

    region = entry(CODE, 'country', MAP_ZIP, (*MAP_FILES, 'map-set.json'), es.CONTENTS + ', postcode lookup')
    addresses = entry('AT', 'country-addresses', ADDRESS_ZIP, [ADDRESS], 'Street addresses')
    addresses['records'] = counts['addresses']
    return {'version': 1, 'published': OSM.day, 'maps': [region], 'address_indexes': [addresses]}


def check_package(work, counts):
    data = work / 'data'
    if install.check_map(data) != receipt(data):
        raise ValueError('Map receipt does not match the Austria build')
    manifest = json.loads((work / CATALOG).read_text(encoding='utf-8'))
    if manifest != catalog(work, counts):
        raise ValueError('Catalog does not match the staged files')
    for key, names, allowed in (
            ('maps', {*MAP_FILES, 'map-set.json'}, install.map_member),
            ('address_indexes', {ADDRESS}, lambda rel, is_dir: not is_dir and rel == ADDRESS)):
        entry = manifest[key][0]
        path = work / entry['files'][0]['name']
        members, size = install.check_zip(path, entry['installed_bytes'], allowed)
        if size != entry['installed_bytes'] or {info.filename for info, _ in members} != names:
            raise ValueError(f'Wrong contents: {path.name}')
        with zipfile.ZipFile(path) as archive:
            for name in sorted(names):
                with archive.open(name) as stream:
                    if hashlib.file_digest(stream, 'sha256').hexdigest() != es.sha256(data / name):
                        raise ValueError(f'Wrong archived bytes: {name}')


def package(work, counts):
    data = work / 'data'
    # A standalone --data preview, outside the two Setup payloads.
    library = data / 'library-data'
    library.mkdir()
    (library / 'catalog.json').write_text('[]', encoding='utf-8')
    (library / 'summary.json').write_text('{}', encoding='utf-8')
    (data / 'pack.json').write_text(json.dumps({'map': CODE, 'name': TITLE}), encoding='utf-8')
    (data / 'map-set.json').write_text(json.dumps(receipt(data), ensure_ascii=False) + '\n', encoding='utf-8')
    pack_zip(work, MAP_ZIP, (*MAP_FILES, 'map-set.json'), OSM.day)
    pack_zip(work, ADDRESS_ZIP, [ADDRESS], BEV.day)
    (work / CATALOG).write_text(json.dumps(catalog(work, counts), indent=2) + '\n', encoding='utf-8')
    check_package(work, counts)


def check_replaceable(live):
    """Refuse to replace a preview bundle that holds unexpected or modified files."""
    if install.map_name(live / 'data') != CODE:
        raise ValueError('Refusing to replace an unrelated build directory')
    try:
        catalog_data = json.loads((live / 'data/library-data/catalog.json').read_text(encoding='utf-8'))
        summary_data = json.loads((live / 'data/library-data/summary.json').read_text(encoding='utf-8'))
        pack_data = json.loads((live / 'data/pack.json').read_text(encoding='utf-8'))
    except (OSError, ValueError) as exc:
        raise ValueError('Refusing to replace a modified or unreadable preview library') from exc
    if catalog_data != [] or summary_data != {} or pack_data != {'map': CODE, 'name': TITLE}:
        raise ValueError('Refusing to replace a modified or populated preview library')
    expected_dirs = {'data', 'data/derived', 'data/derived/geo', 'data/derived/geo/addresses', 'data/library-data'}
    expected_files = {
        MAP_ZIP,
        ADDRESS_ZIP,
        CATALOG,
        'data/map-set.json',
        'data/pack.json',
        'data/library-data/catalog.json',
        'data/library-data/summary.json',
        *(f'data/{rel}' for rel in (*MAP_FILES, ADDRESS)),
    }
    unexpected = []
    for root, dirs, files in os.walk(live, followlinks=False):
        rel_root = Path(root).relative_to(live)
        for name in list(dirs):
            p = Path(root) / name
            rel = (rel_root / name).as_posix()
            if p.is_symlink() or rel not in expected_dirs:
                unexpected.append(rel)
                dirs.remove(name)
        for name in files:
            p = Path(root) / name
            rel = (rel_root / name).as_posix()
            if p.is_symlink() or rel not in expected_files:
                unexpected.append(rel)
    if unexpected:
        listed = ', '.join(sorted(unexpected)[:5])
        raise ValueError(f'Refusing to replace preview with unexpected files ({listed}). '
                         'Move personal files out before rebuilding.')


def build(root):
    for pin in (OSM, BEV):
        pin.check(root / 'sources' / pin.name)
    work, live, old = (root / name for name in ('build.new', 'build', 'build.old'))
    # No per-file switchover: demo, both ZIPs and catalog always move as a unit.
    if old.exists() and not live.exists():
        old.rename(live)
    if old.exists():
        raise ValueError('Both build and build.old exist. Inspect or remove build.old before rebuilding.')
    if live.exists():
        check_replaceable(live)
    work.mkdir()
    try:
        build_databases(root / 'sources', work)
        counts = check_databases(work / 'data')
        package(work, counts)
        if live.exists():
            check_replaceable(live)
            live.rename(old)
        try:
            work.rename(live)
        except BaseException:
            if old.exists():
                old.rename(live)
            raise
    except BaseException:
        # After a successful rename the work name may already belong to another build.
        shutil.rmtree(work, ignore_errors=True)
        raise
    if old.exists():
        try:
            shutil.rmtree(old)
        except OSError as exc:
            counts['retained_old'] = old.name
            counts['cleanup_error'] = str(exc)
            msg = f'WARNING: {CODE}: published new build, but could not remove {old}: {exc}'
            print(msg.encode('ascii', 'backslashreplace').decode(), file=sys.stderr, flush=True)
    return counts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('fetch', 'build', 'check'))
    parser.add_argument('--out', required=True, type=Path, help='Dedicated Austria build root')
    args = parser.parse_args()
    root = args.out.resolve()
    start = time.monotonic()
    try:
        if args.action == 'fetch':
            fetch(root)
            return
        if args.action == 'build':
            counts = build(root)
        else:
            counts = check_databases(root / 'build' / 'data')
            check_package(root / 'build', counts)
        print(json.dumps(counts), f'in {time.monotonic() - start:.1f} s')
    except (OSError, ImportError, ValueError, KeyError, zipfile.BadZipFile, sqlite3.Error, install.Refused) as exc:
        parser.exit(1, str(exc).encode('ascii', 'backslashreplace').decode() + '\n')


if __name__ == '__main__':
    main()
