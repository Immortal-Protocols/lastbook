#!/usr/bin/env python3
"""Build a Dutch province from a pinned Geofabrik extract. Only fetch uses the network.

    python -B tools/build_region_nl.py fetch --province NL-FL --out D:/lastbook-builds/nl
    python -B tools/build_region_nl.py build --province NL-FL --out D:/lastbook-builds/nl
    python -B tools/build_region_nl.py check --province NL-FL --out D:/lastbook-builds/nl
"""
import argparse
import hashlib
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import time
import urllib.request
import zipfile
from contextlib import closing
from datetime import date
from pathlib import Path
from typing import NamedTuple

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from engine.paths import ro_uri  # noqa: E402
from engine.setup import install  # noqa: E402
from tools import build_map, build_places_gpkg  # noqa: E402
from tools.build_region_es import GEO, PLACE_SCHEMA, finish_databases, sha256  # noqa: E402

AS_OF = '2026-11-01T21:21:36Z'
DATE = AS_OF[:10]
CREDIT = ('© OpenStreetMap contributors via Geofabrik (ODbL 1.0) '
          'https://www.openstreetmap.org/copyright https://opendatacommons.org/licenses/odbl/1-0/')
FILES = ('map.sqlite', 'national.sqlite', 'national-status.json', 'places.sqlite', 'socal-cells.json')


class Region(NamedTuple):
    title: str
    slug: str
    size: int
    digest: str

    @property
    def filename(self):
        return f"{self.slug}-{DATE[2:].replace('-', '')}-free.gpkg.zip"

    @property
    def url(self):
        return f'https://download.geofabrik.de/europe/netherlands/{self.slug}/{self.filename}'


REGIONS = {
    'NL-DR': Region('Drenthe', 'drenthe', 112274059, '54f54c6aa986f34d7e1ca4eac53bbe18eb61b60ba83a6c5a72b8ab2d1100ca82'),
    'NL-FL': Region('Flevoland', 'flevoland', 65349006, '496f547abafba4f8a70f4035a0d492ddbc73d0cc53292e646fd1db093e073fa9'),
    'NL-FR': Region('Fryslân', 'friesland', 174883792, 'c9d677eb74b74fe0d385629515d4038aeadad244e01a6085add57d6f9d224b22'),
    'NL-GE': Region('Gelderland', 'gelderland', 325944734, 'b8b6fb4c3d0c68e5c81cadb4ea989d21283c57f724756485966bb9f012c1a441'),
    'NL-GR': Region('Groningen', 'groningen', 96905331, '9af55babf1bfcffaf431fc6a96fd457484ca00b4805b0f18796fcbd7305a2c98'),
    'NL-LI': Region('Limburg', 'limburg', 169583164, '8edfeb3583397b5732ad78cb7f32a16a1af7d98b4f7c559ce743763095bbfe32'),
    'NL-NB': Region('Noord-Brabant', 'noord-brabant', 356654835, '601724063f6063097fb3e140d690a78b630ae0123bfcedb5850de1229d3f074e'),
    'NL-NH': Region('Noord-Holland', 'noord-holland', 317477455, '47c975b6e8cdd7940ad62fb7fab7f7dd1cdaeb7f7d9b52d4210771d86919181c'),
    'NL-OV': Region('Overijssel', 'overijssel', 203927742, '5a8a326f2a4ecca1aa3206f59a705d3ab2473cb2f1388f337c0cc51eafd58037'),
    'NL-UT': Region('Utrecht', 'utrecht', 165701017, '3bab3c5348e2fc1f5cbd6b0dcba93c954b3e0ae934c266ac8229892ebd036c45'),
    'NL-ZE': Region('Zeeland', 'zeeland', 81008706, 'e9001e7a5c5e38b7c85667778112cf9dcf1f9ee397fdf3851c9767c586f81414'),
    'NL-ZH': Region('Zuid-Holland', 'zuid-holland', 347728001, 'da2030cb98bf8c34b1edd2e442a243356c92e646db7f58d46e2b9f20b916f554'),
}


def verify_source(path, region):
    if not path.is_file():
        raise ValueError(f'{region.filename}: missing. Run fetch first.')
    if path.stat().st_size != region.size or sha256(path) != region.digest:
        raise ValueError(f'{region.filename}: wrong size/SHA-256. Set aside the damaged file before fetching again.')


