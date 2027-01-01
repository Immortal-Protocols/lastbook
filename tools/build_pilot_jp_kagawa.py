#!/usr/bin/env python3
"""Build a local Kagawa (JP-37) places and help-points pilot from two pinned inputs.

See docs/PILOT-JP-KAGAWA.md. Only the OSM reader needs osmium. No network access.
"""
import argparse
import hashlib
import json
import os
import shutil
import sqlite3
import stat
import sys
import zipfile
from collections import Counter, defaultdict
from contextlib import closing, contextmanager
from dataclasses import asdict, dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from engine.setup import install
from tools import build_map
from tools.build_region_es import GEO, PLACE_SCHEMA, finish_databases, sha256

CODE = 'JP-37'
NAME = 'Kagawa'
BOX = (133.29, 33.86, 134.60, 34.72)
POLYGONS = 721
ARCHIVE = 'Lastbook-Map-JP-37.zip'
BUILDER = 'build_pilot_jp_kagawa'
OSM_CREDIT = '© OpenStreetMap contributors (ODbL 1.0)'
MLIT_CREDIT = (
    '出典：「国土数値情報（行政区域データ）」（国土交通省）（https://nlftp.mlit.go.jp/ksj/gml/datalist/KsjTmplt-N03-2026.html）'
    '（2026年12月28日取得）。「国土数値情報（行政区域データ）」をもとにLastbookが香川県の外接矩形を算出し、'
    '行政区域ポリゴンでOSM地点を抽出。'
    'CC BY 4.0（https://creativecommons.org/licenses/by/4.0/legalcode.ja）')
CREDIT = (OSM_CREDIT + ' https://www.openstreetmap.org/copyright https://opendatacommons.org/licenses/odbl/1-0/\n'
          + MLIT_CREDIT + '\nLastbook used MLIT KSJ N03-2026 polygons to select OSM points in Kagawa.')
CAUTION = (
    'OSM amenity=shelter and other shelter rows are ordinary shelters or huts. They do not establish official '
    'Japanese municipal disaster evacuation designations. Neither municipal register is included. '
    '指定緊急避難場所 are immediate emergency evacuation sites with eight separate hazard flags '
    '(flood, landslide/debris flow, storm surge, earthquake, tsunami, large fire, inland flooding, volcanic). '
    '指定避難所 are temporary-stay shelters with eligibility and municipal conditions. '
    'Overlapping facilities have separate IDs and roles. Never sum them as distinct sites or merge them into one pin. '
    'GSI ご利用上の注意.txt warns that municipal data may be incomplete or stale and offline copies age. '
    'Always confirm current designations with the municipality. Never infer a site is open or safe for another hazard. '
    'Pass these cautions on when sharing. https://www.gsi.go.jp/bousaichiri/hinanbasho-menseki.html')


@dataclass(frozen=True)
class Pin:
    url: str
    bytes: int
    sha256: str

    def verify(self, path):
        if path.stat().st_size != self.bytes or sha256(path) != self.sha256:
            raise ValueError(f'Wrong size or SHA-256 for {path.name}')


PBF = Pin('https://download.geofabrik.de/asia/japan/shikoku/shikoku-261227.osm.pbf', 93630968,
          '77e17daa7cfae679b4039a9a380349264bcf10ec799fa480ac9d4dc95eb90cf1')
ZIP = Pin('https://nlftp.mlit.go.jp/ksj/gml/data/N03/N03-2026/N03-20260101_GML.zip', 803201348,
          '1f714fca019e22e6f84012dba420384fc7b49c6ad8bd0a867ab1cfb593a78477')
MEMBER = 'N03-20260101_prefecture.geojson'
N03 = Pin(ZIP.url + '#' + MEMBER, 520253662,
          'ec0ce93b4adf3f4bc0158bc4bae08fc0f84b85e71e4233764a9225d769c5e93a')


@contextmanager
def boundary_stream(path):
    if path.suffix.lower() == '.zip':
        ZIP.verify(path)
        with zipfile.ZipFile(path) as archive:
            if archive.namelist().count(MEMBER) != 1 or archive.getinfo(MEMBER).file_size != N03.bytes:
                raise ValueError('Expected exactly one pinned ' + MEMBER)
            with archive.open(MEMBER) as stream:
                yield stream
    else:
        # Unlike the ZIP member this stream has no enclosing archive pin. Authenticate
        # it before treating any of its coordinates as array or range bounds.
        N03.verify(path)
        with path.open('rb') as stream:
            yield stream


