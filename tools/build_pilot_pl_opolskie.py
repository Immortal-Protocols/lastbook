#!/usr/bin/env python3
"""Build a local PL-16 place and help-point preview from two saved, pinned inputs.

Run with --root PATH. See docs/PILOT-PL-OPOLSKIE.md for sources and layout.
No downloads, address index, base map or Setup pack.
"""
import argparse
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import stat
import sys

if __package__:
    from . import build_map
else:
    import build_map

BUILDER = 'build_pilot_pl_opolskie'
REGION = 'PL-16'
OSM = {
    'file': 'opolskie-261227.osm.pbf',
    'url': 'https://download.geofabrik.de/europe/poland/opolskie/opolskie-261227.osm.pbf',
    'date': '2026-12-27T21:21:36Z',
    'bytes': 55748396,
    'sha256': 'a19398aaa84389c999355cc7747c164a1b8d2478ab778951e3f30a64e6545677',
    'credit': '© OpenStreetMap contributors (ODbL 1.0)',
    'licence': 'https://opendatacommons.org/licenses/odbl/1-0/',
}
PRG = {
    'file': 'prg.geojson',
    'url': 'https://ogcapi.geoportal.gov.pl/res/ims/maps/PRG/apiFeatures/collections/'
           'GranicaWojewodztwa/items?limit=16&f=json',
    'date': '2026-12-29T01:43:59.223+01:00',
    'bytes': 13066803,
    'sha256': 'b4a9badaa9b4e2f22c734c307d9234c7e39e0d54100f9644a38509e35945b264',
    'geometry_sha256': '496b7bdcb1b5b54b33ee399a326f2fb78d161df6d08e6d513015ce2fad7dd7b5',
    'credit': 'GUGiK / PRG (PGiK art. 40a/40c)',
    'source': 'Główny Urząd Geodezji i Kartografii, www.geoportal.gov.pl (PRG)',
    'licence': 'https://eli.gov.pl/api/acts/DU/2026/1389/text/T/D20261389L.pdf',
}
GEO = Path('derived/geo')
DATABASES = {'places.sqlite': 'place', 'national.sqlite': 'poi'}
LIBRARY = 'library-data/catalog.json'
RECEIPT = 'map-set.json'
DIRECTORIES = {'derived', 'derived/geo', 'library-data'}
FILES = {LIBRARY, RECEIPT} | {(GEO / name).as_posix() for name in DATABASES}
POLISH = str.maketrans('ąćęłńóśźżĄĆĘŁŃÓŚŹŻ', 'acelnoszzACELNOSZZ')


