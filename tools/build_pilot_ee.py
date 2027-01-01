#!/usr/bin/env python3
"""Build Estonia's offline places and help-point pilot from two local, pinned inputs.

See docs/PILOT-EE-PLACES.md. The ZIP is a local round-trip check only.
"""
import argparse
from collections import Counter, defaultdict
from contextlib import closing
from itertools import pairwise
import json
import math
import os
from pathlib import Path
import shutil
import sqlite3
import stat
import struct
import sys
import zipfile

if __name__ == '__main__':
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from engine.setup import install
from tools.build_region_es import sha256

PBF = {
    'url': 'https://download.geofabrik.de/europe/estonia/estonia-261227.osm.pbf',
    'bytes': 125603972, 'sha256': 'fb794441c98ca12af5d31164f4b4f4a58e0ef127d5e6d5972bc1c542fbc66a6f',
    'date': '2026-12-27T21:21:36Z', 'credit': '© OpenStreetMap contributors',
    'licence': 'ODbL 1.0', 'terms': 'https://opendatacommons.org/licenses/odbl/1-0/',
    'envelope': [20.85166, 57.49764, 28.21426, 59.99705],
}
COUNTIES = {
    'url': 'https://s3.pilw.io/rp-kemit-kataster/EHAK/maakond_shp.zip',
    'bytes': 8233358, 'sha256': '8c48fabe4e04006641cd82347b12f82561282aa0d10c79df251ed42a08926e46',
    'date': '2026-11-01', 'credit': 'Haldus- ja asustusjaotus: Maa- ja Ruumiamet 01.11.2026',
    'licence': 'MaRu-MTP', 'terms': 'https://kataster.ee/sites/default/files/documents/2024-03/'
                                  'MTP_andmeteenuste_kasutustingimused.pdf',
    'crs': 'EPSG:3301',
}
# WGS84 extrema of the pinned county vertices, without a margin. Neither rectangle is a clip.
BOUNDS = [21.764538800975576, 57.509312841268255, 28.208962251700623, 59.82201422353426]
CODES = '37 39 45 50 52 56 60 64 68 71 74 79 81 84 87'.split()
CHECKS = {
    'Tallinn': ('city', '37'), 'Tartu': ('city', '79'), 'Narva': ('town', '45'),
    'Jõhvi': ('town', '45'), 'Pärnu': ('town', '68'), 'Võru': ('town', '87'),
    'Põlva': ('town', '64'), 'Kuressaare': ('town', '74'), 'Kärdla': ('town', '39'),
    'Saaremaa': ('island', '74'), 'Hiiumaa': ('island', '39'), 'Muhu': ('island', '74'),
    'Vormsi': ('island', '56'), 'Ruhnu': ('island', '74'), 'Kihnu': ('island', '68'),
    'Piirissaar': ('island', '79'), 'Vaindloo': ('islet', '60'), 'Nootamaa': ('islet', '74'),
}


def verify(path, pin):
    if path.stat().st_size != pin['bytes'] or sha256(path) != pin['sha256']:
        raise ValueError(f'Wrong size or SHA-256 for {path.name}. Check the pinned snapshot.')


def _lambert():
    """EPSG method 9802, GRS 80 and the two standard parallels in maakond.prj."""
    f = 1 / 298.257222101
    e = math.sqrt(f * (2 - f))

    def m(phi):
        return math.cos(phi) / math.sqrt(1 - (e * math.sin(phi)) ** 2)

    def t(phi):
        s = e * math.sin(phi)
        return math.tan(math.pi / 4 - phi / 2) / ((1 - s) / (1 + s)) ** (e / 2)

    a, b = math.radians(58), math.radians(59 + 1 / 3)
    n = math.log(m(a) / m(b)) / math.log(t(a) / t(b))
    scale = 6378137 * m(a) / (n * t(a) ** n)
    origin = scale * t(math.radians(57.51755393055556)) ** n

    def project(lon, lat):
        r = scale * t(math.radians(lat)) ** n
        theta = n * math.radians(lon - 24)
        return 500000 + r * math.sin(theta), 6375000 + origin - r * math.cos(theta)

    return project