def band(lat):
    return int(lat * 100)


def index_ring(points):
    """Only edges crossing the query latitude's hundredth of a degree need testing."""
    if len(points) < 4 or points[0] != points[-1]:
        raise ValueError('Invalid N03 ring')
    edges = defaultdict(list)
    for (x1, y1), (x2, y2) in zip(points, points[1:]):
        if y1 > y2:
            x1, y1, x2, y2 = x2, y2, x1, y1
        edge = x1, y1, x2, y2
        for row in range(band(y1), band(y2) + 1):
            edges[row].append(edge)
    return edges


def in_ring(edges, x, y):
    """Ray to the east. Count a vertex on just one edge. None denotes the boundary."""
    inside = False
    for x1, y1, x2, y2 in edges.get(band(y), ()):
        if y1 <= y <= y2:
            cross = (x2 - x1) * (y - y1) - (x - x1) * (y2 - y1)
            if cross == 0 and min(x1, x2) <= x <= max(x1, x2):
                return None
            if y < y2 and cross > 0:
                inside = not inside
    return inside


class Boundaries:
    def __init__(self):
        self.rows = defaultdict(list)
        self.count = 0

    def add(self, code, polygon):
        xs, ys = zip(*polygon[0])
        west, south, east, north = min(xs), min(ys), max(xs), max(ys)
        if east < BOX[0] or north < BOX[1] or west > BOX[2] or south > BOX[3]:
            return
        if code == CODE:
            self.count += 1
        rings = [index_ring(points) for points in polygon]
        for row in range(band(south), band(north) + 1):
            self.rows[row].append((code, west, south, east, north, rings))

    def owner(self, lon, lat):
        """Include shell and hole edges. On shared boundaries give Kagawa priority."""
        other = None
        for code, west, south, east, north, rings in self.rows.get(band(lat), ()):
            if not (west <= lon <= east and south <= lat <= north):
                continue
            if in_ring(rings[0], lon, lat) is False:
                continue
            if any(in_ring(hole, lon, lat) for hole in rings[1:]):
                continue
            if code == CODE:
                return code
            other = other or code
        return other


def load_boundary(path):
    """Hash the complete member and stream its one-feature-per-line N03 export."""
    result = Boundaries()
    digest = hashlib.sha256()
    size = 0
    with boundary_stream(path) as stream:
        for line in stream:
            size += len(line)
            digest.update(line)
            # The pinned edition has one complete Feature per line after the collection header.
            if b'"Feature"' not in line[:32]:
                continue
            feature = json.loads(line.rstrip().removesuffix(b','))
            props = feature['properties']
            code = 'JP-' + props['N03_007'][:2]
            if (code == CODE) != (props['N03_001'] == '香川県'):
                raise ValueError('Inconsistent N03 prefecture name and code')
            geom = feature['geometry']
            if geom['type'] != 'MultiPolygon':
                raise ValueError('Expected N03 MultiPolygon')
            for polygon in geom['coordinates']:
                result.add(code, polygon)
    if size != N03.bytes or digest.hexdigest() != N03.sha256:
        raise ValueError('Wrong size or SHA-256 for ' + MEMBER)
    if result.count != POLYGONS:
        raise ValueError(f'Expected {POLYGONS} Kagawa polygons, got {result.count}')
    return result


ALIASES = ('name:ja', 'name:ja-Hira', 'name:ja-Kana', 'name:ja_rm', 'name:ja-Latn', 'name:en')


def extract(path):
    from tools import build_places_region as osm

    class Kagawa(osm.Extract):
        def add_place(self, tags, name, lat, lon):
            if not super().add_place(tags, name, lat, lon):
                return False
            # Keep the existing alternate name too. Never synthesize a reading.
            names = [name, osm.local_name(tags), *(tags.get(k) for k in ALIASES)]
            aliases = list(dict.fromkeys(filter(None, names)))[1:]
            detail = ' · '.join(aliases + [f'{NAME} (OpenStreetMap)'])
            row = self.places[-1]
            self.places[-1] = (*row[:2], detail, *row[3:])
            return True

    reader = Kagawa(NAME, BOX)
    reader.apply_file(str(path), locations=True)
    return reader.places, reader.pois


