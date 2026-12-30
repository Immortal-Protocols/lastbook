"""Offline reference for docs/CIVIC-OVERLAYS.md. Only the fixtures supply data."""
from contextlib import closing
from datetime import date
import json
from pathlib import Path
import re
import sqlite3
from urllib.parse import urlsplit


VERSION = 1
ROLES = ('immediate_evacuation', 'temporary_shelter', 'hardened_shelter',
         'info_help_point', 'emergency_department', 'emergency_potable_water')
ACTIVATIONS = ('permanent_structure', 'event_activated', 'unknown')
HAZARD_STATES = ('designated', 'unknown', 'unspecified')
SOURCE_COLUMNS = ('source_id', 'publisher', 'title', 'licence_name', 'licence_url', 'attribution',
                  'source_version', 'as_of', 'retrieved_on', 'mandatory_caution', 'excluded_count')
DESIGNATION_COLUMNS = ('source_id', 'upstream_id', 'facility_key', 'name', 'lon', 'lat', 'role',
                       'activation', 'access_caveat', 'accessibility', 'publisher_warning',
                       'hazards_json', 'extra_json')

SCHEMA = f"""
PRAGMA user_version = {VERSION};
CREATE TABLE source(
    source_id TEXT PRIMARY KEY NOT NULL, publisher TEXT NOT NULL, title TEXT NOT NULL,
    licence_name TEXT NOT NULL, licence_url TEXT NOT NULL, attribution TEXT NOT NULL,
    source_version TEXT NOT NULL, as_of TEXT NOT NULL, retrieved_on TEXT NOT NULL,
    mandatory_caution TEXT NOT NULL, excluded_count INTEGER NOT NULL CHECK(excluded_count >= 0)
);
CREATE TABLE designation(
    source_id TEXT NOT NULL REFERENCES source(source_id), upstream_id TEXT NOT NULL,
    facility_key TEXT, name TEXT NOT NULL, lon REAL NOT NULL, lat REAL NOT NULL,
    role TEXT NOT NULL, activation TEXT NOT NULL, access_caveat TEXT NOT NULL,
    accessibility TEXT, publisher_warning TEXT, hazards_json TEXT NOT NULL, extra_json TEXT NOT NULL,
    PRIMARY KEY(source_id, upstream_id)
) WITHOUT ROWID;
"""


def _path(geo, source_id):
    if not isinstance(source_id, str) or not re.fullmatch(r'[a-z0-9]+(?:-[a-z0-9]+)*', source_id):
        raise ValueError('invalid source_id')
    path = Path(geo).resolve() / 'civic' / (source_id + '.sqlite')
    if path.resolve() != path:
        raise ValueError('overlay path must stay inside civic')
    return path


def _require_text(record, *fields):
    for field in fields:
        value = record.get(field)
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f'missing or empty {field}')


def _check_source(source):
    _require_text(source, 'source_id', 'publisher', 'title', 'licence_name', 'licence_url',
                  'attribution', 'source_version', 'as_of', 'retrieved_on', 'mandatory_caution')
    url = urlsplit(source['licence_url'])
    if url.scheme not in ('http', 'https') or not url.hostname or re.search(r'\s', source['licence_url']):
        raise ValueError('invalid licence_url')
    for field in ('as_of', 'retrieved_on'):
        if date.fromisoformat(source[field]).isoformat() != source[field]:
            raise ValueError(f'invalid {field}')
    if source['as_of'] > source['retrieved_on']:
        raise ValueError('source date after retrieval')


def _check_designation(row):
    _require_text(row, 'upstream_id', 'name', 'access_caveat')
    for field in ('facility_key', 'accessibility', 'publisher_warning'):
        if row.get(field) is not None:
            _require_text(row, field)
    if row.get('role') not in ROLES or row.get('activation') not in ACTIVATIONS:
        raise ValueError('invalid role or activation')
    for field, limit in (('lon', 180), ('lat', 90)):
        value = row.get(field)
        if type(value) not in (int, float) or not -limit <= value <= limit:
            raise ValueError(f'invalid {field}')
    hazards = row.get('hazards')
    if not isinstance(hazards, dict) or not hazards:
        raise ValueError('expected explicit hazard states')
    for key, state in hazards.items():
        if not isinstance(key, str) or not key.strip() or state not in HAZARD_STATES:
            raise ValueError('invalid hazard or state')
    extra = row.get('extra', {})
    if not isinstance(extra, dict) or extra.keys() - {'floor', 'capacity'}:
        raise ValueError('unrecognised extra field')
    if 'capacity' in extra and (type(extra['capacity']) is not int or extra['capacity'] < 0):
        raise ValueError('invalid nominal capacity')
    if 'floor' in extra:
        _require_text(extra, 'floor')


def build_overlay(geo, source, records):
    """Write a new snapshot only. Return a receipt, counting exclusions before insertion."""
    _check_source(source)
    source_id = source['source_id']
    path = _path(geo, source_id)
    active = []
    excluded = 0
    for row in records:
        if row.get('lifecycle') != 'active' or row.get('live_only') is not False:
            excluded += 1
            continue
        if row.get('source_id', source_id) != source_id:
            raise ValueError('foreign designation')
        _check_designation(row)
        active.append(row)

    path.parent.mkdir(parents=True, exist_ok=True)
    path.touch(exist_ok=False)
    try:
        with closing(sqlite3.connect(path)) as db:
            db.execute('PRAGMA foreign_keys = ON')
            db.executescript(SCHEMA)
            db.execute('''INSERT INTO source VALUES (
                :source_id, :publisher, :title, :licence_name, :licence_url, :attribution,
                :source_version, :as_of, :retrieved_on, :mandatory_caution, :excluded_count)''',
                       dict(source, excluded_count=excluded))
            for row in sorted(active, key=lambda r: r['upstream_id']):
                db.execute('INSERT INTO designation VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)', (
                    source_id, row['upstream_id'], row.get('facility_key'), row['name'],
                    row['lon'], row['lat'], row['role'], row['activation'], row['access_caveat'],
                    row.get('accessibility'), row.get('publisher_warning'),
                    json.dumps(row['hazards'], sort_keys=True), json.dumps(row.get('extra', {}), sort_keys=True)))
            db.commit()
        read_overlay(geo, source_id)
    except Exception:
        path.unlink()
        raise
    return {'source_id': source_id, 'included': len(active), 'excluded': excluded}


