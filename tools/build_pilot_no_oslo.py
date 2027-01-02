#!/usr/bin/env python3
"""Oslo address-only pilot. See docs/PILOT-NO-OSLO.md for pins and acceptance checks.

  python -B tools/build_pilot_no_oslo.py fetch --root PATH
  python -B tools/build_pilot_no_oslo.py build --root PATH
  python -B tools/build_pilot_no_oslo.py check --root PATH
  python -B tools/build_pilot_no_oslo.py search --root PATH "Grakamveien 12B, 0779 Oslo"

Only fetch uses the network. A dedicated root keeps this out of installed libraries.
"""
import argparse
import csv
import io
import json
import os
import re
import sqlite3
import stat
import sys
import tempfile
import time
import unicodedata
import zipfile
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

if __package__:
    from .build_region_pt_30 import download, sha256
else:
    from build_region_pt_30 import download, sha256


@dataclass(frozen=True)
class Pin:
    url: str
    size: int
    sha256: str
    date: str

    @property
    def name(self):
        return self.url.rsplit('/', 1)[1]

    def verify(self, folder):
        path = folder / self.name
        if path.stat().st_size != self.size or sha256(path) != self.sha256:
            raise ValueError(f'{self.name} differs from the pinned size or SHA-256')
        return path


BASE = 'https://nedlasting.geonorge.no/geonorge/Basisdata/'
ADDRESSES = Pin(BASE + 'MatrikkelenAdresse/CSV/Basisdata_03_Oslo_4258_MatrikkelenAdresse_CSV.zip',
                5747625, 'd048e20cefd4d1e6eedb2567a2535f974154458d36a9fa114d118974518ed0ac', '2026-12-25')
COUNTIES = Pin(BASE + 'Fylker/GeoJSON/Basisdata_0000_Norge_4258_Fylker_GeoJSON.zip',
               1670834, '88f3e496a797232f8067b805826e5ceddabe579f205cce138a7459e9f35e6c57', '2026-12-17')
EXPECTED = (106264, 135)  # vegadresse, matrikkeladresse
REGION = 'NO-03'
MUNICIPALITY = '0301'
BBOX = (10.489165, 59.809311, 10.951389, 60.135106)
DB = Path('derived/geo/addresses/NO-03.sqlite')
CHECKSUM = Path('NO-03.sha256')


def fetch(root):
    source = root / 'source'
    source.mkdir(parents=True, exist_ok=True)
    # Both URLs roll forward. Leave the local snapshot alone if either has changed.
    with tempfile.TemporaryDirectory(dir=source) as tmp:
        for pin in (ADDRESSES, COUNTIES):
            download(pin.url, Path(tmp) / pin.name)
            pin.verify(Path(tmp))
        for pin in (ADDRESSES, COUNTIES):
            (Path(tmp) / pin.name).replace(source / pin.name)
    return {p.name: {'bytes': p.size, 'sha256': p.sha256} for p in (ADDRESSES, COUNTIES)}


def verify_boundary(path):
    with zipfile.ZipFile(path) as archive:
        member, = archive.namelist()
        data = json.loads(archive.read(member))
    if data['crs']['properties']['name'] != 'EPSG:4258':
        raise ValueError('Unexpected county CRS')
    counties = [f for f in data['features'] if f['properties']['objtype'] == 'Fylke']
    changed = sorted(f['properties']['fylkesnummer'] for f in counties
                     if f['properties']['gyldigFra'] == '20270101')
    oslo, = (f for f in counties if f['properties']['fylkesnummer'] == MUNICIPALITY[:2])
    props, geom = oslo['properties'], oslo['geometry']
    if (changed != ['18', '50'] or props['fylkesnavn'] != 'Oslo' or props['gyldigFra'] != '20261204'
            or props.get('gyldigTil') or geom['type'] != 'Polygon'):
        raise ValueError('Unexpected Oslo or 2027 county boundary vintage')
    xs, ys = zip(*geom['coordinates'][0])
    if (min(xs), min(ys), max(xs), max(ys)) != BBOX:
        raise ValueError('Unexpected Oslo extent')


