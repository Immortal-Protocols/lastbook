#!/usr/bin/env python3
"""Build an offline Niedersachsen (DE-NI) street map from a local Geofabrik GeoPackage ZIP.

Download niedersachsen-YYMMDD-free.gpkg.zip (or niedersachsen-latest-free.gpkg.zip)
from https://download.geofabrik.de/europe/germany/niedersachsen.html.
Then run:

  python3 tools/build_region_de_ni.py /path/to/niedersachsen-latest-free.gpkg.zip

The extract includes Bremen. No district is filtered out. This builds the map and
place finder, not a house-number index or a Setup download.
The build itself is offline and requires only the Python standard library.
"""
import argparse
import hashlib
import json
import re
import shutil
import sqlite3
import tempfile
import time
import zipfile
from contextlib import closing
from pathlib import Path

try:
    from . import build_map, de_ni_places
except ImportError:  # Running the script directly.
    import build_map
    import de_ni_places

ROOT = Path(__file__).resolve().parents[1]
REGION = 'DE-NI'
DEFAULT_OUTPUT = ROOT / 'derived' / 'regions' / REGION / 'data'
# Padded land box from docs/regions-de-proposed.json; the source includes Bremen.
BBOX = (6.48, 51.14, 11.75, 54.05)
SOURCE_URL = 'https://download.geofabrik.de/europe/germany/niedersachsen.html'
# City-centre boxes are smoke checks, not administrative district boundaries.
CHECK_AREAS = {'Hannover': (9.65, 52.32, 9.85, 52.45),
               'Göttingen': (9.87, 51.49, 10.02, 51.58)}


def sha256(path):
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1 << 22), b''):
            digest.update(chunk)
    return digest.hexdigest()


def check_roads(db, expected):
    roads = db.execute("SELECT count(*) FROM feat WHERE layer='road'").fetchone()[0]
    if not roads or roads != expected:
        raise ValueError(f'Road count mismatch: {roads} written, {expected} in source')
    indexed = db.execute("SELECT count(*) FROM feat JOIN feat_idx USING(id) WHERE layer='road'").fetchone()[0]
    if indexed != roads:
        raise ValueError(f'Only {indexed} of {roads} roads are spatially indexed')
    counts = {'roads': roads}
    for name, (west, south, east, north) in CHECK_AREAS.items():
        n = db.execute("""SELECT count(*) FROM feat_idx i JOIN feat f ON f.id=i.id
            WHERE f.layer='road' AND f.name IS NOT NULL AND f.name<>''
            AND i.maxx>=? AND i.minx<=? AND i.maxy>=? AND i.miny<=?""",
                       (west, east, south, north)).fetchone()[0]
        if not n:
            raise ValueError(f'No named roads near {name}')
        counts[name] = n
    return counts


def build(archive_path, output=DEFAULT_OUTPUT):
    archive_path, output = Path(archive_path), Path(output)
    if not re.fullmatch(r'niedersachsen-(?:latest|[0-9]{6})-free\.gpkg\.zip', archive_path.name):
        raise ValueError('Use the Niedersachsen Geofabrik GeoPackage ZIP')
    if output.exists():
        raise FileExistsError(f'{output} already exists; choose a new output directory')
    output.parent.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    # Stage beside the destination, never overwrite a working map or unpack in place.
    with tempfile.TemporaryDirectory(prefix='.de-ni-', dir=output.parent) as temp:
        work = Path(temp)
        data = work / 'data'
        geo = data / 'derived' / 'geo'
        geo.mkdir(parents=True)
        gpkg = work / 'osm.gpkg'
        with zipfile.ZipFile(archive_path) as archive:
            members = [name for name in archive.namelist() if name.endswith('.gpkg')]
            if len(members) != 1:
                raise ValueError('Expected exactly one GeoPackage in the extract')
            readme = archive.read('README').decode('utf-8', 'replace')
            date = re.search(r'data as of (\S+)', readme)
            with archive.open(members[0]) as src, gpkg.open('wb') as dst:
                shutil.copyfileobj(src, dst, 1 << 22)
        source = {'url': SOURCE_URL, 'name': archive_path.name,
                  'data_as_of': date.group(1) if date else None,
                  'licence': 'Open Database License 1.0 (ODbL)',
                  'attribution': '© OpenStreetMap contributors',
                  'bytes': archive_path.stat().st_size, 'sha256': sha256(archive_path)}
        meta = {'source': f"OpenStreetMap contributors, via Geofabrik {archive_path.name} (ODbL 1.0)",
                'data_as_of': source['data_as_of'] or '', 'region': REGION,
                'bounds': ','.join(map(str, BBOX)), 'built': time.strftime('%Y-%m-%dT%H:%M:%S')}
        with closing(sqlite3.connect(gpkg.resolve().as_uri() + '?mode=ro', uri=True)) as src:
            expected = src.execute('SELECT count(*) FROM gis_osm_roads_free').fetchone()[0]
            with closing(sqlite3.connect(geo / 'national.sqlite')) as db:
                build_map.build(src, db, meta)
                counts = check_roads(db, expected)
                counts['map_pois_by_class'] = de_ni_places.verify_map(src, db)
                if db.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
                    raise ValueError('Map database integrity check failed')
            counts['place_rows_by_layer'] = de_ni_places.build_places(src, geo / 'places.sqlite')
        # Same two-file map layout as DE-BE; map.sqlite carries display metadata.
        with closing(sqlite3.connect(geo / 'map.sqlite')) as db:
            db.executescript(build_map.MAP_SCHEMA)
            db.executemany('INSERT INTO meta VALUES (?,?)', meta.items())
            db.commit()
        files = {f.relative_to(data).as_posix(): f.stat().st_size for f in sorted(geo.glob('*.sqlite'))}
        (data / 'map-set.json').write_text(json.dumps({'name': REGION, 'files': files,
            'bytes': sum(files.values()), 'seconds': round(time.monotonic() - started)}, indent=2) + '\n', encoding='utf-8')
        outputs = {rel: {'bytes': size, 'sha256': sha256(data / rel)} for rel, size in files.items()}
        (data / 'build.json').write_text(json.dumps({'region': REGION, 'bbox': BBOX,
            'source': source, 'counts': counts, 'outputs': outputs,
            'note': 'Geofabrik Niedersachsen extract includes Bremen; No house-number index. Named road segments and POIs are searchable; POI areas use approximate centres and duplicate source features may remain.'},
            ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        data.rename(output)
    return counts


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('archive', type=Path, help='local Niedersachsen GeoPackage ZIP')
    parser.add_argument('--out', type=Path, default=DEFAULT_OUTPUT, help='new output directory')
    args = parser.parse_args()
    print(json.dumps(build(args.archive, args.out), ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