def fetch(root, code):
    region = REGIONS[code]
    path = root / 'sources' / region.filename
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        verify_source(path, region)
        return
    print(f'Fetching {region.url}', flush=True)
    with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
        staged = Path(tmp) / path.name
        with urllib.request.urlopen(region.url, timeout=120) as src, staged.open('wb') as dst:
            shutil.copyfileobj(src, dst, 1 << 20)
        verify_source(staged, region)
        staged.replace(path)


def metadata(code):
    region = REGIONS[code]
    return {'region': code, 'source': region.url, 'source_sha256': region.digest,
            'data_as_of': AS_OF, 'credit': CREDIT}


def streets(src, detail):
    # A vertex on the road, once per name per ~1 km cell. A single province-wide
    # row would send people looking for Kerkstraat to an arbitrary town.
    seen = set()
    for name, geom in src.execute("SELECT name,geom FROM gis_osm_roads_free WHERE name<>'' ORDER BY fid"):
        line = build_map.gpkg_parts(geom)[0]
        i = len(line) // 4 * 2
        lon, lat = line[i:i + 2]
        key = name, round(lon, 2), round(lat, 2)
        if key not in seen:
            seen.add(key)
            yield name, 'street', detail, lat, lon, 6, 'OpenStreetMap'


def databases(gpkg, geo, code):
    meta = metadata(code)
    detail = REGIONS[code].title + ' extract'
    with closing(sqlite3.connect(ro_uri(gpkg), uri=True)) as src, \
            closing(sqlite3.connect(geo / 'national.sqlite')) as national:
        national.execute('PRAGMA cache_size=-262144')
        features = build_map.build(src, national, meta)
        with national:
            # The free extract cannot distinguish bus stops from emergency shelters.
            national.execute("DELETE FROM poi WHERE cls='shelter'")
            for name, geom in src.execute("SELECT name,geom FROM gis_osm_transport_free WHERE fclass='ferry_terminal'"):
                lon, lat = build_map.gpkg_parts(geom)[0]
                national.execute("INSERT INTO poi(cls,name,lon,lat) VALUES('ferry_terminal',?,?,?)", (name, lon, lat))

        # Build inside our private staging directory. No hard links needed on exFAT.
        with closing(sqlite3.connect(geo / 'places.sqlite')) as places, places:
            places.executescript('PRAGMA journal_mode=OFF; PRAGMA synchronous=OFF;' + PLACE_SCHEMA)
            add = 'INSERT INTO place(name,kind,detail,lat,lon,rank,source) VALUES(?,?,?,?,?,?,?)'
            places.executemany(add, build_places_gpkg.place_rows(gpkg, detail, None))
            points = national.execute("SELECT name,cls,lat,lon FROM poi WHERE name<>'' ORDER BY id")
            places.executemany(add, ((name, cls.replace('_', ' '), detail, lat, lon, 5, 'OpenStreetMap')
                                     for name, cls, lat, lon in points))
            places.executemany(add, streets(src, detail))
            places.execute("INSERT INTO place_fts(place_fts) VALUES('rebuild')")
            places.execute("INSERT INTO place_fts(place_fts,rank) VALUES('integrity-check',1)")
    finish_databases(geo, meta, features)


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8', newline='\n')


def receipt(data, code):
    # Actual map extent, including whole features that cross the extract boundary.
    with closing(sqlite3.connect(ro_uri(data / GEO / 'national.sqlite'), uri=True)) as db:
        bounds = db.execute('SELECT min(minx),min(miny),max(maxx),max(maxy) FROM feat_idx').fetchone()
    files = {(GEO / name).as_posix(): (data / GEO / name).stat().st_size for name in FILES}
    return {'name': code, 'title': REGIONS[code].title, 'country': 'NL', **metadata(code),
            'source_bytes': REGIONS[code].size, 'bounds': list(bounds), 'files': files, 'bytes': sum(files.values())}


def catalog(archive, code, total):
    # As in the Spain archive catalog, only a publisher can add the hosted URL.
    item = {'name': archive.name, 'size': archive.stat().st_size, 'sha256': sha256(archive), 'kind': 'zip'}
    entry = {'id': code, 'title': REGIONS[code].title, 'kind': 'region', 'available': True,
             'includes': 'Streets, buildings, water, land use, named places and help points',
             'installed_bytes': total, 'files': [item]}
    return {'version': 1, 'published': DATE, 'maps': [entry]}