def metadata():
    return {
        'region': REGION, 'municipality': MUNICIPALITY, 'norm': 'no-1', 'crs': 'EPSG:4258',
        'source': 'Kartverket, Matrikkelen - Adresse, Oslo', 'source_url': ADDRESSES.url,
        'source_bytes': str(ADDRESSES.size), 'source_sha256': ADDRESSES.sha256, 'data_as_of': ADDRESSES.date,
        'boundary_source': COUNTIES.url, 'boundary_sha256': COUNTIES.sha256, 'boundary_bytes': str(COUNTIES.size),
        'boundary_as_of': COUNTIES.date, 'boundary_reference': '2027-01-01', 'boundary_changed_counties': '18,50',
        'oslo_valid_from': '2026-12-04', 'bbox': ','.join(map(str, BBOX)), 'pins_verified': '2026-12-28',
        'credit': '© Kartverket https://www.kartverket.no/ (CC BY 4.0 https://creativecommons.org/licenses/by/4.0/)',
        'changes': 'Lastbook checked county dates and extent, selected 0301, separated types and indexed street names.',
        'street_count': str(EXPECTED[0]), 'cadastral_count': str(EXPECTED[1]),
    }


def normalize(text):
    return ' '.join(unicodedata.normalize('NFC', text).casefold().split())


EXPANDED = str.maketrans({'æ': 'ae', 'ø': 'oe', 'å': 'aa'})
SIMPLE = str.maketrans('æøđŋŧ', 'aodnt')


def street_keys(name):
    def fold(text):
        decomposed = unicodedata.normalize('NFD', text.translate(SIMPLE))
        return ''.join(c for c in decomposed if not unicodedata.combining(c))

    return name, fold(name.translate(EXPANDED)), fold(name)


def load_addresses(db, rows):
    west, south, east, north = BBOX
    for row in rows:
        if row['kommunenummer'] != MUNICIPALITY:
            continue
        lat, lon = float(row['Nord']), float(row['Øst'])
        if row['EPSG-kode'] != '4258' or not (west <= lon <= east and south <= lat <= north):
            raise ValueError('Invalid Oslo main coordinates')
        city, postcode, label = row['poststed'], row['postnummer'], row['adresseTekst']
        if not re.fullmatch('[0-9]{4}', postcode) or not all((city, label, row['adresseId'], row['uuidAdresse'])):
            raise ValueError('Incomplete Oslo address')
        point = lat, lon, MUNICIPALITY, row['adresseId'], row['uuidAdresse']
        if row['adressetype'] == 'matrikkeladresse':
            db.execute('INSERT INTO cadastral VALUES (?,?,?,?,?,?,?,?)', (label, city, postcode, *point))
        elif row['adressetype'] == 'vegadresse':
            street = row['adressenavn']
            norm = normalize(street)
            if not norm or not row['nummer'].isdigit():
                raise ValueError('Missing street or house number')
            num = row['nummer'] + row['bokstav']
            db.execute('INSERT INTO addr VALUES (?,?,?,?,?,?,?,?,?,?,?,?)',
                       (num, street, norm, city, REGION, postcode, *point, label))
        else:
            raise ValueError('Unexpected Oslo address type')


def build_db(path, addresses):
    # Keep build_addresses.py's first eight columns. Cadastral labels never enter addr or FTS.
    with closing(sqlite3.connect(path)) as db, db:
        db.executescript("""
            PRAGMA temp_store=MEMORY;
            BEGIN;
            CREATE TABLE addr(num TEXT, street TEXT, norm TEXT, city TEXT, state TEXT, zip TEXT,
                              lat REAL, lon REAL, municipality TEXT, adresseId TEXT, uuidAdresse TEXT, adresseTekst TEXT);
            CREATE TABLE cadastral(adresseTekst TEXT, city TEXT, zip TEXT, lat REAL, lon REAL,
                                   municipality TEXT, adresseId TEXT, uuidAdresse TEXT);
            CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT);
            CREATE VIRTUAL TABLE street_fts USING fts5(norm, expanded, simple, tokenize='unicode61 remove_diacritics 0');
        """)
        with zipfile.ZipFile(addresses) as archive:
            member, = (m for m in archive.namelist() if m.lower().endswith('.csv'))
            with archive.open(member) as stream, io.TextIOWrapper(stream, 'utf-8-sig', newline='') as text:
                load_addresses(db, csv.DictReader(text, delimiter=';'))
        db.execute('CREATE INDEX addr_norm ON addr(norm,num)')
        db.execute('CREATE INDEX addr_zip ON addr(zip)')
        # Index a name once, irrespective of how many houses share it.
        names = db.execute('SELECT DISTINCT norm FROM addr ORDER BY norm')
        db.executemany('INSERT INTO street_fts VALUES (?,?,?)', (street_keys(name) for name, in names))
        db.execute("INSERT INTO street_fts(street_fts) VALUES ('integrity-check')")
        db.executemany('INSERT INTO meta VALUES (?,?)', metadata().items())