def clip(boundary, rows, layer):
    """Deduplicate like build_places_region. Audit neighbours separately from unmatched points."""
    seen, kept, others, samples = set(), [], Counter(), []
    for row in rows:
        if layer == 'places':
            name, kind, _, lat, lon, _, _ = row
        else:
            kind, name, lon, lat = row
        key = name, kind, lon, lat
        if key in seen:
            continue
        seen.add(key)
        owner = boundary.owner(lon, lat)
        if owner == CODE:
            kept.append(row)
        elif owner:
            others[owner] += 1
        elif len(samples) < 5:
            samples.append(dict(name=name, kind=kind, lon=lon, lat=lat))
    return sorted(kept), dict(candidates=len(seen), kept=len(kept), neighbours=dict(others),
                              unmatched=len(seen) - len(kept) - sum(others.values()), samples=samples)


def metadata():
    return dict(builder=BUILDER, region=CODE, title=NAME, credit=CREDIT, evacuation_caution=CAUTION,
                source=PBF.url, source_sha256=PBF.sha256, data_as_of='2026-12-27',
                boundary=N03.url, boundary_sha256=N03.sha256, boundary_as_of='2026-01-01')


def write_databases(geo, places, pois):
    geo.mkdir(parents=True)
    meta = metadata()
    with closing(sqlite3.connect(geo / 'places.sqlite')) as db, db:
        db.executescript(PLACE_SCHEMA + '''
            CREATE UNIQUE INDEX place_key ON place(name,kind,lat,lon);
            CREATE TABLE build_meta(key TEXT PRIMARY KEY, value TEXT);''')
        db.executemany('INSERT INTO build_meta VALUES (?,?)', meta.items())
        db.executemany('INSERT INTO place(name,kind,detail,lat,lon,rank,source) VALUES (?,?,?,?,?,?,?)', places)
        db.execute("INSERT INTO place_fts(place_fts) VALUES ('rebuild')")
        db.execute("INSERT INTO place_fts(place_fts,rank) VALUES ('integrity-check',1)")
    with closing(sqlite3.connect(geo / 'national.sqlite')) as db, db:
        db.executescript(build_map.MAP_SCHEMA + 'CREATE UNIQUE INDEX poi_key ON poi(cls,name,lon,lat);')
        db.executemany('INSERT INTO meta VALUES (?,?)', meta.items())
        db.executemany('INSERT INTO poi(cls,name,lon,lat) VALUES (?,?,?,?)', pois)
        # The reader uses these same place labels for tiles and for ranking exact island matches.
        for fid, (name, kind, _, lat, lon, _, _) in enumerate(places, 1):
            z = build_map.PLACE_Z.get(kind, 14)
            db.execute("INSERT INTO feat VALUES (?, 'place', ?, ?, ?, ?)",
                       (fid, kind, name, z, build_map.pack([[lon, lat]])))
            db.execute('INSERT INTO feat_idx VALUES (?,?,?,?,?,?,?)', (fid, lon, lon, lat, lat, z, 30))
    finish_databases(geo, meta, len(places))


MAP_FILES = tuple(f'derived/geo/{name}' for name in (
    'map.sqlite', 'national-status.json', 'national.sqlite', 'places.sqlite', 'socal-cells.json'))
MEMBERS = (*MAP_FILES, 'map-set.json')
PREVIEW = 'library-data/catalog.json'
FILES = {ARCHIVE, 'build.json', 'data/' + PREVIEW, *('data/' + name for name in MEMBERS)}
DIRS = {'data', 'data/library-data', 'data/derived', 'data/derived/geo'}


def encoded(obj):
    return (json.dumps(obj, ensure_ascii=False, sort_keys=True, indent=2) + '\n').encode()