def digest(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def verify(path, pin, raw=None):
    actual = digest(path) if raw is None else hashlib.sha256(raw).hexdigest()
    if path.stat().st_size != pin['bytes'] or actual != pin['sha256']:
        raise ValueError(f'{path}: wrong size or SHA-256, use the saved snapshot')


def boundary(doc):
    """Use every ring of the selected PRG feature. GeoJSON positions are lon, lat."""
    features = [f for f in doc['features'] if f['properties']['kod'] == '16']
    if len(features) != 1 or features[0]['properties']['nazwaJednostki'] != 'opolskie':
        raise ValueError('expected exactly one Opolskie feature with kod 16')
    geometry = features[0]['geometry']
    encoded = json.dumps(geometry, sort_keys=True, separators=(',', ':')).encode()
    if hashlib.sha256(encoded).hexdigest() != PRG['geometry_sha256']:
        raise ValueError('wrong PL-16 geometry SHA-256')
    polygons = geometry['coordinates']
    if geometry['type'] == 'Polygon':
        polygons = [polygons]
    elif geometry['type'] != 'MultiPolygon':
        raise ValueError('expected PRG polygon geometry')

    # Index edges by latitude to avoid testing all 23,317 segments for each point.
    # No rounding of vertices or test points. PRG polygon interiors are disjoint.
    bands = {}
    for polygon in polygons:
        for ring in polygon:
            if len(ring) < 4 or ring[0] != ring[-1]:
                raise ValueError('incomplete PRG ring')
            for a, b in zip(ring, ring[1:]):
                (x0, y0), (x1, y1) = (a, b) if a[1] <= b[1] else (b, a)
                for band in range(int(y0 * 100), int(y1 * 100) + 1):
                    bands.setdefault(band, []).append((x0, y0, x1, y1))

    def inside(lon, lat):
        # Even-odd crossings include holes. Exclude points on any edge or vertex.
        odd = False
        for x0, y0, x1, y1 in bands.get(int(lat * 100), ()):
            if y0 <= lat <= y1:
                side = (x1 - x0) * (lat - y0) - (lon - x0) * (y1 - y0)
                if side == 0 and min(x0, x1) <= lon <= max(x0, x1):
                    return False
                if lat < y1 and side > 0:
                    odd = not odd
        return odd

    return inside


def regional_builder():
    # Only the PBF reader needs pyosmium.
    if __package__:
        from . import build_places_region
    else:
        import build_places_region
    return build_places_region


def place_rows(rows, inside):
    for name, kind, detail, lat, lon, rank, source in rows:
        if inside(lon, lat):
            # unicode61 folds the other Polish accents. Add the ASCII spelling
            # to the indexed detail only where needed, preserving the display name.
            if 'ł' in name or 'Ł' in name:
                detail += ' · ' + name.translate(POLISH)
            yield name, kind, detail, lat, lon, rank, source


def metadata():
    return {'builder': BUILDER, 'region': REGION, 'name': 'Opolskie', 'scope': 'places and help points',
            **{f'{key}_{k}': str(v) for key, pin in [('osm', OSM), ('prg', PRG)] for k, v in pin.items()}}


def write_databases(folder, pbf, inside):
    regional = regional_builder()
    extract = regional.Extract(REGION, None)
    extract.apply_file(str(pbf), locations=True)
    verify(pbf, OSM)
    places = sorted(place_rows(extract.places, inside))
    pois = sorted(row for row in extract.pois if inside(row[2], row[3]))
    check_tree(folder, partial=True)
    (folder / GEO).mkdir(parents=True)
    pdb, ndb = regional.open_dbs(folder / GEO, False, REGION)
    with closing(pdb), closing(ndb):
        # server.places consults feat/feat_idx for exact village names. Use the
        # shared schema on the fresh DB and leave the geometry tables empty.
        ndb.executescript(build_map.MAP_SCHEMA)
        regional.unique(ndb, 'poi', 'cls,name,lon,lat')
        ndb.executemany('INSERT OR IGNORE INTO poi(cls,name,lon,lat) VALUES (?,?,?,?)', pois)
        ndb.executemany('INSERT INTO meta VALUES (?,?)', metadata().items())
        pdb.executemany('INSERT OR IGNORE INTO place(name,kind,detail,lat,lon,rank,source) '
                        'VALUES (?,?,?,?,?,?,?)', places)
        pdb.execute("INSERT INTO place_fts(place_fts) VALUES ('rebuild')")
        pdb.execute("INSERT INTO place_fts(place_fts,rank) VALUES ('integrity-check',1)")
        for db in (pdb, ndb):
            db.executemany('INSERT OR REPLACE INTO build_meta VALUES (?,?)', metadata().items())
            db.commit()


def receipt(folder, inside=None):
    files, hashes, counts = {}, {}, {}
    for name, table in DATABASES.items():
        path = folder / GEO / name
        key = (GEO / name).as_posix()
        with closing(sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True)) as db:
            if db.execute('PRAGMA integrity_check').fetchall() != [('ok',)]:
                raise ValueError(f'{name}: integrity check failed')
            if dict(db.execute('SELECT key,value FROM build_meta')) != metadata():
                raise ValueError(f'{name}: unexpected builder or sources')
            counts[table] = db.execute(f'SELECT count(*) FROM {table}').fetchone()[0]
            if not counts[table]:
                raise ValueError(f'{name}: empty {table}')
            if inside and any(not inside(x, y) for x, y in db.execute(f'SELECT lon,lat FROM {table}')):
                raise ValueError(f'{name}: point outside PL-16')
            if table == 'place':
                if not db.execute("SELECT 1 FROM place_fts WHERE place_fts MATCH 'Opole'").fetchone():
                    raise ValueError('Opole missing from place index')
            elif db.execute('SELECT 1 FROM feat LIMIT 1').fetchone():
                raise ValueError('unexpected map features')
        files[key], hashes[key] = path.stat().st_size, digest(path)
    return {'builder': BUILDER, 'region': REGION, 'name': 'Opolskie', 'sources': {'osm': OSM, 'prg': PRG},
            'files': files, 'sha256': hashes, 'bytes': sum(files.values()), 'counts': counts}