def package(bundle, code):
    data = bundle / 'data'
    info = receipt(data, code)
    write_json(data / 'map-set.json', info)
    archive = bundle / f'Lastbook-Map-{code}.zip'
    # Spain's pack_map hardcodes country ES and Spanish credits. Stream only
    # Setup map members here, keeping the local preview library out of the ZIP.
    stamp = date.fromisoformat(DATE).timetuple()[:6]
    with zipfile.ZipFile(archive, 'w') as z:
        for rel in (*info['files'], 'map-set.json'):
            item = zipfile.ZipInfo(rel, stamp)
            item.compress_type = zipfile.ZIP_DEFLATED
            with (data / rel).open('rb') as src, z.open(item, 'w', force_zip64=True) as dst:
                shutil.copyfileobj(src, dst, 1 << 20)
    write_json(bundle / 'manifest-v1.json', catalog(archive, code, install.map_bytes(data)))


def check_databases(geo, code):
    counts = {}
    for name in ('national.sqlite', 'map.sqlite', 'places.sqlite'):
        with closing(sqlite3.connect(ro_uri(geo / name), uri=True)) as db:
            db.execute('PRAGMA cache_size=-262144')
            db.execute('PRAGMA temp_store=MEMORY')
            if db.execute('PRAGMA integrity_check').fetchall() != [('ok',)]:
                raise ValueError(f'{name}: failed integrity check')
            if name == 'places.sqlite':
                counts['search'] = db.execute('SELECT count(*) FROM place').fetchone()[0]
                for kind, where in [('settlement', "kind IN ('city','town','village')"), ('street', "kind='street'")]:
                    row = db.execute(f'SELECT id,name FROM place WHERE {where} LIMIT 1').fetchone()
                    if not row or not db.execute('SELECT 1 FROM place_fts WHERE rowid=? AND place_fts MATCH ?',
                                                 (row[0], '"' + row[1].replace('"', '""') + '"')).fetchone():
                        raise ValueError(f'Missing searchable {kind}')
                continue
            if dict(db.execute('SELECT key,value FROM meta')) != metadata(code):
                raise ValueError(f'{name}: wrong source metadata')
            layers = dict(db.execute('SELECT layer,count(*) FROM feat GROUP BY layer'))
            indexed = db.execute('SELECT count(*) FROM feat_idx').fetchone()[0]
            pois = db.execute('SELECT count(*) FROM poi').fetchone()[0]
            if name == 'map.sqlite':
                if layers or indexed or pois:
                    raise ValueError('Expected empty base map')
                continue
            if not {'road', 'water', 'waterway', 'land', 'place', 'bldg'} <= layers.keys() or not pois:
                raise ValueError('Incomplete map layers or missing help points')
            if indexed != sum(layers.values()):
                raise ValueError('Incomplete feature index')
            counts.update(features=indexed, layers=layers, poi=pois)
    status = json.loads((geo / 'national-status.json').read_text(encoding='utf-8'))
    if status != {'state': 'complete', 'stage': 'ready', 'features': counts['features']} or \
            json.loads((geo / 'socal-cells.json').read_text(encoding='utf-8')) != []:
        raise ValueError('Inconsistent coverage files')
    return counts


def check(bundle, code):
    data = bundle / 'data'
    info = install.check_map(data)
    if info != receipt(data, code):
        raise ValueError('Incorrect map-set.json')
    counts = check_databases(data / GEO, code)
    total = info['bytes'] + (data / 'map-set.json').stat().st_size
    archive = bundle / f'Lastbook-Map-{code}.zip'
    if json.loads((bundle / 'manifest-v1.json').read_text(encoding='utf-8')) != catalog(archive, code, total):
        raise ValueError('Catalog does not match the map archive')
    members, size = install.check_zip(archive, total, install.map_member)
    if size != total or {item.filename for item, _ in members} != {*info['files'], 'map-set.json'}:
        raise ValueError('Wrong ZIP members or installed size')
    with zipfile.ZipFile(archive) as z:
        for item, _ in members:
            with z.open(item) as src:
                if hashlib.file_digest(src, 'sha256').hexdigest() != sha256(data / item.filename):
                    raise ValueError(f'{item.filename}: ZIP contents differ from the map')
    return counts