def search(db, query, limit=8):
    """Offline acceptance probe. Require a whole street key and exact optional house and postal fields."""
    street = normalize(query)
    if not street:
        return []
    where, params = [], {'limit': limit}
    postal = re.search(r'(?:^|[ ,]+)([0-9]{4})(?: +([^\d,]+))?$', street)
    if postal:
        street = street[:postal.start()]
        where.append('a.zip = :zip')
        params['zip'] = postal[1]
        if postal[2]:
            where.append('a.city = :city COLLATE NOCASE')
            params['city'] = postal[2]

    def lookup(name):
        cursor = db.cursor()
        cursor.row_factory = sqlite3.Row
        sql, order = 'SELECT a.* FROM addr a ', ''
        filters = where.copy()
        if name:
            sql += 'JOIN street_fts f ON f.norm = a.norm '
            # Quote FTS syntax and reject partial names, even when they share all tokens.
            params.update(phrase='"' + name.replace('"', '""') + '"', name=name)
            filters.extend(['street_fts MATCH :phrase', ':name IN (f.norm, f.expanded, f.simple)'])
            order = 'CASE :name WHEN f.norm THEN 0 WHEN f.expanded THEN 1 ELSE 2 END, '
        sql += 'WHERE ' + ' AND '.join(filters) + ' ORDER BY ' + order + 'a.rowid LIMIT :limit'
        return [dict(row) for row in cursor.execute(sql, params)]

    # Some street names end in a digit themselves, e.g. Radhusbrygge 1.
    found = lookup(street)
    house = re.fullmatch(r'(.+) ([0-9]+) *([a-zæøå]?)', street)
    if found or not house:
        return found
    where.append('a.num = :num')
    params['num'] = (house[2] + house[3]).upper()
    return lookup(house[1])


def open_db(path):
    return closing(sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True))


def check_db(path):
    with open_db(path) as db:
        db.execute('PRAGMA temp_store=MEMORY')
        if db.execute('PRAGMA integrity_check').fetchall() != [('ok',)]:
            raise ValueError('SQLite integrity check failed')
        if dict(db.execute('SELECT key,value FROM meta')) != metadata():
            raise ValueError('Incorrect or missing pilot metadata')
        counts = tuple(db.execute(f'SELECT count(*) FROM {table}').fetchone()[0] for table in ('addr', 'cadastral'))
        if counts != EXPECTED:
            raise ValueError(f'Unexpected street and cadastral counts {counts}')
        ids, oslo = db.execute("""
            SELECT count(DISTINCT uuidAdresse), count(*) FILTER (WHERE municipality = ?)
            FROM (SELECT uuidAdresse, municipality FROM addr UNION ALL SELECT uuidAdresse, municipality FROM cadastral)
        """, (MUNICIPALITY,)).fetchone()
        if ids != sum(counts) or oslo != ids:
            raise ValueError('Duplicate address UUID or wrong municipality')
        names = [street_keys(n) for n, in db.execute('SELECT DISTINCT norm FROM addr ORDER BY norm')]
        if db.execute('SELECT norm,expanded,simple FROM street_fts ORDER BY norm').fetchall() != names:
            raise ValueError('Incomplete street index')
        if not search(db, names[0][0]):
            raise ValueError('FTS5 lookup failed')
    return {'street_count': counts[0], 'cadastral_count': counts[1], 'street_names': len(names),
            'bytes': path.stat().st_size, 'sha256': sha256(path)}