project = _lambert()


class CountyMask:
    """Index edges by 100 m northing bands. Even-odd crossings include islands and omit holes."""

    def __init__(self):
        self.bands = defaultdict(list)

    def ring(self, code, points):
        for (x1, y1), (x2, y2) in pairwise(points):
            if y1 == y2:
                continue
            edge = code, x1, y1, x2, y2
            for band in range(int(min(y1, y2) // 100), int(max(y1, y2) // 100) + 1):
                self.bands[band].append(edge)

    def county(self, lon, lat):
        x, y = project(lon, lat)
        inside = set()
        for code, x1, y1, x2, y2 in self.bands.get(int(y // 100), ()):
            if (y1 > y) != (y2 > y) and x < x1 + (y - y1) * (x2 - x1) / (y2 - y1):
                inside.symmetric_difference_update((code,))
        return min(inside, default=None)


def read_counties(path):
    """Read only the pinned Polygon SHP and its matching MNIMI/MKOOD/EKSPORT DBF layout."""
    with zipfile.ZipFile(path) as z:
        shp = memoryview(z.read('maakond.shp'))
        dbf = z.read('maakond.dbf')
        if b'["EPSG",3301]' not in z.read('maakond.prj'):
            raise ValueError('Expected L-EST97 county polygons')
    count, start, width = struct.unpack_from('<IHH', dbf, 4)
    if width != 113 or count != len(CODES):
        raise ValueError('Unexpected county DBF layout')
    mask = CountyMask()
    seen = set()
    pos = 100
    for i in range(count):
        row = dbf[start + i * width:start + (i + 1) * width]
        code = row[103:105].decode('ascii')
        if row[:1] != b' ' or row[101:103] != b'00' or row[105:] != b'20261101' or code not in CODES or code in seen:
            raise ValueError('Invalid county code or export date')
        seen.add(code)
        number, words = struct.unpack_from('>2i', shp, pos)
        pos += 8
        shape = struct.unpack_from('<i', shp, pos)[0]
        parts, points = struct.unpack_from('<ii', shp, pos + 36)
        if number != i + 1 or shape != 5 or parts < 1 or words * 2 != 44 + 4 * parts + 16 * points:
            raise ValueError('Unexpected county polygon record')
        offsets = struct.unpack_from(f'<{parts}i', shp, pos + 44) + (points,)
        base = pos + 44 + 4 * parts
        for first, last in pairwise(offsets):
            ring = shp[base + 16 * first:base + 16 * last]
            if len(ring) < 64 or ring[:16] != ring[-16:]:
                raise ValueError('Invalid county ring')
            mask.ring(code, struct.iter_unpack('<dd', ring))
        pos += words * 2
    if pos != len(shp):
        raise ValueError('Unmatched county shapes')
    return mask


def extract(pbf):
    from tools import build_places_region as region

    class Estonia(region.Extract):
        def add_place(self, tags, name, lat, lon):
            if not super().add_place(tags, name, lat, lon):
                return False
            # Keep the shared reader's first translation and also the attested local aliases.
            row = self.places[-1]
            names = [name, region.local_name(tags)]
            for key in ('name:ru', 'name:sv', 'name:vro', 'name:fiu-vro'):
                value = tags.get(key)
                if value and value not in names:
                    names.append(value)
            detail = ' · '.join([*names[2:], row[2]])
            self.places[-1] = (name, row[1], detail, *row[3:])
            return True

    reader = Estonia('Estonia', None)
    reader.apply_file(str(pbf), locations=True)
    return reader


def clip(reader, mask):
    """Audit unique points, counting each once even in overlapping county rectangles."""
    counties = {'EE-' + code: {'places': 0, 'poi': 0} for code in CODES}
    checks = {}
    audit = {'counties': counties, 'checks': checks}
    for key, rows in (('places', reader.places), ('poi', reader.pois)):
        kept = []
        seen = set()
        excluded = Counter()
        for row in sorted(rows):
            if key == 'places':
                name, kind, _, lat, lon, _, _ = row
            else:
                kind, name, lon, lat = row
            identity = name, kind, lat, lon
            if identity in seen:
                continue
            seen.add(identity)
            code = mask.county(lon, lat)
            if not code:
                excluded[kind] += 1
                continue
            kept.append(row)
            counties['EE-' + code][key] += 1
            if key == 'places' and CHECKS.get(name) == (kind, code):
                checks[name] = dict(kind=kind, county='EE-' + code, lon=lon, lat=lat)
        audit[key] = dict(candidates=len(rows), duplicates=len(rows) - len(seen), stored=len(kept),
                          outside_counties=sum(excluded.values()), excluded_by_kind=dict(excluded))
        rows[:] = kept
    missing = sorted(CHECKS.keys() - checks.keys())
    if missing or any(not all(counts.values()) for counts in counties.values()):
        raise ValueError(f'Incomplete county or island coverage. Missing checks: {missing}')
    return audit


TITLE = 'Estonia (Eesti) - places and help points pilot'
CREDIT = f"{PBF['credit']} (ODbL 1.0) · {COUNTIES['credit']} (MaRu-MTP)"
DATABASES = ('derived/geo/places.sqlite', 'derived/geo/national.sqlite')
MEMBERS = (*DATABASES, 'map-set.json')
ARCHIVE = 'Lastbook-Pilot-EE.zip'
PREVIEW = 'data/library-data/catalog.json'
NOTES = [
    'POI-only national.sqlite. No base geometry, terrain, addresses, AED layer or publication.',
    'County land polygons exclude points outside Estonia, including possible Latvia, Russia and Finland '
    'overlap, and can omit offshore points or centroids. Exclusions do not establish jurisdiction.',
    'OSM amenity=shelter and huts are not official Rescue Board public shelters. The Board listed 329 '
    'points versus 299 older AKS records. Neither list is included. No availability guarantee.',
    'ADS had 347,956 short addresses without an ASCII digit, including named properties such as farms. '
    'AKS register attributes and reference coordinates are CC0. External geometry may have other terms.',
    'MaRu-MTP applies to the county mask. ETAK and elevation have separate MaRu 2025 terms. '
    'CC BY 4.0 is a possible EU high-value dataset licence, not a blanket MaRu licence.',
]


def databases(data, reader):
    from tools.build_map import MAP_SCHEMA
    from tools.build_places_region import open_dbs, unique

    geo = data / 'derived/geo'
    if any(geo.iterdir()):
        raise ValueError('Expected an empty pilot staging directory')
    places, national = open_dbs(geo, False, 'Estonia')
    with closing(places), closing(national):
        places.executemany('INSERT INTO place(name,kind,detail,lat,lon,rank,source) VALUES (?,?,?,?,?,?,?)',
                           reader.places)
        places.execute("INSERT INTO place_fts(place_fts) VALUES ('rebuild')")
        places.execute("INSERT INTO place_fts(place_fts,rank) VALUES ('integrity-check',1)")
        # server.places ranks exact matches using feat_idx JOIN feat even in a POI-only
        # preview. Initialize the standard empty map before loading any points. MAP_SCHEMA
        # recreates poi, so restore the region builder's uniqueness constraint too.
        national.executescript(MAP_SCHEMA)
        unique(national, 'poi', 'cls,name,lon,lat')
        national.executemany('INSERT INTO poi(cls,name,lon,lat) VALUES (?,?,?,?)', reader.pois)
        for db in (places, national):
            db.executemany('INSERT OR REPLACE INTO build_meta VALUES (?,?)',
                           [('builder', 'build_pilot_ee'), ('credit', CREDIT), ('odbl', PBF['terms']),
                            ('county_terms', COUNTIES['terms']), ('data_as_of', PBF['date'])])
            db.commit()


def receipt(data, audit):
    sizes = {rel: (data / rel).stat().st_size for rel in DATABASES}
    return dict(name='EE', country='EE', title=TITLE, credit=CREDIT, data_as_of=PBF['date'][:10],
                bounds=BOUNDS, sources={'osm': PBF, 'counties': COUNTIES}, coverage=audit, notes=NOTES,
                files=sizes, bytes=sum(sizes.values()), sha256={rel: sha256(data / rel) for rel in DATABASES})


def write_json(path, value):
    with path.open('x', encoding='utf-8', newline='\n') as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2, sort_keys=True)
        stream.write('\n')


def pack(stage):
    # Spain's pack_map writes a Spain-specific receipt. Keep the same deterministic member
    # layout here and use Setup's map validators without registering a published map.
    with zipfile.ZipFile(stage / ARCHIVE, 'x') as z:
        for rel in MEMBERS:
            item = zipfile.ZipInfo(rel, (2026, 12, 27, 0, 0, 0))
            z.writestr(item, (stage / 'data' / rel).read_bytes(), compress_type=zipfile.ZIP_DEFLATED)


def entry(stage):
    archive = stage / ARCHIVE
    return dict(id='eu-ee', title=TITLE, available=False, kind='region',
                installed_bytes=sum((stage / 'data' / rel).stat().st_size for rel in MEMBERS),
                files=[dict(name=ARCHIVE, kind='zip', size=archive.stat().st_size, sha256=sha256(archive))])


FILES = {ARCHIVE, 'pilot.json', PREVIEW, *('data/' + rel for rel in MEMBERS)}
DIRS = {'data', 'data/library-data', 'data/derived', 'data/derived/geo'}


def check_type(path, directory):
    info = path.lstat()
    if (getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
            or not (stat.S_ISDIR if directory else stat.S_ISREG)(info.st_mode)):
        raise ValueError(f'Link or unexpected file type in pilot: {path}')


def check_layout(folder, *, partial=False):
    """Never adopt a real library, a link (including a Windows junction), or a special file."""
    def fail(error):
        raise error

    check_type(folder, True)
    found = set()
    for root, dirs, files in os.walk(folder, followlinks=False, onerror=fail):
        for names, allowed in ((dirs, DIRS), (files, FILES)):
            for name in names:
                path = Path(root) / name
                rel = path.relative_to(folder).as_posix()
                if rel not in allowed:
                    raise ValueError(f'Unexpected pilot content: {rel}')
                check_type(path, allowed is DIRS)
                found.add(rel)
    if not partial and found != FILES | DIRS:
        raise ValueError('Incomplete pilot directory. Inspect it before rebuilding.')
    if PREVIEW in found and (folder / PREVIEW).read_bytes() != b'[]\n':
        raise ValueError('Modified preview library. Preserve it and use another output directory.')


def validate(folder, audit=None):
    check_layout(folder)
    data = folder / 'data'
    info = install.check_map(data)
    if audit is None:
        audit = info['coverage']
    if info != receipt(data, audit):
        raise ValueError('Pilot receipt, source metadata or database digest mismatch')
    for rel, key, table in zip(DATABASES, ('places', 'poi'), ('place', 'poi')):
        with closing(sqlite3.connect((data / rel).resolve().as_uri() + '?mode=ro', uri=True)) as db:
            count = db.execute(f'SELECT count(*) FROM {table}').fetchone()[0]
            meta = dict(db.execute('SELECT key,value FROM build_meta'))
            if (db.execute('PRAGMA integrity_check').fetchall() != [('ok',)]
                    or not count or count != audit[key]['stored'] or meta.get('builder') != 'build_pilot_ee'):
                raise ValueError(f'Invalid pilot database: {rel}')
            if table == 'place' and not db.execute("SELECT 1 FROM place_fts WHERE place_fts MATCH 'Tallinn'").fetchone():
                raise ValueError('Missing Tallinn in place_fts')
            # The first pilot predates the empty ranking tables and can still be upgraded.
            if table == 'poi' and 'features' in audit:
                counts = db.execute('SELECT (SELECT count(*) FROM feat), (SELECT count(*) FROM feat_idx)').fetchone()
                if counts != (0, 0) or audit['features'] != 0:
                    raise ValueError('The pilot must contain no map features')
    record = entry(folder)
    if json.loads((folder / 'pilot.json').read_bytes()) != record:
        raise ValueError('Local ZIP entry mismatch')
    archive = folder / ARCHIVE
    size = record['installed_bytes']
    if install.check_zip(archive, size, install.map_member)[1] != size:
        raise ValueError('Wrong unpacked size')
    with zipfile.ZipFile(archive) as z:
        if z.namelist() != list(MEMBERS) or any(z.read(rel) != (data / rel).read_bytes() for rel in MEMBERS):
            raise ValueError('Wrong ZIP members or contents')
    return record


def snapshot(folder):
    if not os.path.lexists(folder):
        return None
    check_layout(folder)
    return {rel: sha256(folder / rel) for rel in FILES}


def warn(message):
    print(message.encode('ascii', 'backslashreplace').decode('ascii'), file=sys.stderr)


def build(pbf, counties, out):
    out.mkdir(parents=True, exist_ok=True)
    check_type(out, True)
    live, stage, old = (out / name for name in ('build', 'build.new', 'build.old'))
    if os.path.lexists(old):
        if not os.path.lexists(live):
            raise ValueError('Inspect and restore build.old/ to build/ before retrying. It may be the only copy.')
        raise ValueError('Inspect build.old/ and remove it only after verifying the live build/.')
    if os.path.lexists(stage):
        raise ValueError('Inspect the existing build.new/ before retrying.')
    previous = snapshot(live)
    if previous is not None:
        validate(live)
    verify(pbf, PBF)
    verify(counties, COUNTIES)
    reader = extract(pbf)
    audit = clip(reader, read_counties(counties))
    audit['features'] = 0
    # Claim an empty directory only after the long read. Never reuse an interrupted stage.
    stage.mkdir()
    try:
        data = stage / 'data'
        data.mkdir()
        (data / 'derived').mkdir()
        (data / 'derived/geo').mkdir()
        databases(data, reader)
        write_json(data / 'map-set.json', receipt(data, audit))
        (stage / PREVIEW).parent.mkdir()
        write_json(stage / PREVIEW, [])
        pack(stage)
        write_json(stage / 'pilot.json', entry(stage))
        record = validate(stage, audit)
        if os.path.lexists(old) or snapshot(live) != previous:
            raise ValueError('The previous build changed during the build. Inspect it before retrying.')
        if previous is not None:
            live.rename(old)
        try:
            stage.rename(live)
        except BaseException:
            if previous is not None:
                old.rename(live)
            raise
    except FileExistsError:
        # Another writer supplied a path in our fresh stage. Leave everything for inspection.
        raise
    except BaseException:
        try:
            check_layout(stage, partial=True)
            shutil.rmtree(stage)
        except (OSError, ValueError) as error:
            warn(f'Warning: inspect build.new/ before retrying: {error}')
        raise

    # Publication succeeded. A locked backup must never trigger rollback of the new pilot.
    result = dict(places=audit['places'], poi=audit['poi'], archive=record['files'][0],
                  retained_old=False, cleanup_error=None)
    if previous is not None:
        try:
            if snapshot(old) != previous:
                raise ValueError('Backup changed during publication')
            shutil.rmtree(old)
        except (OSError, ValueError) as error:
            result.update(retained_old=True, cleanup_error=str(error))
            warn(f'Warning: new build/ is live. Inspect retained build.old/ before retrying: {error}')
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ('pbf', 'counties', 'out'):
        parser.add_argument('--' + option, type=Path, required=True)
    args = parser.parse_args()
    try:
        result = build(args.pbf, args.counties, args.out)
    except (OSError, ValueError, RuntimeError, ImportError, sqlite3.Error, zipfile.BadZipFile,
            KeyError, struct.error, install.Refused) as error:
        warn(f'Estonia pilot refused: {error}')
        return 1
    print(json.dumps(result, ensure_ascii=True, sort_keys=True))
    return 0


if __name__ == '__main__':
    sys.exit(main())
