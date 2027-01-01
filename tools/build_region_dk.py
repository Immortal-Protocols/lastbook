#!/usr/bin/env python3
"""Build the nationwide Denmark map. Only fetch needs a network connection.

    python -B tools/build_region_dk.py fetch --out <dedicated build folder>
    python -B tools/build_region_dk.py build --out <same folder>
    python -B tools/build_region_dk.py check --out <same folder>

See docs/MAP-DK.md for the two sources, search coverage and desktop preview.
"""
import argparse
import csv
import hashlib
import io
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import time
import unicodedata
import urllib.request
import zipfile
from collections import defaultdict
from contextlib import ExitStack, closing
from dataclasses import asdict, dataclass
from datetime import date
from itertools import product
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from engine.paths import ro_uri  # noqa: E402
from engine.setup import install  # noqa: E402
from tools import build_map  # noqa: E402
from tools.build_places_gpkg import RANK  # noqa: E402
from tools.build_region_es import GEO, build_places, finish_databases, sha256  # noqa: E402
from tools.build_region_pt_30 import utm28n_to_wgs84  # noqa: E402


@dataclass(frozen=True)
class Source:
    url: str
    date: str
    size: int
    sha256: str

    @property
    def name(self):
        return self.url.rsplit('/', 1)[1]

    def verify(self, path):
        if not path.is_file() or path.stat().st_size != self.size or sha256(path) != self.sha256:
            raise ValueError(f'{self.name}: missing or wrong size or SHA-256. Run fetch again.')


OSM = Source('https://download.geofabrik.de/europe/denmark/denmark-261101-free.gpkg.zip',
             '2026-11-01', 840012004, '6b3998c8cdf0aa715969628438ee3da106b31684598ee9bb51c7fae807def262')
DAR = Source('https://data.openaddresses.io/cache/uploads/jeffdefacto/2026-03-27-yr8up/dk_addresses.csv.zip',
             '2026-03-27', 56689209, 'd9bdaaa12c95ac5542b0197377b9d9aea1325cd7c234be22bcad475fab68f1d5')
REGION = 'DK'
TITLE = 'Denmark'
BOUNDS = json.loads((ROOT / 'packaging/europe-countries.json').read_text(encoding='utf-8'))['countries']['eu-dk']['box']
ARCHIVE = 'Lastbook-Map-DK.zip'
CATALOG = 'manifest-v1.json'
CONTENTS = 'Roads, buildings, water, land use, help points, places, streets and postcodes'
OSM_CREDIT = '© OpenStreetMap contributors via Geofabrik (ODbL 1.0, https://opendatacommons.org/licenses/odbl/1-0/)'
DAR_CREDIT = ('Danmarks Adresseregister (DAR), Klimadatastyrelsen, now Danmarks Meteorologiske Institut, '
              'Kort og Grunddata, via OpenAddresses (CC BY 4.0, https://creativecommons.org/licenses/by/4.0/). '
              'Grouped, reprojected and indexed for street and postcode search.')


def fetch(root):
    source = root / 'source'
    source.mkdir(parents=True, exist_ok=True)
    for spec in (OSM, DAR):
        target = source / spec.name
        if target.exists():
            try:
                spec.verify(target)
                print('Verified', spec.name, flush=True)
                continue
            except ValueError:
                pass
        print('Fetching', spec.name, flush=True)
        with tempfile.TemporaryDirectory(dir=source) as tmp:
            path = Path(tmp) / spec.name
            with urllib.request.urlopen(spec.url, timeout=120) as response, path.open('wb') as out:
                shutil.copyfileobj(response, out, 1 << 20)
            spec.verify(path)
            path.replace(target)


# FTS5 unicode61 already folds a ring to a plain a, but does not expand Danish
# letters or the historical aa spelling. Index both forms without changing labels.
FOLDS = [str.maketrans({'æ': ae, 'ø': oe, 'å': aa})
         for ae, oe, aa in product(('ae', 'a'), ('oe', 'o'), ('aa', 'a'))]


def aliases(text):
    words = unicodedata.normalize('NFC', text).lower().split()
    return ' '.join(sorted({word.replace('aa', 'å').translate(table)
                            for word in words for table in FOLDS}.difference(words)))


