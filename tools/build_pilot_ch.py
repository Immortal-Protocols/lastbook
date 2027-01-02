#!/usr/bin/env python3
"""Local Swiss place finder and help points. See docs/PILOT-CH-PLACES.md."""
import argparse
from contextlib import closing, contextmanager
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import stat
import sys
import tempfile
import urllib.request
import zipfile


PBF = 'switzerland-261227.osm.pbf'
ZIP = 'swissboundaries3d_2026-01_2056_5728.gpkg.zip'
GPKG = 'swissBOUNDARIES3D_1_5_LV95_LN02.gpkg'
SOURCES = {
    PBF: dict(url='https://download.geofabrik.de/europe/switzerland/' + PBF,
              date='2026-12-27T21:21:36Z', bytes=554333256,
              sha256='f94bc7892fc0990420e0352dd6dc07413fee652ef63b8790222b047c28be7d63',
              credit='© OpenStreetMap contributors', licence='ODbL 1.0',
              terms='https://opendatacommons.org/licenses/odbl/1-0/'),
    ZIP: dict(url='https://data.geo.admin.ch/ch.swisstopo.swissboundaries3d/'
                  'swissboundaries3d_2026-01/' + ZIP,
              date='2026-01', bytes=37361779,
              sha256='68e922353c76fa5db3cef06a32f9711c0198faa6fbd2b5bcde9edc88b0f8999f',
              credit='©swisstopo', licence='swisstopo OGD v1.3.2021',
              terms='https://www.swisstopo.admin.ch/en/terms-of-use-free-geodata-and-geoservices',
              member=GPKG, member_bytes=74231808,
              member_sha256='1f122cb7a06f2d312a84b7c0a91116348ba907054d487f0a70b9d2302984e6fc'),
}


def digest(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def verify(path, size, sha256):
    if path.stat().st_size != size or digest(path) != sha256:
        raise ValueError(f'Wrong size or SHA-256 for {path.name}')


def fetch(root, reuse=None):
    """Only this command may download. Never overwrite an existing source."""
    dest = root / 'sources'
    dest.mkdir(parents=True, exist_ok=True)
    for name, info in SOURCES.items():
        path = dest / name
        if os.path.lexists(path):
            verify(path, info['bytes'], info['sha256'])
            continue
        with tempfile.TemporaryDirectory(dir=dest) as tmp:
            part = Path(tmp) / name
            if reuse:
                cached = reuse / ('osm/' + PBF if name == PBF else '2026.zip')
                shutil.copyfile(cached, part)
            else:
                with urllib.request.urlopen(info['url'], timeout=120) as src, part.open('xb') as out:
                    shutil.copyfileobj(src, out, length=1024 * 1024)
            verify(part, info['bytes'], info['sha256'])
            if os.name == 'nt':  # Windows rename refuses an existing path, also on exFAT.
                part.rename(path)
            else:
                os.link(part, path)
    return SOURCES


def lv95(blob):
    import shapely

    # This edition uses little endian, SRS 2056 and a 48-byte XYZ envelope.
    if blob[:8] != b'GP\x00\x05\x08\x08\x00\x00':
        raise ValueError('Expected swissBOUNDARIES3D EPSG:2056 geometry')
    return shapely.from_wkb(blob[56:])


def read_mask(path):
    """Decode the pinned LV95 GeoPackage, preserving every ring and dropping only Z."""
    import pyproj
    import shapely

    project = pyproj.Transformer.from_crs(2056, 4326, always_xy=True)

    def polygon(blob):
        geom = shapely.transform(lv95(blob), project.transform, interleaved=False)
        if geom.geom_type != 'MultiPolygon' or geom.is_empty or not geom.is_valid:
            raise ValueError('Invalid boundary')
        return geom

    with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)) as db:
        countries = {icc: polygon(blob) for icc, blob in db.execute('SELECT icc,geom FROM tlm_landesgebiet')}
        town = db.execute("""SELECT h.kantonsnummer, k.name, h.geom
            FROM tlm_hoheitsgebiet h JOIN tlm_kantonsgebiet k
            ON h.kantonsnummer=k.kantonsnummer AND h.icc=k.icc
            WHERE h.icc='CH' AND h.name='Moutier'""").fetchone()
    if not town or town[:2] != (26, 'Jura'):
        raise ValueError('Expected Moutier in Jura (CH-JU, canton 26)')
    country = countries['CH']
    holes = [shapely.Polygon(ring) for part in country.geoms for ring in part.interiors]
    if len(holes) != 2 or not all(any(h.equals(countries[c]) for h in holes) for c in ('DE', 'IT')):
        raise ValueError('Expected the Buesingen and Campione holes')
    if not country.relate_pattern(countries['LI'], 'F********'):
        raise ValueError('Liechtenstein overlaps Switzerland')
    shapely.prepare(country)
    return country, polygon(town[2])