def guard_tree(folder):
    """Walk only the three known directories. Never descend into links or Windows junctions."""
    files = {DB, CHECKSUM}
    directories = set(DB.parents)
    seen = set()

    def visit(path):
        relative = path.relative_to(folder)
        info = path.lstat()
        if stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise ValueError(f'Unexpected link in {path}')
        if relative in directories and stat.S_ISDIR(info.st_mode):
            for child in path.iterdir():
                visit(child)
        elif relative in files and stat.S_ISREG(info.st_mode) and info.st_nlink == 1:
            seen.add(relative)
        else:
            raise ValueError(f'Unexpected file or directory in pilot output: {path}')

    visit(folder)
    if seen != files:
        raise ValueError(f'Incomplete pilot output in {folder}')


def checksum(digest):
    return f'{digest}  {DB.as_posix()}\n'.encode('ascii')


def fingerprint(folder):
    if not os.path.lexists(folder):
        return None
    guard_tree(folder)
    digest = sha256(folder / DB)
    if (folder / CHECKSUM).read_bytes() != checksum(digest):
        raise ValueError(f'Modified pilot output in {folder}')
    return digest


def check(root):
    live = root / 'build'
    guard_tree(live)
    report = check_db(live / DB)
    if (live / CHECKSUM).read_bytes() != checksum(report['sha256']):
        raise ValueError('Pilot checksum mismatch')
    return report


def remove_output(folder):
    # Never recursively delete a directory. Even a late arrival must survive cleanup.
    guard_tree(folder)
    (folder / DB).unlink()
    (folder / CHECKSUM).unlink()
    for parent in DB.parents:
        (folder / parent).rmdir()


def build(root):
    live, stage, old = (root / name for name in ('build', 'build.new', 'build.old'))
    for path in (old, stage):
        if os.path.lexists(path):
            raise ValueError(f'Inspect and move aside {path} before rebuilding')
    previous = fingerprint(live)
    addresses = ADDRESSES.verify(root / 'source')
    verify_boundary(COUNTIES.verify(root / 'source'))
    stage.mkdir()
    (stage / DB).parent.mkdir(parents=True)
    # Reserve both paths exclusively. A collision leaves staging for inspection.
    (stage / DB).touch(exist_ok=False)
    (stage / CHECKSUM).touch(exist_ok=False)
    try:
        build_db(stage / DB, addresses)
        report = check_db(stage / DB)
        guard_tree(stage)
        (stage / CHECKSUM).write_bytes(checksum(report['sha256']))
    except BaseException:
        remove_output(stage)
        raise
    if fingerprint(stage) != report['sha256']:
        raise ValueError('Staged pilot changed during validation')
    try:
        if fingerprint(live) != previous or os.path.lexists(old):
            raise ValueError('Pilot output changed during build')
        if previous:
            live.rename(old)
        try:
            stage.rename(live)
        except BaseException:
            if previous:
                old.rename(live)
            raise
    except BaseException:
        remove_output(stage)
        raise

    if previous:
        try:
            if fingerprint(old) != previous:
                raise ValueError('Previous pilot changed during publication')
            remove_output(old)
        except (OSError, ValueError) as error:
            report.update(retained_old=str(old), cleanup_error=str(error))
            print(f'WARNING: new pilot live, retained_old={str(old)!a}, cleanup_error={str(error)!a}', file=sys.stderr)
    return report


def main():
    parser = argparse.ArgumentParser(description='Build or inspect the isolated Oslo address pilot.')
    parser.add_argument('command', choices=('fetch', 'build', 'check', 'search'))
    parser.add_argument('--root', required=True, type=Path, help='dedicated source and build directory')
    parser.add_argument('query', nargs='?', help='one quoted street or postcode query for search')
    args = parser.parse_intermixed_args()
    if (args.query is not None) != (args.command == 'search'):
        parser.error('Only search takes a query and it requires one')
    start = time.perf_counter()
    try:
        if args.command == 'search':
            with open_db(args.root / 'build' / DB) as db:
                result = search(db, args.query)
        else:
            result = {'fetch': fetch, 'build': build, 'check': check}[args.command](args.root)
            result['seconds'] = round(time.perf_counter() - start, 3)
        print(json.dumps(result, indent=2, ensure_ascii=True))
    except (OSError, ValueError, sqlite3.Error, zipfile.BadZipFile, csv.Error) as error:
        parser.exit(1, f'Oslo pilot failed: {str(error)!a}\n')


if __name__ == '__main__':
    main()