def street_rows(path):
    """One real location per street and postal area, without weighting blocks of flats by unit count."""
    groups = defaultdict(list)
    with zipfile.ZipFile(path) as archive, archive.open('dk_addresses.csv') as raw:
        rows = csv.reader(io.TextIOWrapper(raw, encoding='utf-8-sig', newline=''))
        if next(rows, []) != 'x y number street unit postcode city district region'.split():
            raise ValueError('Unexpected DAR header')
        for x, y, _, street, _, code, city, district, _ in rows:
            point = float(x), float(y)
            groups[street, code, city, district].append(point)
            groups['', code, city, ''].append(point)
    for (street, code, city, district), points in groups.items():
        ordered = sorted(set(points))
        # Both projections use GRS80. Zone 32N (EPSG:25832) is four 6-degree
        # UTM zones east of zone 28N used by the Madeira helper.
        lon, lat = utm28n_to_wgs84(*ordered[len(ordered) // 2])
        lon += 24
        if not (BOUNDS[0] <= lon <= BOUNDS[2] and BOUNDS[1] <= lat <= BOUNDS[3]):
            raise ValueError('DAR point outside Denmark')
        detail = city
        if street:
            detail = f'{code} {city}'
            if district and district != city:
                detail = f'{district}, {detail}'
        yield (street or code, 'street' if street else 'postcode area', detail, round(lat, 6), round(lon, 6),
               7 if street else 6, 'DAR via OpenAddresses')


def add_search(places, dar):
    with closing(sqlite3.connect(places)) as db, db:
        db.execute('PRAGMA cache_size=-65536')
        db.execute('UPDATE place SET rank=6 WHERE rank=4')  # named help points
        db.executemany('UPDATE place SET rank=? WHERE rank=1 AND kind=?',
                       [(rank, kind.replace('_', ' ')) for kind, rank in RANK.items()])
        db.executemany('INSERT INTO place(name,kind,detail,lat,lon,rank,source) VALUES(?,?,?,?,?,?,?)',
                       street_rows(dar))
        db.create_function('dk_aliases', 1, aliases)
        db.execute('ALTER TABLE place ADD COLUMN aliases TEXT')
        # server.places puts every literal prefix ahead of an alias. Enough
        # streets start with Århus to crowd the city out of the first 20 hits.
        # Give the old spelling its own display row at the very same point.
        # unicode61 matches Arhus there too, so no cross-indexed duplicate.
        db.execute("""UPDATE place SET aliases=dk_aliases(name || ' ' || detail)
                      WHERE NOT (kind='city' AND name='Aarhus')""")
        db.execute("""INSERT INTO place(name,kind,detail,lat,lon,rank,source)
                      SELECT 'Århus',kind,detail,lat,lon,rank,source FROM place
                      WHERE kind='city' AND name='Aarhus'""")
        db.execute('DROP TABLE place_fts')
        db.execute("""CREATE VIRTUAL TABLE place_fts USING fts5(
                      name,detail,aliases,content='place',content_rowid='id',tokenize='unicode61')""")
        db.execute("INSERT INTO place_fts(place_fts) VALUES('rebuild')")
        db.execute("INSERT INTO place_fts(place_fts,rank) VALUES('integrity-check',1)")


def metadata():
    return {'region': REGION, 'source': OSM.url, 'source_sha256': OSM.sha256, 'data_as_of': OSM.date,
            'credit': OSM_CREDIT, 'bounds': ','.join(map(str, BOUNDS))}


def build_databases(source, work):
    geo = work / 'data' / GEO
    geo.mkdir(parents=True)
    gpkg = work / 'denmark.gpkg'
    with zipfile.ZipFile(source / OSM.name) as archive, archive.open(gpkg.name) as src, gpkg.open('wb') as out:
        shutil.copyfileobj(src, out, 1 << 20)
    with closing(sqlite3.connect(ro_uri(gpkg), uri=True)) as src, \
            closing(sqlite3.connect(geo / 'national.sqlite')) as db:
        # The shared zoom thresholds know "city" but not "national_capital".
        src.execute("""CREATE TEMP VIEW gis_osm_places_free AS SELECT geom,
                       CASE WHEN fclass='national_capital' THEN 'city' ELSE fclass END AS fclass,
                       population,name FROM main.gis_osm_places_free""")
        # Keep the R-tree hot during bulk insertion, including on external disks.
        db.execute('PRAGMA cache_size=-524288')
        features = build_map.build(src, db, metadata())
        # Geofabrik does not distinguish bus stops and picnic shelters here.
        with db:
            db.execute("DELETE FROM poi WHERE cls='shelter'")
        build_places(db, geo / 'places.sqlite', TITLE)
    gpkg.unlink()
    finish_databases(geo, metadata(), features)
    print('Indexing Danish streets, postcodes and spellings', flush=True)
    add_search(geo / 'places.sqlite', source / DAR.name)


def receipt(data):
    files = {(GEO / name).as_posix(): (data / GEO / name).stat().st_size
             for name in ('map.sqlite', 'national.sqlite', 'national-status.json', 'places.sqlite', 'socal-cells.json')}
    return {'name': REGION, 'title': TITLE, 'country': REGION, 'bounds': BOUNDS,
            'credit': f'{OSM_CREDIT} · {DAR_CREDIT}', 'data_as_of': OSM.date,
            'sources': {'osm': asdict(OSM), 'dar': asdict(DAR)}, 'files': files, 'bytes': sum(files.values())}


def catalog(archive, total):
    # Like Spain, this is a local catalog entry. A release supplies the download URL.
    file = {'name': ARCHIVE, 'size': archive.stat().st_size, 'sha256': sha256(archive), 'kind': 'zip'}
    entry = {'id': REGION, 'title': TITLE, 'kind': 'region', 'available': True, 'installed_bytes': total,
             'includes': CONTENTS, 'files': [file]}
    return {'version': 1, 'published': OSM.date, 'maps': [entry]}


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8', newline='\n')


def pack_map(work):
    data = work / 'data'
    write_json(data / 'map-set.json', receipt(data))
    archive = work / ARCHIVE
    print('Packing', ARCHIVE, flush=True)
    # The Spain packer hard-codes its own country and credit. Let Setup enumerate
    # this map's files and fix the ZIP timestamps to the pinned extract date.
    stamp = date.fromisoformat(OSM.date).timetuple()[:6]
    with zipfile.ZipFile(archive, 'x') as out:
        for rel in install.map_files(data):
            member = zipfile.ZipInfo(rel, stamp)
            member.compress_type = zipfile.ZIP_DEFLATED
            with (data / rel).open('rb') as src, out.open(member, 'w', force_zip64=True) as dst:
                shutil.copyfileobj(src, dst, 1 << 20)
    write_json(work / CATALOG, catalog(archive, install.map_bytes(data)))


def check_databases(geo):
    for name in ('map', 'national', 'places'):
        with closing(sqlite3.connect(ro_uri(geo / f'{name}.sqlite'), uri=True)) as db:
            if db.execute('PRAGMA integrity_check').fetchall() != [('ok',)]:
                raise ValueError(f'{name}.sqlite failed integrity_check')
            if name == 'places':
                kinds = dict(db.execute('SELECT kind,count(*) FROM place GROUP BY kind'))
                if not {'street', 'postcode area'} <= kinds.keys():
                    raise ValueError('Missing street names or postcodes')
                for name, query in (('København', 'Kobenhavn'), ('Århus', 'Arhus'),
                                    ('Rådhuspladsen', 'Raadhuspladsen AND 1550')):
                    if not db.execute("""SELECT 1 FROM place_fts JOIN place ON place.id=place_fts.rowid
                                         WHERE place_fts MATCH ? AND place.name=? LIMIT 1""", (query, name)).fetchone():
                        raise ValueError(f'Missing search result for {query}')
                print('Search rows', sum(kinds.values()), 'streets', kinds['street'], 'postcodes', kinds['postcode area'])
                continue
            if dict(db.execute('SELECT key,value FROM meta')) != metadata():
                raise ValueError(f'{name}.sqlite source metadata mismatch')
            db.execute('PRAGMA temp_store=MEMORY')
            layers = dict(db.execute('SELECT layer,count(*) FROM feat GROUP BY layer'))
            count = sum(layers.values())
            pois = db.execute('SELECT count(*) FROM poi').fetchone()[0]
            if db.execute('SELECT count(*) FROM feat_idx').fetchone()[0] != count:
                raise ValueError('Spatial index count mismatch')
            if name == 'map':
                if count or pois:
                    raise ValueError('The base map must be empty')
                continue
            if not {'road', 'water', 'bldg', 'place'} <= layers.keys() or not pois:
                raise ValueError('Incomplete national map')
            status = json.loads((geo / 'national-status.json').read_bytes())
            if status != {'state': 'complete', 'stage': 'ready', 'features': count} or \
                    json.loads((geo / 'socal-cells.json').read_bytes()) != []:
                raise ValueError('Map status mismatch')
            print('Features', count, 'POIs', pois, json.dumps(layers, sort_keys=True), flush=True)


def check(root):
    data, archive = root / 'data', root / ARCHIVE
    info = install.check_map(data)
    if info != receipt(data):
        raise ValueError('Incorrect Denmark map receipt')
    check_databases(data / GEO)
    sizes = {**info['files'], 'map-set.json': (data / 'map-set.json').stat().st_size}
    total = sum(sizes.values())
    if json.loads((root / CATALOG).read_bytes()) != catalog(archive, total):
        raise ValueError('Catalog or archive digest mismatch')
    members, actual = install.check_zip(archive, total, install.map_member)
    if actual != total or {item.filename: item.file_size for item, _ in members} != sizes:
        raise ValueError('Unexpected ZIP members or sizes')
    with zipfile.ZipFile(archive) as z:
        for rel in sizes:
            with z.open(rel) as f:
                if hashlib.file_digest(f, 'sha256').hexdigest() != sha256(data / rel):
                    raise ValueError(f'Damaged ZIP member: {rel}')
    print('Verified', total, 'installed bytes and', archive.stat().st_size, 'ZIP bytes', flush=True)


def publish(work, root):
    """Keep the old generation until all three moves have succeeded, catalog last."""
    previous = root / 'build.old'
    previous.mkdir()
    # ExitStack attempts every undo even if another one fails. Leave the backup
    # directory in place for manual recovery if an old file cannot be restored.
    with ExitStack() as undo:
        undo.callback(previous.rmdir)
        for name in ('data', ARCHIVE, CATALOG):
            target = root / name
            if target.exists():
                target.replace(previous / name)
                undo.callback((previous / name).replace, target)
            (work / name).replace(target)
            undo.callback(target.replace, work / name)
        undo.pop_all()
    try:
        shutil.rmtree(previous)
    except OSError as exc:
        msg = f'WARNING: {REGION}: published new build, but could not remove {previous}: {exc}'
        print(msg.encode('ascii', 'backslashreplace').decode(), file=sys.stderr, flush=True)
        return {'retained_old': previous.name, 'cleanup_error': str(exc)}
    return None


def check_destination(root):
    if (root / 'build.old').exists():
        raise ValueError('Check or remove the previous build in build.old before rebuilding.')
    data = root / 'data'
    if not any((root / name).exists() for name in ('data', ARCHIVE, CATALOG)):
        return
    # In particular, never replace a preview library or a multi-map catalog.
    info = install.map_set(data)
    if not info or info.get('name') != REGION or set(info.get('sources', {})) != {'osm', 'dar'}:
        raise ValueError('Refusing to replace unrelated output. Use a dedicated Denmark build folder.')
    expected_files = set(receipt(data)['files']) | {'map-set.json'}
    expected_dirs = {'derived', 'derived/geo'}
    unexpected = []
    for walk_root, dirs, files in os.walk(data, followlinks=False):
        rel_root = Path(walk_root).relative_to(data)
        for name in list(dirs):
            p = Path(walk_root) / name
            rel = (rel_root / name).as_posix()
            if p.is_symlink() or rel not in expected_dirs:
                unexpected.append(rel)
                dirs.remove(name)
        for name in files:
            p = Path(walk_root) / name
            rel = (rel_root / name).as_posix()
            if p.is_symlink() or rel not in expected_files:
                unexpected.append(rel)
    if unexpected:
        listed = ', '.join(sorted(unexpected)[:5])
        raise ValueError(f'Unexpected files under data ({listed}). Keep the desktop library separate.')
    saved = json.loads((root / CATALOG).read_bytes())
    if set(saved) != {'version', 'published', 'maps'} or [m['id'] for m in saved['maps']] != [REGION]:
        raise ValueError('Refusing to replace an unrelated catalog.')


def build(root):
    start = time.monotonic()
    source, work = root / 'source', root / 'build.new'
    for spec in (OSM, DAR):
        spec.verify(source / spec.name)
    check_destination(root)
    work.mkdir()
    try:
        build_databases(source, work)
        pack_map(work)
        check(work)
        check_destination(root)
        warning = publish(work, root)
    finally:
        if work.exists():
            shutil.rmtree(work)
    print(f'Denmark built in {time.monotonic() - start:.1f} s', flush=True)
    return warning


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    actions = {'fetch': fetch, 'build': build, 'check': check}
    parser.add_argument('action', choices=actions)
    parser.add_argument('--out', required=True, type=Path, help='Dedicated Denmark build folder')
    args = parser.parse_args()
    try:
        actions[args.action](args.out.resolve())
    except (OSError, ValueError, sqlite3.Error, zipfile.BadZipFile, install.Refused) as exc:
        parser.exit(1, str(exc).encode('ascii', 'backslashreplace').decode() + '\n')


if __name__ == '__main__':
    main()
