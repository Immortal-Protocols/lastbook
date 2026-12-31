"""Import the official LGLN GeoNam gazetteer into Lastbook's offline place schema."""
import argparse
import csv
import hashlib
import io
import json
import math
import sqlite3
import zipfile
from collections import Counter
from contextlib import closing
from pathlib import Path

SOURCE = 'LGLN (year of acquisition: {year}), GeoNam (ATKIS), CC BY 4.0'
URL = 'https://lgln-geodaten.niedersachsen.de/startseite/verwaltungen_und_fachkundige/produkte/ortsverzeichnis/ortsverzeichnis-niedersachsen-atkis-144316.html'
LICENCE = 'https://creativecommons.org/licenses/by/4.0/'
FIELDS = ('Ortsname', 'Art', 'xutm32n', 'yutm32n', 'Schluessel', 'Land', 'Regierungsbezirk',
          'Kreisfreie_Stadt', 'Kreis', 'Samtgemeinde', 'Gemeinde', 'Mitgliedsgemeinde', '')


def coordinates(x, y):
    """Inverse ETRS89 / UTM 32N (GRS80); GeoNam prefixes easting with zone 32."""
    if 32000000 <= x < 33000000:
        x -= 32000000
    if not (100000 <= x <= 900000 and 0 <= y <= 10000000):
        raise ValueError('Invalid UTM coordinate')
    a, f, k = 6378137.0, 1 / 298.257222101, .9996
    e = f * (2 - f)
    ep = e / (1 - e)
    e1 = (1 - math.sqrt(1 - e)) / (1 + math.sqrt(1 - e))
    mu = y / (k * a * (1 - e / 4 - 3 * e**2 / 64 - 5 * e**3 / 256))
    p = (mu + (3 * e1 / 2 - 27 * e1**3 / 32) * math.sin(2 * mu)
         + (21 * e1**2 / 16 - 55 * e1**4 / 32) * math.sin(4 * mu)
         + 151 * e1**3 / 96 * math.sin(6 * mu) + 1097 * e1**4 / 512 * math.sin(8 * mu))
    s, c = math.sin(p), math.cos(p)
    t, q = math.tan(p)**2, ep * c*c
    n = a / math.sqrt(1 - e*s*s)
    r = a * (1 - e) / (1 - e*s*s)**1.5
    d = (x - 500000) / (n*k)
    lat = p - n * math.tan(p) / r * (d*d/2 - (5+3*t+10*q-4*q*q-9*ep)*d**4/24
                                      + (61+90*t+298*q+45*t*t-252*ep-3*q*q)*d**6/720)
    lon = (d - (1+2*t+q)*d**3/6 + (5-2*q+28*t-3*q*q+8*ep+24*t*t)*d**5/120) / c
    lon, lat = 9 + math.degrees(lon), math.degrees(lat)
    if not (6.48 <= lon <= 11.75 and 51.14 <= lat <= 54.05):
        raise ValueError('GeoNam coordinate outside DE-NI padded box')
    return lon, lat


def read_places(archive, acquisition_year):
    """Keep every Niedersachsen record, preserving administrative distinctions and historic labels."""
    stats = Counter()
    districts = Counter()
    records = []
    with zipfile.ZipFile(archive) as z:
        if z.namelist().count('GeoNam.txt') != 1:
            raise ValueError('Expected one GeoNam.txt')
        raw = z.read('GeoNam.txt')
        timestamp = z.getinfo('GeoNam.txt').date_time
    reader = csv.reader(io.StringIO(raw.decode('cp1252')), delimiter=';')
    if tuple(next(reader)) != FIELDS:
        raise ValueError('Unexpected GeoNam header')
    for number, row in enumerate(reader, 2):
        if tuple(row) == FIELDS:
            stats['repeated_headers'] += 1
            continue
        if len(row) != len(FIELDS) or row[-1]:
            raise ValueError(f'Invalid GeoNam row {number}')
        name, kind, x, y, key, land, _, city, district, assoc, town, member, _ = row
        if len(key) != 8 or not key.isascii() or not key.isdigit() or not name or not kind:
            raise ValueError(f'Invalid GeoNam record {number}')
        if key.startswith('04') and land == 'Bundesland Freie Hansestadt Bremen':
            stats['bremen_excluded'] += 1
            continue
        if not key.startswith('03') or land != 'Bundesland Niedersachsen' or not (city or district):
            raise ValueError(f'Unexpected administrative key at row {number}')
        lon, lat = coordinates(int(x), int(y))
        detail = ' · '.join(v for v in (kind, member, town, assoc, city or district, 'Niedersachsen', f'AGS {key}') if v)
        if kind == 'Volkstümlicher Siedlungsname':
            detail += ' · historical or vernacular name; current settlement not confirmed'
        records.append((name, kind, detail, lat, lon, 2, SOURCE.format(year=acquisition_year)))
        districts[key[:5]] += 1
        stats['imported'] += 1
    if len(districts) != 45 or not districts['03241'] or not districts['03159']:
        raise ValueError('GeoNam does not cover all 45 Niedersachsen district keys')
    report = {'counts': dict(stats), 'district_counts': dict(sorted(districts.items())),
              'source': SOURCE.format(year=acquisition_year), 'url': URL, 'licence': LICENCE,
              'archive_sha256': hashlib.sha256(Path(archive).read_bytes()).hexdigest(),
              'file_sha256': hashlib.sha256(raw).hexdigest(), 'zip_member_timestamp': list(timestamp),
              'note': 'Coordinates transformed to WGS84; archive timestamp is not a verified data date.'}
    return records, report


def append_places(db, records):
    db.executemany('INSERT INTO place(name,kind,detail,lat,lon,rank,source) VALUES (?,?,?,?,?,?,?)', records)
    db.execute("INSERT INTO place_fts(place_fts) VALUES ('rebuild')")
    db.execute("INSERT INTO place_fts(place_fts,rank) VALUES ('integrity-check',1)")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive', type=Path)
    parser.add_argument('output', type=Path, help='new places.sqlite file')
    parser.add_argument('--acquisition-year', type=int, required=True)
    args = parser.parse_args()
    records, report = read_places(args.archive, args.acquisition_year)
    with args.output.open('xb'):
        pass
    try:
        with closing(sqlite3.connect(args.output)) as db:
            db.executescript('''CREATE TABLE place(id INTEGER PRIMARY KEY, name TEXT, kind TEXT, detail TEXT,
              lat REAL, lon REAL, rank INTEGER, source TEXT);
              CREATE VIRTUAL TABLE place_fts USING fts5(name, detail, content='place', content_rowid='id', tokenize='unicode61');''')
            append_places(db, records)
            if db.execute('SELECT count(*) FROM place').fetchone()[0] != len(records):
                raise ValueError('GeoNam row count mismatch')
            if db.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
                raise ValueError('GeoNam SQLite integrity check failed')
            db.commit()
    except Exception:
        args.output.unlink(missing_ok=True)
        raise
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