def _check_table_schema(db, table, expected_columns, expected_pk):
    kind = db.execute("SELECT type FROM sqlite_master WHERE name = ?", (table,)).fetchone()
    if kind != ('table',):
        raise ValueError(f'missing {table} table')
    info = db.execute(f'PRAGMA table_info({table})').fetchall()
    columns = tuple(row[1] for row in info)
    if set(columns) != set(expected_columns) or len(columns) != len(expected_columns):
        raise ValueError(f'unexpected {table} columns')
    pk = tuple(row[1] for row in sorted((row for row in info if row[5] > 0), key=lambda row: row[5]))
    if pk != expected_pk:
        raise ValueError(f'invalid {table} primary key')


def _combine_row(source, row):
    overlap = source.keys() & row.keys()
    if overlap != {'source_id'} or source['source_id'] != row['source_id']:
        raise ValueError('source metadata overlaps designation fields')
    return {**source, **row}


def read_overlay(geo, source_id):
    """Validate a whole snapshot read-only before returning any designations."""
    path = _path(geo, source_id)
    with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)) as db:
        if db.execute('PRAGMA user_version').fetchone() != (VERSION,):
            raise ValueError('unsupported overlay version')
        if db.execute('PRAGMA integrity_check').fetchall() != [('ok',)]:
            raise ValueError('overlay integrity check failed')
        _check_table_schema(db, 'source', SOURCE_COLUMNS, ('source_id',))
        _check_table_schema(db, 'designation', DESIGNATION_COLUMNS, ('source_id', 'upstream_id'))
        db.row_factory = sqlite3.Row
        sources = list(db.execute('SELECT * FROM source'))
        if len(sources) != 1 or sources[0]['source_id'] != source_id:
            raise ValueError('expected one source matching the filename')
        source = {col: sources[0][col] for col in SOURCE_COLUMNS}
        _check_source(source)
        if type(source['excluded_count']) is not int or source['excluded_count'] < 0:
            raise ValueError('invalid exclusion count')
        results = []
        seen_ids = set()
        for record in db.execute('SELECT * FROM designation ORDER BY upstream_id'):
            row = {col: record[col] for col in DESIGNATION_COLUMNS}
            if row.get('source_id') != source_id:
                raise ValueError('foreign designation')
            row['hazards'] = json.loads(row.pop('hazards_json'))
            row['extra'] = json.loads(row.pop('extra_json'))
            _check_designation(row)
            key = (row['source_id'], row['upstream_id'])
            if key in seen_ids:
                raise ValueError('duplicate designation key')
            seen_ids.add(key)
            if results and row['hazards'].keys() != results[0]['hazards'].keys():
                raise ValueError('missing hazard state within source')
            results.append(_combine_row(source, row))
        return results


def query_overlays(geo):
    """Read each source separately. Keep every upstream identity, even at the same point."""
    return [row for path in sorted((Path(geo) / 'civic').glob('*.sqlite'))
            for row in read_overlay(geo, path.stem)]


def remove_overlay(geo, source_id):
    """Refuse foreign files. Close the validated snapshot before unlinking it."""
    read_overlay(geo, source_id)
    _path(geo, source_id).unlink()


def synthetic_sources():
    """Two invented registers. Upstream ID 01 deliberately occurs in both."""
    def source(key):
        return dict(source_id='source-' + key, publisher='Imaginary Bureau ' + key,
                    title='Practice register ' + key, licence_name='Example licence ' + key,
                    licence_url='https://example.invalid/' + key, attribution='Credit Bureau ' + key,
                    source_version='demo-1', as_of='2026-01-01', retrieved_on='2026-01-02',
                    mandatory_caution=f'  Exercise {key}.\nNo live information.  ')

    school = dict(lifecycle='active', live_only=False, name='Paper Moon School', facility_key='school-1',
                  lon=0.25, lat=-0.5, activation='event_activated')
    evacuation = dict(school, upstream_id='01', role='immediate_evacuation',
                      hazards={'flood': 'designated', 'tsunami': 'designated'},
                      access_caveat='Upper yard only', publisher_warning='  Yard only.\nNo beds.  ')
    shelter = dict(school, upstream_id='02', role='temporary_shelter',
                   hazards={'flood': 'unknown', 'tsunami': 'unspecified'},
                   access_caveat='Registered guests only', accessibility='Step-free side door',
                   publisher_warning='Wait for activation.', extra={'floor': 'G', 'capacity': 40})
    inactive = [dict(evacuation, upstream_id=status, lifecycle=status)
                for status in ('closed', 'demolished', 'planned')]
    desk = dict(lifecycle='active', live_only=False, name='Origami Desk', upstream_id='01',
                lon=-0.25, lat=0.5, role='info_help_point', activation='unknown',
                access_caveat='Eligibility unknown', hazards={'flood': 'unspecified'})
    return [(source('a'), [evacuation, shelter, *inactive]), (source('b'), [desk])]


def build_fixture(geo):
    """Create just the two disposable civic files under a temporary geo directory."""
    return [build_overlay(geo, source, rows) for source, rows in synthetic_sources()]
