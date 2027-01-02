"""Build and package the offline map files shared by regional GeoPackage builds."""
import hashlib
import json
import shutil
import sqlite3
import struct
import zipfile
from contextlib import closing
from datetime import date
from pathlib import Path

from engine.setup import install
from tools import build_map

GEO = Path('derived/geo')
OSM = 'OpenStreetMap'
PLACE_SCHEMA = """CREATE TABLE place(id INTEGER PRIMARY KEY, name TEXT, kind TEXT, detail TEXT, lat REAL, lon REAL, rank INTEGER, source TEXT);
  CREATE VIRTUAL TABLE place_fts USING fts5(name, detail, content='place', content_rowid='id', tokenize='unicode61');"""


def sha256(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def build_places(national, dest, title):
    with closing(sqlite3.connect(dest)) as db, db:
        db.executescript(PLACE_SCHEMA)
        add = 'INSERT INTO place(name,kind,detail,lat,lon,rank,source) VALUES (?,?,?,?,?,?,?)'
        for cls, name, geom in national.execute("SELECT cls,name,geom FROM feat WHERE layer='place' AND name<>''"):
            _, _, x, y = struct.unpack_from('<iiii', geom)
            db.execute(add, (name, cls.replace('_', ' '), title, y / build_map.Q, x / build_map.Q, 1, OSM))
        for cls, name, lon, lat in national.execute("SELECT cls,name,lon,lat FROM poi WHERE name<>''"):
            db.execute(add, (name, cls.replace('_', ' '), title, lat, lon, 4, OSM))
        db.execute("INSERT INTO place_fts(place_fts) VALUES ('rebuild')")


def region_databases(gpkg, geo, title, metadata):
    national_path = geo / 'national.sqlite'
    with closing(sqlite3.connect(gpkg.as_uri() + '?mode=ro', uri=True)) as source, \
            closing(sqlite3.connect(national_path)) as national:
        features = build_map.build(source, national, metadata)
        layers = {row[0] for row in national.execute('SELECT DISTINCT layer FROM feat')}
        if not {'road', 'bldg', 'place'} <= layers or not national.execute('SELECT 1 FROM poi LIMIT 1').fetchone():
            raise ValueError(f'{title}: the extract lacks roads, buildings, places or help points.')
        build_places(national, geo / 'places.sqlite', title)
    finish_databases(geo, metadata, features)


def finish_databases(geo, metadata, features):
    with closing(sqlite3.connect(geo / 'map.sqlite')) as empty, empty:
        # Tiles require both the base schema and the national layer used for regional features.
        empty.executescript(build_map.MAP_SCHEMA)
        empty.executemany('INSERT INTO meta VALUES (?,?)', metadata.items())
    (geo / 'national-status.json').write_text(json.dumps({'state': 'complete', 'stage': 'ready', 'features': features}),
                                              encoding='utf-8')
    (geo / 'socal-cells.json').write_text('[]', encoding='utf-8')


def pack_map(work, code, title, bounds, includes, *, country, data_as_of, credit, kind='region'):
    data = work / code
    files = {p.relative_to(data).as_posix(): p.stat().st_size for p in sorted((data / GEO).iterdir())}
    info = {'name': code, 'title': title, 'country': country, 'bounds': bounds,
            'credit': credit, 'data_as_of': data_as_of,
            'files': files, 'bytes': sum(files.values())}
    receipt = data / 'map-set.json'
    receipt.write_text(json.dumps(info, ensure_ascii=False) + '\n', encoding='utf-8')
    install.check_map(data)
    total = info['bytes'] + receipt.stat().st_size
    archive = work / f'Lastbook-Map-{code}.zip'
    timestamp = date.fromisoformat(data_as_of).timetuple()[:6]
    with zipfile.ZipFile(archive, 'w') as z:
        for rel in (*files, 'map-set.json'):
            item = zipfile.ZipInfo(rel, timestamp)
            item.compress_type = zipfile.ZIP_DEFLATED
            with (data / rel).open('rb') as src, z.open(item, 'w', force_zip64=True) as dst:
                shutil.copyfileobj(src, dst, 1024 * 1024)
    if install.check_zip(archive, total, install.map_member)[1] != total:
        raise ValueError(f'{archive.name} unpacked size disagrees with the catalog.')
    file = {'name': archive.name, 'size': archive.stat().st_size, 'sha256': sha256(archive), 'kind': 'zip'}
    print(f'{file["name"]}: {file["size"]:,} bytes', flush=True)
    return {'id': code, 'title': title, 'kind': kind, 'available': True, 'installed_bytes': total,
            'includes': includes, 'files': [file]}