@contextmanager
def boundary_file(root):
    for name, info in SOURCES.items():
        verify(root / 'sources' / name, info['bytes'], info['sha256'])
    with tempfile.TemporaryDirectory(dir=root) as tmp, zipfile.ZipFile(root / 'sources' / ZIP) as z:
        info = SOURCES[ZIP]
        if z.namelist() != [GPKG] or z.getinfo(GPKG).file_size != info['member_bytes']:
            raise ValueError('Unexpected boundary archive contents')
        path = Path(z.extract(GPKG, tmp))
        verify(path, info['member_bytes'], info['member_sha256'])
        yield path


def aliases(tags, name):
    """Keep local spellings. FTS5 already indexes both halves of a paired name."""
    seen = {name.casefold(), *(part.strip().casefold() for part in name.split('/'))}
    for language in ('de', 'fr', 'it', 'rm', 'en'):
        for label in tags.get('name:' + language, '').split(';'):
            label = label.strip()
            if label and label.casefold() not in seen:
                seen.add(label.casefold())
                yield label


def extract(path, country, region):
    import osmium
    import shapely

    # Apply the regional classes and centroid rule before testing the exact point.
    # The C++ filter skips irrelevant objects only after area assembly.
    objects = osmium.FileProcessor(path).with_areas().with_filter(
        osmium.filter.KeyFilter('place', 'amenity', 'emergency', 'shop', 'tourism'))
    places, pois, settlements = {}, {}, {}
    inside = set()
    for obj in objects:
        if not (obj.is_node() or obj.is_area()):
            continue
        tags = obj.tags
        kind = tags.get('place')
        name = tags.get('name')
        if not name and kind in region.PLACE:
            name = next(aliases(tags, ''), '')
        name = name or region.local_name(tags)
        rank = region.PLACE.get(kind) if name else None
        cls = None if rank else region.poi_class(tags)
        if not (rank or cls):
            continue
        xy = (obj.location.lon, obj.location.lat) if obj.is_node() else region.area_centroid(obj)
        if not xy or not shapely.intersects_xy(country, *xy):
            continue
        lon, lat = xy
        if cls:
            pois[cls, name, lon, lat] = None
            continue
        key = name, kind, lat, lon
        inside.add(key)
        # A town can have a label node and a boundary. Merge only the same
        # named settlement with the same identifier, preferring the node.
        if rank <= 2 and tags.get('wikidata'):
            identity = name, kind, tags['wikidata']
            key = settlements.setdefault(identity, key)  # nodes precede areas
        places.setdefault(key, {}).update(dict.fromkeys(aliases(tags, name)))
    return places, pois, len(inside)


def place_rows(places, ranks, gpkg):
    """Disambiguate smaller namesakes of a paired city or town, e.g. Biel (Goms).

    The reader puts exact display-name hits ahead of cities and stops at 20.
    Keep the local name searchable and the municipality visible on each such hit.
    """
    import pyproj
    import shapely

    paired = {part.strip() for name, kind, _, _ in places if ranks[kind] <= 2 and '/' in name
              for part in name.split('/')}
    project = pyproj.Transformer.from_crs(4326, 2056, always_xy=True)
    with closing(sqlite3.connect(gpkg.as_uri() + '?mode=ro', uri=True)) as db:
        for (name, kind, lat, lon), labels in places.items():
            if name in paired and ranks[kind] > 2:
                x, y = project.transform(lon, lat)
                candidates = db.execute("""SELECT h.name,h.geom FROM tlm_hoheitsgebiet h
                    JOIN rtree_tlm_hoheitsgebiet_geom r ON h.id=r.id
                    WHERE h.icc='CH' AND h.objektart='Gemeindegebiet'
                    AND ? BETWEEN r.minx AND r.maxx AND ? BETWEEN r.miny AND r.maxy""", (x, y))
                matches = [town for town, blob in candidates if shapely.contains_xy(lv95(blob), x, y)]
                if len(matches) == 1:
                    name = f'{name} ({matches[0]})'
            detail = ' · '.join([*labels, 'CH (OpenStreetMap)'])
            yield name, kind, detail, lat, lon, ranks[kind], 'OpenStreetMap'