def check_replaceable(current, code):
    """Refuse to replace a preview bundle that holds unexpected or modified files."""
    if install.map_name(current / 'data') != code:
        raise ValueError('Refusing to replace an unrelated build')
    try:
        catalog_data = json.loads((current / 'data/library-data/catalog.json').read_text(encoding='utf-8'))
        summary_data = json.loads((current / 'data/library-data/summary.json').read_text(encoding='utf-8'))
        pack_data = json.loads((current / 'data/pack.json').read_text(encoding='utf-8'))
    except (OSError, ValueError) as exc:
        raise ValueError('Refusing to replace a modified or unreadable preview library') from exc
    if catalog_data != [] or summary_data != {'resources': 0} or \
            pack_data != {'name': REGIONS[code].title, 'map': code}:
        raise ValueError('Refusing to replace a modified or populated preview library')
    expected_dirs = {'data', 'data/derived', 'data/derived/geo', 'data/library-data'}
    expected_files = {
        f'Lastbook-Map-{code}.zip',
        'manifest-v1.json',
        'data/map-set.json',
        'data/pack.json',
        'data/library-data/catalog.json',
        'data/library-data/summary.json',
        *(f'data/{(GEO / name).as_posix()}' for name in FILES),
    }
    unexpected = []
    for root, dirs, files in os.walk(current, followlinks=False):
        rel_root = Path(root).relative_to(current)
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


def build(root, code):
    region = REGIONS[code]
    source = root / 'sources' / region.filename
    verify_source(source, region)
    base = root / code
    current, staged, previous = base / 'build', base / 'build.new', base / 'build.old'
    staged.mkdir(parents=True)  # Exclusive: never clear a concurrent build.
    try:
        if previous.exists() and not current.exists():
            previous.rename(current)
        if previous.exists():
            raise ValueError('Both build and build.old exist. Inspect or remove build.old before continuing.')
        if current.exists():
            check_replaceable(current, code)
        data = staged / 'data'
        geo = data / GEO
        geo.mkdir(parents=True)
        gpkg = staged / 'source.gpkg'
        with zipfile.ZipFile(source) as z:
            if f'OpenStreetMap data as of {AS_OF}'.encode() not in z.read('README'):
                raise ValueError('Unexpected OpenStreetMap snapshot date')
            with z.open(region.slug + '.gpkg') as src, gpkg.open('wb') as dst:
                shutil.copyfileobj(src, dst, 1 << 20)
        databases(gpkg, geo, code)
        gpkg.unlink()
        (data / 'library-data').mkdir()
        write_json(data / 'library-data' / 'catalog.json', [])
        write_json(data / 'library-data' / 'summary.json', {'resources': 0})
        write_json(data / 'pack.json', {'name': region.title, 'map': code})
        package(staged, code)
        counts = check(staged, code)

        # Re-check right before swapping in case files appeared during the build.
        if current.exists():
            check_replaceable(current, code)
            current.rename(previous)
        try:
            staged.rename(current)
        except BaseException:
            if previous.exists():
                previous.rename(current)
            raise
    except BaseException:
        shutil.rmtree(staged)
        raise
    if previous.exists():
        try:
            shutil.rmtree(previous)
        except OSError as exc:
            counts['retained_old'] = previous.name
            counts['cleanup_error'] = str(exc)
            msg = f'WARNING: {code}: published new build, but could not remove {previous}: {exc}'
            print(msg.encode('ascii', 'backslashreplace').decode(), file=sys.stderr, flush=True)
    return counts


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('action', choices=('fetch', 'build', 'check'))
    parser.add_argument('--province', choices=sorted(REGIONS), required=True)
    parser.add_argument('--out', type=Path, required=True, help='Root for sources and province builds')
    args = parser.parse_args()
    code, root = args.province, args.out.resolve()
    start = time.monotonic()
    try:
        if args.action == 'fetch':
            fetch(root, code)
            print(f'{code}: verified {REGIONS[code].filename}')
        else:
            counts = build(root, code) if args.action == 'build' else check(root / code / 'build', code)
            print(f'{code}: verified {json.dumps(counts, sort_keys=True)} in {time.monotonic() - start:.2f} s')
    except (OSError, ValueError, KeyError, zipfile.BadZipFile, sqlite3.Error, install.Refused) as exc:
        parser.exit(1, f'{code}: {exc}\n'.encode('ascii', 'backslashreplace').decode())


if __name__ == '__main__':
    main()