def map_info(data, stats, zipped):
    files = {rel: (data / rel).stat().st_size for rel in MAP_FILES}
    sources = dict(pbf=asdict(PBF), boundary=asdict(N03))
    if zipped:
        sources['archive'] = asdict(ZIP)
    return dict(metadata(), name=CODE, country='JP', bounds=list(BOX), files=files, bytes=sum(files.values()),
                sources=sources, polygons=POLYGONS, clipping=stats,
                sha256={rel: sha256(data / rel) for rel in MAP_FILES})


def package(folder, stats, zipped):
    data = folder / 'data'
    info = map_info(data, stats, zipped)
    (data / 'map-set.json').write_bytes(encoded(info))
    (data / 'library-data').mkdir()
    (data / PREVIEW).write_bytes(b'[]\n')
    # As in build_region_es.pack_map, but with JP provenance and a fixed platform and timestamp.
    with zipfile.ZipFile(folder / ARCHIVE, 'x') as archive:
        for rel in MEMBERS:
            item = zipfile.ZipInfo(rel, (2026, 12, 27, 0, 0, 0))
            item.create_system = 3
            archive.writestr(item, (data / rel).read_bytes(), compress_type=zipfile.ZIP_DEFLATED)
    receipt = report(folder, info)
    (folder / 'build.json').write_bytes(encoded(receipt))
    return receipt


def report(folder, info):
    archive = folder / ARCHIVE
    manifest = folder / 'data/map-set.json'
    # A local size/hash record only. Nothing is registered in the Setup catalog.
    entry = dict(id=CODE, title=NAME, kind='region', available=False, includes='Places and ordinary OSM help points',
                 installed_bytes=info['bytes'] + manifest.stat().st_size,
                 files=[dict(name=ARCHIVE, kind='zip', size=archive.stat().st_size, sha256=sha256(archive))])
    return dict(info, map_set_sha256=sha256(manifest), entry=entry)


def check_databases(geo, stats):
    places, pois = stats['places']['kept'], stats['poi']['kept']
    if not places or not pois:
        raise ValueError('Missing Kagawa places or help points')
    for name in ('places', 'national', 'map'):
        path = geo / (name + '.sqlite')
        with closing(sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True)) as db:
            if db.execute('PRAGMA integrity_check').fetchall() != [('ok',)]:
                raise ValueError('Failed integrity check: ' + name)
            table = 'build_meta' if name == 'places' else 'meta'
            if dict(db.execute('SELECT key,value FROM ' + table)) != metadata():
                raise ValueError('Incorrect provenance: ' + name)
            if name == 'places':
                counts = {'place': places}
                if not db.execute("SELECT 1 FROM place_fts WHERE place_fts MATCH 'Kagawa' LIMIT 1").fetchone():
                    raise ValueError('Empty place index')
            elif name == 'national':
                counts = {'feat': places, 'feat_idx': places, 'poi': pois}
            else:
                counts = {'feat': 0, 'feat_idx': 0, 'poi': 0}
            for table, count in counts.items():
                if db.execute('SELECT count(*) FROM ' + table).fetchone()[0] != count:
                    raise ValueError('Unexpected row count: ' + table)