def metadata(before):
    return {'builder': 'build_pilot_ch', 'region': 'CH', 'scope': 'places and help points only',
            'sources': json.dumps(SOURCES, sort_keys=True, ensure_ascii=False),
            'mask': 'tlm_landesgebiet CH with DE and IT holes, EPSG:2056 to EPSG:4326',
            'moutier': 'CH-JU (Jura, 26)', 'places_before_merge': str(before)}


def write_databases(stage, path, country, gpkg):
    if __package__:
        from . import build_places_region as region
    else:
        import build_places_region as region
    places, pois, before = extract(path, country, region)
    pdb, ndb = region.open_dbs(stage, False, 'CH')
    with closing(pdb), closing(ndb):
        pdb.executemany('INSERT INTO place(name,kind,detail,lat,lon,rank,source) VALUES(?,?,?,?,?,?,?)',
                        place_rows(places, region.PLACE, gpkg))
        pdb.execute("INSERT INTO place_fts(place_fts) VALUES('rebuild')")
        ndb.executemany('INSERT INTO poi(cls,name,lon,lat) VALUES(?,?,?,?)', pois)
        for db in (pdb, ndb):
            db.executemany('INSERT OR REPLACE INTO build_meta VALUES(?,?)', metadata(before).items())
            db.commit()
    return before, {'places.sqlite': len(places), 'national.sqlite': len(pois)}


TABLES = {'places.sqlite': 'place', 'national.sqlite': 'poi'}
FILES = {*TABLES, 'receipt.json'}