def encoded(report):
    return (json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + '\n').encode()


def check_entry(path, directory):
    info = path.lstat()
    right_kind = stat.S_ISDIR if directory else stat.S_ISREG
    if (not right_kind(info.st_mode) or (not directory and info.st_nlink > 1) or
            getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
        raise ValueError(f'unexpected link or file type: {path}')


def walk_error(error):
    raise error


def check_tree(folder, *, partial=False):
    """Refuse foreign data, including empty directories, broken links and junctions."""
    check_entry(folder, True)
    found = set()
    for parent, dirs, files in os.walk(folder, followlinks=False, onerror=walk_error):
        for entries, allowed, directory in ((dirs, DIRECTORIES, True), (files, FILES, False)):
            for name in entries:
                path = Path(parent) / name
                key = path.relative_to(folder).as_posix()
                if key not in allowed:
                    raise ValueError(f'unexpected preview entry: {path}')
                check_entry(path, directory)
                found.add(key)
    if not partial and found != DIRECTORIES | FILES:
        raise ValueError(f'incomplete preview: {folder}')
    if LIBRARY in found and (folder / LIBRARY).read_bytes() != b'[]\n':
        raise ValueError(f'modified preview library: {folder}')
    return found


def snapshot(folder):
    if not os.path.lexists(folder):
        return None
    check_tree(folder)
    data = (folder / RECEIPT).read_bytes()
    if data != encoded(receipt(folder)):
        raise ValueError(f'modified preview or receipt: {folder}')
    return data


def build(root):
    root = Path(root)
    live, stage, old = (root / name for name in ('build', 'build.new', 'build.old'))
    for path in (old, stage):
        if os.path.lexists(path):
            raise ValueError(f'inspect and move aside before rebuilding: {path}')
    before = snapshot(live)
    pbf, prg = (root / 'sources' / pin['file'] for pin in (OSM, PRG))
    verify(pbf, OSM)
    raw = prg.read_bytes()
    verify(prg, PRG, raw)
    inside = boundary(json.loads(raw))

    stage.mkdir()
    staged = None
    try:
        (stage / LIBRARY).parent.mkdir()
        with (stage / LIBRARY).open('xb') as f:
            f.write(b'[]\n')
        write_databases(stage, pbf, inside)
        check_tree(stage, partial=True)
        report = receipt(stage, inside)
        data = encoded(report)
        with (stage / RECEIPT).open('xb') as f:
            f.write(data)
        staged = data
        if snapshot(stage) != staged:
            raise ValueError('staged preview changed')
        if os.path.lexists(old) or snapshot(live) != before:
            raise ValueError('previous preview changed during build')
        if before is not None:
            live.rename(old)
        try:
            stage.rename(live)
        except OSError:
            if before is not None:
                old.rename(live)
            raise
    except Exception:
        # A failed exclusive create can mean someone else wrote a file with
        # an allowed name. Only discard an empty skeleton or our verified output.
        if os.path.lexists(stage):
            found = check_tree(stage, partial=True)
            if found <= DIRECTORIES | {LIBRARY} or (staged is not None and snapshot(stage) == staged):
                shutil.rmtree(stage)
        raise

    if before is not None:
        try:
            if snapshot(old) != before:
                raise ValueError('previous preview changed during swap')
            shutil.rmtree(old)
        except (OSError, ValueError, sqlite3.Error) as exc:
            report.update(retained_old=str(old), cleanup_error=str(exc))
            print(f'warning: new build is live, retained build.old: {ascii(str(exc))}', file=sys.stderr)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--root', required=True, type=Path, help='pilot directory containing sources/')
    args = parser.parse_args()
    try:
        report = build(args.root)
    except (OSError, ValueError, sqlite3.Error, RuntimeError, ImportError) as exc:
        parser.exit(1, f'build refused: {ascii(str(exc))}\n')
    print(json.dumps(report, sort_keys=True))


if __name__ == '__main__':
    main()
