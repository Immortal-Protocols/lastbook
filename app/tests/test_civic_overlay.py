"""Disposable, invented data only. Run with python -B -S -m unittest app.tests.test_civic_overlay."""
from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
import unittest

from tools import civic_overlay as civic


class CivicOverlayTests(unittest.TestCase):
    def setUp(self):
        root = self.enterContext(tempfile.TemporaryDirectory())
        self.geo = Path(root) / 'derived' / 'geo'
        self.geo.mkdir(parents=True)
        self.a = self.geo / 'civic' / 'source-a.sqlite'
        self.b = self.geo / 'civic' / 'source-b.sqlite'
        self.source, self.rows = civic.synthetic_sources()[0]

    def test_two_designations_at_one_facility(self):
        receipt = civic.build_overlay(self.geo, self.source, self.rows)
        self.assertEqual(receipt, {'source_id': 'source-a', 'included': 2, 'excluded': 3})
        with closing(sqlite3.connect(self.a)) as db:
            self.assertEqual(db.execute('PRAGMA user_version').fetchone(), (1,))
            self.assertEqual(db.execute('PRAGMA integrity_check').fetchall(), [('ok',)])
            self.assertEqual(db.execute('SELECT excluded_count FROM source').fetchone(), (3,))
            ids = db.execute('SELECT upstream_id FROM designation ORDER BY upstream_id').fetchall()
            self.assertEqual(ids, [('01',), ('02',)])  # No closed, demolished or planned rows on disk.
        yard, hall = civic.read_overlay(self.geo, 'source-a')
        for field in ('facility_key', 'name', 'lon', 'lat'):
            self.assertEqual(yard[field], hall[field])
        self.assertEqual(yard['facility_key'], 'school-1')
        self.assertEqual((yard['role'], hall['role']), ('immediate_evacuation', 'temporary_shelter'))
        self.assertEqual(yard['hazards'], {'flood': 'designated', 'tsunami': 'designated'})
        self.assertEqual(hall['hazards'], {'flood': 'unknown', 'tsunami': 'unspecified'})
        self.assertEqual(hall['activation'], 'event_activated')
        self.assertNotEqual(yard['access_caveat'], hall['access_caveat'])
        self.assertEqual([yard['publisher_warning'], hall['publisher_warning']],
                         [r['publisher_warning'] for r in self.rows[:2]])
        self.assertIsNone(yard['accessibility'])
        self.assertEqual(hall['accessibility'], 'Step-free side door')
        self.assertEqual(hall['extra'], {'floor': 'G', 'capacity': 40})
        self.assertEqual(yard['extra'], {})

    def test_rebuild_order_and_duplicate_identity(self):
        row = self.rows[0]
        with self.assertRaises(sqlite3.IntegrityError):
            civic.build_overlay(self.geo, self.source, [row, dict(row, role='temporary_shelter')])
        self.assertFalse(self.a.exists())
        civic.build_overlay(self.geo, self.source, self.rows)
        before = self.a.read_bytes()
        civic.remove_overlay(self.geo, 'source-a')
        civic.build_overlay(self.geo, self.source, reversed(self.rows))
        self.assertEqual(self.a.read_bytes(), before)

    def test_lifecycle_and_live_only_fail_closed(self):
        row = self.rows[0]
        excluded = [dict(row, lifecycle=status) for status in
                    ('inactive', 'former', 'unfinished', 'unknown', '', None)]
        excluded += [dict(row, live_only=True), dict(row, live_only=None), {}]
        receipt = civic.build_overlay(self.geo, self.source, [row, *excluded])
        self.assertEqual(receipt['excluded'], len(excluded))
        self.assertEqual([r['upstream_id'] for r in civic.query_overlays(self.geo)], ['01'])

    def test_required_provenance(self):
        for field in ('source_id', 'publisher', 'title', 'licence_name', 'licence_url', 'attribution',
                      'source_version', 'as_of', 'retrieved_on', 'mandatory_caution'):
            missing = self.source.copy()
            del missing[field]
            for source in (missing, {**self.source, field: ' \t\n'}):
                with self.subTest(field=field), self.assertRaises(ValueError):
                    civic.build_overlay(self.geo, source, self.rows)
        for change in ({'licence_url': 'no URL'}, {'as_of': '2026-02-30'}, {'retrieved_on': '2025-01-01'}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                civic.build_overlay(self.geo, {**self.source, **change}, self.rows)
        self.assertFalse(self.a.exists())

    def test_preserve_original_text_including_whitespace(self):
        source = dict(self.source, mandatory_caution='  \u00c9preuve.\r\nLine two.  ')
        row = dict(self.rows[0], publisher_warning='\t\u6ce8\u610f\n  ', access_caveat='  Yard only.  ')
        civic.build_overlay(self.geo, source, [row])
        saved, = civic.query_overlays(self.geo)
        for key, value in source.items():
            self.assertEqual(saved[key], value)
        for key in ('publisher_warning', 'access_caveat'):
            self.assertEqual(saved[key], row[key])

    def test_reject_ambiguous_hazards(self):
        row = self.rows[0]
        missing = row.copy()
        del missing['hazards']
        for bad in (missing, dict(row, hazards={}), dict(row, hazards={'': 'designated'})):
            with self.assertRaises(ValueError):
                civic.build_overlay(self.geo, self.source, [bad])
        for state in ('', 'safe', 'yes', False, True, 0, None):
            with self.subTest(state=state), self.assertRaises(ValueError):
                civic.build_overlay(self.geo, self.source, [dict(row, hazards={'flood': state})])
        with self.assertRaisesRegex(ValueError, 'missing hazard'):
            civic.build_overlay(self.geo, self.source, [row, dict(self.rows[1], hazards={'flood': 'unknown'})])
        self.assertFalse(self.a.exists())

    def test_supported_roles_and_activations(self):
        roles = ('immediate_evacuation', 'temporary_shelter', 'hardened_shelter',
                 'info_help_point', 'emergency_department', 'emergency_potable_water')
        activations = ('permanent_structure', 'event_activated', 'unknown')
        rows = [dict(self.rows[0], upstream_id=str(i), role=role, activation=activations[i % 3])
                for i, role in enumerate(roles)]
        civic.build_overlay(self.geo, self.source, rows)
        saved = civic.query_overlays(self.geo)
        self.assertEqual([(r['role'], r['activation']) for r in saved],
                         [(r['role'], r['activation']) for r in rows])

    def test_invalid_designations(self):
        for key, value in (('upstream_id', ' '), ('source_id', 'source-b'), ('role', 'shelter'),
                           ('role', 'aed'), ('role', 'pop_up'), ('activation', 'open_now'),
                           ('access_caveat', ''), ('accessibility', True), ('publisher_warning', '  '),
                           ('lat', 91), ('lon', float('nan')), ('lon', -181), ('lat', True),
                           ('extra', {'hazards': 'safe'}), ('extra', {'capacity': -1}), ('extra', [])):
            with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                civic.build_overlay(self.geo, self.source, [{**self.rows[0], key: value}])
        self.assertFalse(self.a.exists())

    def test_independent_sources_and_unchanged_osm(self):
        national = self.geo / 'national.sqlite'
        with closing(sqlite3.connect(national)) as db:
            db.executescript("""
                CREATE TABLE poi(id INTEGER PRIMARY KEY, cls TEXT, name TEXT, lon REAL, lat REAL);
                INSERT INTO poi VALUES (1, 'school', 'Paper Moon School', 0.25, -0.5);
            """)
        osm = national.read_bytes()
        self.assertEqual(civic.query_overlays(self.geo), [])
        civic.build_fixture(self.geo)
        a, b = self.a.read_bytes(), self.b.read_bytes()
        rows = civic.query_overlays(self.geo)
        self.assertEqual([(r['source_id'], r['upstream_id']) for r in rows],
                         [('source-a', '01'), ('source-a', '02'), ('source-b', '01')])
        metadata = {s['source_id']: s for s, _ in civic.synthetic_sources()}
        for row in rows:
            for key, value in metadata[row['source_id']].items():
                self.assertEqual(row[key], value)
        self.assertIsNone(rows[-1]['publisher_warning'])
        self.assertEqual(self.a.read_bytes(), a)
        civic.remove_overlay(self.geo, 'source-a')
        self.assertFalse(self.a.exists())
        self.assertEqual(civic.query_overlays(self.geo), rows[2:])
        self.assertEqual(self.b.read_bytes(), b)
        self.assertEqual(national.read_bytes(), osm)
        civic.remove_overlay(self.geo, 'source-b')
        self.assertEqual(civic.query_overlays(self.geo), [])
        self.assertEqual(national.read_bytes(), osm)

    def test_refuse_foreign_files_and_paths(self):
        civic.build_fixture(self.geo)
        before = self.b.read_bytes()
        with self.assertRaises(FileExistsError):
            civic.build_fixture(self.geo)
        for bad in ('../national', r'..\map', 'a/b', '', 'source-b.sqlite'):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                civic.remove_overlay(self.geo, bad)
        self.a.write_bytes(before)  # A valid snapshot under the wrong name.
        with self.assertRaisesRegex(ValueError, 'filename'):
            civic.remove_overlay(self.geo, 'source-a')
        self.assertEqual(self.a.read_bytes(), before)
        self.assertEqual(self.b.read_bytes(), before)

    def test_validate_again_on_read(self):
        civic.build_overlay(self.geo, self.source, self.rows)
        good = self.a.read_bytes()
        for sql, reason in (
                ('PRAGMA user_version = 2', 'version'),
                ("UPDATE source SET mandatory_caution = ''", 'mandatory_caution'),
                ("UPDATE designation SET hazards_json = '{}'", 'hazard'),
                ("PRAGMA foreign_keys = OFF; UPDATE designation SET source_id = 'source-b'", 'foreign designation'),
                ('UPDATE source SET excluded_count = 1.5', 'exclusion count'),
                ('PRAGMA ignore_check_constraints = ON; UPDATE source SET excluded_count = -1',
                 'integrity|exclusion count'),
                ("ALTER TABLE source ADD COLUMN role TEXT NOT NULL DEFAULT 'hardened_shelter'",
                 'unexpected source columns'),
                ("ALTER TABLE designation ADD COLUMN extra_note TEXT",
                 'unexpected designation columns')):
            with self.subTest(sql=sql):
                self.a.write_bytes(good)
                with closing(sqlite3.connect(self.a)) as db:
                    db.executescript(sql)
                with self.assertRaisesRegex(ValueError, reason):
                    civic.query_overlays(self.geo)

    def test_reject_missing_primary_keys_and_duplicate_designation_keys(self):
        civic.build_overlay(self.geo, self.source, self.rows)
        good = self.a.read_bytes()
        # Omitted designation PK with three rows and only two unique keys.
        with closing(sqlite3.connect(self.a)) as db:
            db.executescript("""
                CREATE TABLE designation_nopk AS SELECT * FROM designation;
                INSERT INTO designation_nopk SELECT * FROM designation WHERE upstream_id = '01';
                DROP TABLE designation;
                ALTER TABLE designation_nopk RENAME TO designation;
            """)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM designation').fetchone(), (3,))
        with self.assertRaisesRegex(ValueError, 'invalid designation primary key'):
            civic.read_overlay(self.geo, 'source-a')
        # Omitted designation PK even when stored rows happen to be unique.
        self.a.write_bytes(good)
        with closing(sqlite3.connect(self.a)) as db:
            db.executescript("""
                CREATE TABLE designation_nopk AS SELECT * FROM designation;
                DROP TABLE designation;
                ALTER TABLE designation_nopk RENAME TO designation;
            """)
        with self.assertRaisesRegex(ValueError, 'invalid designation primary key'):
            civic.read_overlay(self.geo, 'source-a')
        # Omitted source PK.
        self.a.write_bytes(good)
        with closing(sqlite3.connect(self.a)) as db:
            db.executescript("""
                PRAGMA foreign_keys = OFF;
                CREATE TABLE source_nopk AS SELECT * FROM source;
                DROP TABLE source;
                ALTER TABLE source_nopk RENAME TO source;
            """)
        with self.assertRaisesRegex(ValueError, 'invalid source primary key'):
            civic.read_overlay(self.geo, 'source-a')

    def test_source_metadata_cannot_override_designation_fields(self):
        civic.build_overlay(self.geo, self.source, self.rows)
        with closing(sqlite3.connect(self.a)) as db:
            db.execute("ALTER TABLE source ADD COLUMN role TEXT NOT NULL DEFAULT 'hardened_shelter'")
            db.commit()
        with self.assertRaisesRegex(ValueError, 'unexpected source columns'):
            civic.read_overlay(self.geo, 'source-a')
        yard = dict(source_id='source-a', upstream_id='01', role='immediate_evacuation')
        with self.assertRaisesRegex(ValueError, 'overlaps designation'):
            civic._combine_row({**self.source, 'role': 'hardened_shelter'}, yard)


if __name__ == '__main__':
    unittest.main()