def plain(path, directory=False):
    s = path.lstat()
    if getattr(s, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        return False  # includes Windows junctions
    return stat.S_ISDIR(s.st_mode) if directory else stat.S_ISREG(s.st_mode) and s.st_nlink == 1


def layout(folder):
    # This pilot is flat. No subdirectory (including a preview library) is ours.
    if not plain(folder, directory=True) or {p.name for p in folder.iterdir()} != FILES:
        raise ValueError(f'Unexpected files, directories or links in {folder}')
    for name in FILES:
        if not plain(folder / name):
            raise ValueError(f'Unexpected file or link: {folder / name}')


def measurements(folder, counts, before):
    return {'region': 'CH', 'name': 'Switzerland', 'scope': 'local pilot',
            'sources': SOURCES, 'places_before_merge': before, 'moutier': 'CH-JU',
            'files': {name: {'bytes': (folder / name).stat().st_size, 'sha256': digest(folder / name),
                             'rows': counts[name]} for name in TABLES}}


def encoded(receipt):
    return (json.dumps(receipt, ensure_ascii=False, indent=2, sort_keys=True) + '\n').encode()


def verify_places(db, town):
    import shapely

    # rank=1 checks postings against the external content, even if an index is
    # internally consistent but stale. Run the FTS command only on a private copy.
    with closing(sqlite3.connect(':memory:')) as copy:
        db.backup(copy)
        copy.execute("INSERT INTO place_fts(place_fts,rank) VALUES('integrity-check',1)")
    rows = db.execute("SELECT lon,lat FROM place WHERE name='Moutier' AND kind='town'").fetchall()
    if len(rows) != 1 or not shapely.intersects_xy(town, *rows[0]):
        raise ValueError('Moutier does not match the Jura municipality')
    for query, name in [('Genf', 'Genève'), ('Zurigo', 'Zürich'), ('Biel', 'Biel/Bienne'),
                        ('Bienne', 'Biel/Bienne'), ('Cuira', 'Chur'), ('Sitten', 'Sion')]:
        hits = db.execute("""SELECT p.name FROM place_fts f JOIN place p ON p.id=f.rowid
            WHERE place_fts MATCH ? AND p.rank<=2 AND p.name=?""", (f'"{query}"*', name)).fetchall()
        if hits != [(name,)]:
            raise ValueError(f'Expected one {name} for {query}')


def check_bundle(folder, masks):
    import shapely

    layout(folder)
    country, town = masks
    raw = (folder / 'receipt.json').read_bytes()
    data = json.loads(raw)
    if not isinstance(data, dict) or type(data.get('places_before_merge')) is not int:
        raise ValueError('Invalid pilot receipt')
    before = data['places_before_merge']
    counts = {}
    for name, table in TABLES.items():
        with closing(sqlite3.connect((folder / name).as_uri() + '?mode=ro', uri=True)) as db:
            if db.execute('PRAGMA integrity_check').fetchall() != [('ok',)]:
                raise ValueError(f'SQLite integrity check failed for {name}')
            if dict(db.execute('SELECT key,value FROM build_meta')) != metadata(before):
                raise ValueError(f'Wrong metadata in {name}')
            points = db.execute(f'SELECT lon,lat FROM {table}').fetchall()
            if not points or not shapely.intersects_xy(country, *zip(*points)).all():
                raise ValueError(f'Empty or out-of-mask {table}')
            counts[name] = len(points)
            if table == 'place':
                verify_places(db, town)
    receipt = measurements(folder, counts, before)
    if raw != encoded(receipt):
        raise ValueError('Receipt, counts or database hashes do not match')
    return receipt


def safe_text(value):
    return str(value).encode('ascii', 'backslashreplace').decode('ascii')


def build(root):
    live, stage, old = (root / p for p in ('build', 'build.new', 'build.old'))
    for path in (old, stage):
        if os.path.lexists(path):
            raise ValueError(f'Inspect and remove {path} before rebuilding')
    existing = os.path.lexists(live)
    if existing:
        layout(live)
    stage.mkdir()
    try:
        with boundary_file(root) as gpkg:
            masks = read_mask(gpkg)
            previous = check_bundle(live, masks) if existing else None
            before, counts = write_databases(stage, root / 'sources' / PBF, masks[0], gpkg)
        receipt = measurements(stage, counts, before)
        with (stage / 'receipt.json').open('xb') as f:
            f.write(encoded(receipt))
        check_bundle(stage, masks)
        if os.path.lexists(old) or os.path.lexists(live) != existing:
            raise ValueError('Build directories changed during the build')
        if existing:
            if check_bundle(live, masks) != previous:
                raise ValueError('Live build changed during the build')
            layout(live)
            live.rename(old)
        try:
            if existing:
                layout(old)
            layout(stage)
            stage.rename(live)
        except BaseException:
            if existing:
                old.rename(live)
            raise
    except BaseException:
        # Only clean our own stage. Preserve anything unexpected for inspection.
        if plain(stage, directory=True) and all(p.name in FILES and plain(p) for p in stage.iterdir()):
            remove_bundle(stage)
        raise

    if existing:
        try:
            layout(old)
            remove_bundle(old)
        except (OSError, ValueError) as exc:
            receipt['retained_old'] = str(old)
            receipt['cleanup_error'] = str(exc)
            print(safe_text(f'warning: published build, retained {old}: {exc}'), file=sys.stderr)
    return receipt


def remove_bundle(folder):
    # Never recursively delete a file or directory added during the swap.
    for name in FILES:
        (folder / name).unlink(missing_ok=True)
    folder.rmdir()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=('fetch', 'build', 'check'))
    parser.add_argument('--root', type=Path, required=True, help='dedicated pilot directory')
    parser.add_argument('--reuse', type=Path, help='fetch from the local regions/ch archive')
    args = parser.parse_args()
    root = args.root.absolute()
    try:
        if args.command == 'fetch':
            result = fetch(root, args.reuse)
        elif args.command == 'build':
            result = build(root)
        else:
            with boundary_file(root) as gpkg:
                result = check_bundle(root / 'build', read_mask(gpkg))
        print(json.dumps(result, indent=2, sort_keys=True))
    except (OSError, ValueError, RuntimeError, sqlite3.Error, zipfile.BadZipFile, KeyError) as exc:
        parser.exit(1, safe_text(exc) + '\n')


if __name__ == '__main__':
    main()
