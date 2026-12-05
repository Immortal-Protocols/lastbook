"""Build and publish per-state offline address indexes from the saved Overture database.

The state map archives are independent of these sidecars. This tool writes payloads
and a local manifest fragment, leaving the release manifest to the setup publisher.
"""
import argparse
import concurrent.futures
import hashlib
import json
import os
import sqlite3
import subprocess
import sys
import time
import zipfile
from collections import defaultdict
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'derived/geo/addresses.sqlite'
OUT = ROOT / 'derived/packs/address-indexes'
RESULTS = ROOT / 'derived/packs/address-indexes.json'
RELEASE = '2026-10-21.0'
BASE = 'https://downloads.lastbook.org'
sys.path.insert(0, str(ROOT / 'packaging'))
import state_maps


def log(*args):
    print(time.strftime('%H:%M:%S'), *args, flush=True)


def sha_file(path):
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(4 * 1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def compact_index(source, target, records):
    """Keep the existing address columns while storing repeated strings once per state."""
    with closing(sqlite3.connect(target, uri=True)) as db:
        db.executescript('PRAGMA page_size=8192; PRAGMA journal_mode=OFF; PRAGMA synchronous=OFF; '
                         'PRAGMA cache_size=-1024; PRAGMA temp_store=FILE;')
        db.execute('ATTACH DATABASE ? AS original', (source.resolve().as_uri() + '?mode=ro',))
        db.executescript('''
            CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT);
            INSERT INTO meta SELECT key,value FROM original.meta;

            CREATE TABLE street(id INTEGER PRIMARY KEY, street TEXT, norm TEXT);
            INSERT INTO street(street,norm)
                SELECT street,norm FROM original.addr GROUP BY street,norm ORDER BY min(rowid);
            CREATE INDEX street_pair ON street(street,norm);

            CREATE TABLE locality(id INTEGER PRIMARY KEY, city TEXT, state TEXT, zip TEXT);
            INSERT INTO locality(city,state,zip)
                SELECT city,state,zip FROM original.addr GROUP BY city,state,zip ORDER BY min(rowid);
            CREATE INDEX locality_tuple ON locality(city,state,zip);

            CREATE TABLE house(id INTEGER PRIMARY KEY, num TEXT, street_id INTEGER, locality_id INTEGER,
                               lat REAL, lon REAL);
            INSERT INTO house(id,num,street_id,locality_id,lat,lon)
                SELECT a.rowid,a.num,s.id,l.id,a.lat,a.lon FROM original.addr AS a
                JOIN street AS s ON s.street IS a.street AND s.norm IS a.norm
                JOIN locality AS l ON l.city IS a.city AND l.state IS a.state AND l.zip IS a.zip
                ORDER BY a.rowid;

            DROP INDEX street_pair;
            DROP INDEX locality_tuple;
            CREATE INDEX street_norm ON street(norm);
            CREATE INDEX locality_zip ON locality(zip);
            CREATE INDEX house_street ON house(street_id,num);
            CREATE INDEX house_locality ON house(locality_id);
            CREATE VIEW addr AS
                SELECT h.id AS rowid,h.num,s.street,s.norm,l.city,l.state,l.zip,h.lat,h.lon
                FROM house AS h JOIN street AS s ON s.id=h.street_id JOIN locality AS l ON l.id=h.locality_id;
        ''')
        if db.execute('SELECT count(*) FROM house').fetchone()[0] != records:
            raise RuntimeError(f'{target.name}: compact index has the wrong address count')
        db.execute('DETACH DATABASE original')
        db.executescript('VACUUM; ANALYZE;')
        check = db.execute('PRAGMA quick_check').fetchone()[0]
        if check != 'ok':
            raise RuntimeError(f'{target.name}: SQLite check failed: {check}')


def build():
    """Read the large source table once and distribute batches to state databases."""
    OUT.mkdir(parents=True, exist_ok=True)
    source = sqlite3.connect(f'file:{SOURCE}?mode=ro', uri=True)
    source_meta = dict(source.execute('SELECT key,value FROM meta'))
    connections = {}
    counts = defaultdict(int)
    skipped = defaultdict(int)
    for state in state_maps.NAMES:
        path = OUT / f'{state}.partial.sqlite'
        path.unlink(missing_ok=True)
        db = sqlite3.connect(path)
        db.executescript('PRAGMA page_size=8192; PRAGMA journal_mode=OFF; PRAGMA synchronous=OFF; '
                         'PRAGMA cache_size=-1024; PRAGMA temp_store=FILE; '
                         'CREATE TABLE addr(num TEXT, street TEXT, norm TEXT, city TEXT, state TEXT, zip TEXT, lat REAL, lon REAL); '
                         'CREATE TABLE meta(key TEXT PRIMARY KEY,value TEXT);')
        connections[state] = db
    cursor = source.execute('SELECT num,street,norm,city,state,zip,lat,lon FROM addr')
    processed = 0
    started = time.monotonic()
    while rows := cursor.fetchmany(100000):
        batches = defaultdict(list)
        for row in rows:
            state = row[4]
            if state not in connections:
                skipped[str(state)] += 1
                continue
            batches[state].append(row)
        for state, batch in batches.items():
            connections[state].executemany('INSERT INTO addr VALUES (?,?,?,?,?,?,?,?)', batch)
            counts[state] += len(batch)
        processed += len(rows)
        if processed % 5000000 == 0:
            log('split', f'{processed:,}', 'rows', f'{time.monotonic() - started:.0f}s')
    source.close()
    for state, db in connections.items():
        db.commit()
        db.executemany('INSERT INTO meta VALUES (?,?)', [('state', state), ('count', str(counts[state])),
                        ('source', source_meta.get('source', 'Overture Maps addresses')),
                        ('source_built', source_meta.get('built', '')), ('release', RELEASE)])
        db.commit()
        db.close()
        log(state, 'indexing', f'{counts[state]:,}')
        split = OUT / f'{state}.partial.sqlite'
        compact = OUT / f'{state}.compact.sqlite'
        compact.unlink(missing_ok=True)
        try:
            compact_index(split, compact, counts[state])
            os.replace(compact, OUT / f'{state}.sqlite')
        finally:
            compact.unlink(missing_ok=True)
        split.unlink()
    (OUT / 'build.json').write_text(json.dumps({'counts': dict(counts), 'skipped': dict(skipped),
                                              'rows': processed, 'seconds': round(time.monotonic() - started)}, indent=2) + '\n')
    log('build complete', dict(counts), 'skipped', dict(skipped))


def public_sha(url):
    process = subprocess.Popen(['curl', '-fLsS', '--retry', '3', '--max-time', '600', url], stdout=subprocess.PIPE)
    digest = hashlib.sha256()
    count = 0
    for chunk in iter(lambda: process.stdout.read(4 * 1024 * 1024), b''):
        digest.update(chunk)
        count += len(chunk)
    if process.wait() != 0:
        raise RuntimeError(f'Public download failed: {url}')
    return digest.hexdigest(), count


def publish_one(state, archive_dir=None):
    path = OUT / f'{state}.sqlite'
    db = sqlite3.connect(f'file:{path}?mode=ro', uri=True)
    count = int(dict(db.execute('SELECT key,value FROM meta'))['count'])
    db.close()
    if not count:
        log(state, 'no source addresses')
        return state, {'id': state, 'title': state_maps.NAMES[state], 'kind': 'state-addresses',
                       'available': False, 'installed_bytes': 0, 'records': 0, 'files': [],
                       'unavailable_reason': 'The saved address source has no records for this state.'}
    archive_dir = archive_dir or OUT
    archive_dir.mkdir(parents=True, exist_ok=True)
    archive = archive_dir / f'Lastbook-Addresses-{state}.zip'
    member = f'derived/geo/addresses/{state}.sqlite'
    with zipfile.ZipFile(archive.with_suffix('.partial'), 'w', compression=zipfile.ZIP_DEFLATED,
                         compresslevel=6, allowZip64=True) as output:
        output.write(path, member)
    os.replace(archive.with_suffix('.partial'), archive)
    with zipfile.ZipFile(archive) as output:
        if output.namelist() != [member] or output.testzip() is not None:
            raise RuntimeError(f'{state}: bad archive')
    digest = sha_file(archive)
    key = f'addresses/{RELEASE}/{archive.name}'
    log(state, 'uploading', archive.stat().st_size)
    state_maps.upload(state_maps.R.Context(), archive, key)
    url = f'{BASE}/{key}'
    actual, size = public_sha(url)
    if actual != digest or size != archive.stat().st_size:
        raise RuntimeError(f'{state}: public checksum mismatch')
    entry = {'id': state, 'title': state_maps.NAMES[state], 'kind': 'state-addresses', 'available': True,
             'installed_bytes': path.stat().st_size, 'records': count,
             'files': [{'name': archive.name, 'url': url, 'size': size, 'sha256': digest, 'kind': 'zip'}]}
    log(state, 'published and verified', f'{count:,}', 'addresses')
    return state, entry


def publish(workers):
    results = json.loads(RESULTS.read_text()) if RESULTS.exists() else {}
    priority = ['MI', 'CA', 'RI']
    order = priority + [state for state in state_maps.NAMES if state not in priority]
    states = [state for state in order if state not in results]
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
        for future in concurrent.futures.as_completed([pool.submit(publish_one, state) for state in states]):
            state, entry = future.result()
            if entry:
                results[state] = entry
                temporary = RESULTS.with_suffix('.tmp')
                temporary.write_text(json.dumps(results, indent=2, sort_keys=True) + '\n')
                os.replace(temporary, RESULTS)
    log('published', len(results), 'state address indexes')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('action', choices=['build', 'publish', 'all'])
    parser.add_argument('--workers', type=int, default=3)
    args = parser.parse_args()
    if args.action in ('build', 'all'):
        build()
    if args.action in ('publish', 'all'):
        publish(args.workers)


if __name__ == '__main__':
    main()