def check_tree(folder):
    """Refuse extra paths even inside expected directories. Never descend into junctions."""
    def check_path(path, allowed, is_dir):
        rel = path.relative_to(folder).as_posix()
        st = path.lstat()
        if (rel not in allowed or getattr(st, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
                or not (stat.S_ISDIR if is_dir else stat.S_ISREG)(st.st_mode)):
            raise ValueError('Unexpected file, directory or link: ' + rel)

    def fail(error):
        raise error

    check_path(folder, {'.'}, True)
    for root, dirs, files in os.walk(folder, followlinks=False, onerror=fail):
        for name in dirs:
            check_path(Path(root) / name, DIRS, True)
        for name in files:
            check_path(Path(root) / name, FILES, False)


def check_preview(folder):
    check_tree(folder)
    if (folder / 'data' / PREVIEW).read_bytes() != b'[]\n':
        raise ValueError('Modified preview library')


def verify(folder):
    check_preview(folder)
    data = folder / 'data'
    info = install.check_map(data)
    if info != map_info(data, info['clipping'], 'archive' in info['sources']):
        raise ValueError('Incorrect map-set.json or changed map files')
    check_databases(data / GEO, info['clipping'])
    expected = report(folder, info)
    saved = json.loads((folder / 'build.json').read_bytes())
    if not isinstance(saved, dict):
        raise ValueError('Invalid build receipt')
    if saved.get('retained_old') == 'build.old' and isinstance(saved.get('cleanup_error'), str):
        expected.update(retained_old='build.old', cleanup_error=saved['cleanup_error'])
    if saved != expected:
        raise ValueError('Incorrect build receipt or changed archive')
    size = expected['entry']['installed_bytes']
    path = folder / ARCHIVE
    if install.check_zip(path, size, install.map_member)[1] != size:
        raise ValueError('Incorrect ZIP size')
    with zipfile.ZipFile(path) as archive:
        if archive.namelist() != list(MEMBERS):
            raise ValueError('Incorrect ZIP members')
        for rel in MEMBERS:
            if archive.read(rel) != (data / rel).read_bytes():
                raise ValueError('ZIP member mismatch: ' + rel)
    return saved


def check_live(live, old):
    if os.path.lexists(old):
        if not live.is_dir() or live.is_symlink():
            raise ValueError('Inspect and restore build.old/ to build/ to preserve the only previous build. '
                             'Discard it only after verification.')
        raise ValueError('Inspect retained build.old/ and remove it only after verifying build/.')
    if os.path.lexists(live):
        return verify(live)


def ascii_text(error):
    return str(error).encode('ascii', 'backslashreplace').decode()


def build(root, pbf, boundary):
    live, stage, old = (root / name for name in ('build', 'build.new', 'build.old'))
    previous = check_live(live, old)
    if os.path.lexists(stage):
        raise ValueError('Inspect existing build.new/ before rebuilding')
    PBF.verify(pbf)
    polygons = load_boundary(boundary)
    places, pois = extract(pbf)
    places, place_stats = clip(polygons, places, 'places')
    pois, poi_stats = clip(polygons, pois, 'poi')
    stage.mkdir(parents=True)
    try:
        write_databases(stage / 'data' / GEO, places, pois)
        receipt = package(stage, dict(places=place_stats, poi=poi_stats), boundary.suffix.lower() == '.zip')
        if verify(stage) != receipt or check_live(live, old) != previous:
            raise ValueError('Build changed during rebuild')
        if previous:
            live.rename(old)
        try:
            stage.rename(live)
        except BaseException:
            if previous:
                old.rename(live)
            raise
    except BaseException:
        check_tree(stage)
        shutil.rmtree(stage)
        raise

    if previous:
        try:
            check_preview(old)
            shutil.rmtree(old)
        except (OSError, ValueError) as error:
            receipt.update(retained_old='build.old', cleanup_error=ascii_text(error))
            print('WARNING: New build is live. Inspect retained build.old/: ' + ascii_text(error), file=sys.stderr)
            try:
                with (live / 'cleanup.tmp').open('xb') as f:
                    f.write(encoded(receipt))
                (live / 'cleanup.tmp').replace(live / 'build.json')
            except OSError as write_error:
                print('WARNING: Could not record cleanup failure: ' + ascii_text(write_error), file=sys.stderr)
    return receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('step', choices=('build', 'check'))
    parser.add_argument('--out', required=True, type=Path, help='parent directory for build/')
    parser.add_argument('--pbf', type=Path, help='shikoku-261227.osm.pbf')
    parser.add_argument('--boundary', type=Path, help='N03-20260101_GML.zip or ' + MEMBER)
    args = parser.parse_args()
    if args.step == 'build' and not (args.pbf and args.boundary):
        parser.error('build needs --pbf and --boundary')
    try:
        if args.step == 'build':
            receipt = build(args.out, args.pbf, args.boundary)
        else:
            receipt = verify(args.out / 'build')
    except (OSError, ValueError, RuntimeError, ImportError, KeyError, TypeError, sqlite3.Error,
            zipfile.BadZipFile, install.Refused) as error:
        sys.exit('JP-37: ' + ascii_text(error))
    print('JP-37 OK: %d polygons, %d places, %d help points' %
          (receipt['polygons'], receipt['clipping']['places']['kept'], receipt['clipping']['poi']['kept']))


if __name__ == '__main__':
    main()
