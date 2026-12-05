"""Synthetic offline map build: python3 -B -m unittest tools.test_build_region_de_ni."""
import json
import sqlite3
import struct
import tempfile
import unittest
import zipfile
from contextlib import closing
from pathlib import Path

from tools import build_region_de_ni as builder


def line(x, y):
    return (b'GP\x00\x01' + struct.pack('<i', 4326) +
            struct.pack('<BIIdddd', 1, 2, 2, x, y, x + .001, y + .001))


def point(x, y):
    return b'GP\x00\x01' + struct.pack('<iBIdd', 4326, 1, 1, x, y)


class NiedersachsenMapTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.gpkg = self.root / 'fixture.gpkg'
        self.archive = self.root / 'niedersachsen-260101-free.gpkg.zip'
        self.out = self.root / 'data'

    def fixture(self, roads, pois=()):
        with closing(sqlite3.connect(self.gpkg)) as db:
            for table in ('water_a', 'natural_a', 'landuse_a', 'protected_areas_a',
                          'waterways', 'railways', 'roads', 'buildings_a', 'places',
                          'pois', 'pois_a', 'natural', 'places_a', 'pofw', 'pofw_a',
                          'traffic', 'traffic_a', 'transport', 'transport_a'):
                db.execute(f'CREATE TABLE gis_osm_{table}_free (geom BLOB, fclass TEXT, name TEXT, ref TEXT, population INTEGER)')
            db.executemany('INSERT INTO gis_osm_roads_free(geom,fclass,name,ref) VALUES (?,?,?,?)', roads)
            for table, geom, cls, name in pois:
                db.execute(f'INSERT INTO gis_osm_{table}_free(geom,fclass,name) VALUES (?,?,?)', (geom, cls, name))
            db.commit()
        with zipfile.ZipFile(self.archive, 'w') as archive:
            archive.write(self.gpkg, 'fixture.gpkg')
            archive.writestr('README', 'data as of 2026-01-01T00:00:00Z\n')

    def roads(self):
        # Synthetic names and geometries, including a duplicate street name and an unnamed road.
        return [(line(9.73, 52.37), 'residential', 'Teststraße', None),
                (line(9.94, 51.53), 'residential', 'Teststraße', None),
                (line(8.15, 53.14), 'primary', 'Übungsweg', 'B 1'),
                (line(10.3, 52.1), 'track', None, None)]

    def test_build_preserves_all_road_segments_and_attribution(self):
        self.fixture(self.roads())
        counts = builder.build(self.archive, self.out)
        self.assertEqual({key: counts[key] for key in ('roads', 'Hannover', 'Göttingen')},
                         {'roads': 4, 'Hannover': 1, 'Göttingen': 1})
        geo = self.out / 'derived' / 'geo'
        with closing(sqlite3.connect(geo / 'national.sqlite')) as db:
            self.assertEqual(db.execute("SELECT name FROM feat WHERE layer='road' ORDER BY id").fetchall(),
                             [('Teststraße',), ('Teststraße',), ('Übungsweg',), (None,)])
            self.assertEqual(db.execute('SELECT count(*) FROM feat_idx').fetchone()[0], 4)
        with closing(sqlite3.connect(geo / 'map.sqlite')) as db:
            meta = dict(db.execute('SELECT key,value FROM meta'))
            self.assertEqual(meta['region'], 'DE-NI')
            self.assertIn('OpenStreetMap', meta['source'])
            self.assertEqual(meta['data_as_of'], '2026-01-01T00:00:00Z')
        report = json.loads((self.out / 'build.json').read_text(encoding='utf-8'))
        self.assertEqual(report['source']['sha256'], builder.sha256(self.archive))
        for rel, info in report['outputs'].items():
            self.assertEqual(builder.sha256(self.out / rel), info['sha256'])
        manifest = json.loads((self.out / 'map-set.json').read_text(encoding='utf-8'))
        self.assertEqual(manifest['name'], 'DE-NI')
        self.assertEqual(manifest['bytes'], sum(manifest['files'].values()))

    def test_search_keeps_named_and_unnamed_pois_and_duplicate_streets(self):
        self.fixture(self.roads(), [
            ('pois', point(9.73, 52.37), 'hospital', 'Übungsklinik'),
            ('pois', point(9.94, 51.53), 'restaurant', 'Testrestaurant'),
            ('transport', point(9.94, 51.53), 'railway_station', 'Testbahnhof'),
            ('pofw', point(8.15, 53.14), 'christian', 'Testkirche'),
            ('traffic', point(10.3, 52.1), 'parking', None),
            ('pois_a', line(9.94, 51.53), 'school', 'Testschule')])
        counts = builder.build(self.archive, self.out)
        self.assertEqual(counts['map_pois_by_class'], {'hospital': 1, 'school': 1})
        self.assertEqual(counts['place_rows_by_layer']['named_road_segments'], 3)
        geo = self.out / 'derived' / 'geo'
        with closing(sqlite3.connect(geo / 'places.sqlite')) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM place').fetchone()[0], 9)
            for name in ('Übungsklinik', 'Testrestaurant', 'Testbahnhof', 'Testkirche', 'parking', 'Testschule'):
                self.assertEqual(db.execute('SELECT count(*) FROM place_fts WHERE place_fts MATCH ?', (name,)).fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT count(*) FROM place_fts WHERE place_fts MATCH 'Teststraße'").fetchone()[0], 2)
            self.assertIn('approximate area centre', db.execute("SELECT detail FROM place WHERE name='Testschule'").fetchone()[0])
            self.assertEqual(db.execute("SELECT name FROM place WHERE kind='parking'").fetchone()[0], 'Unnamed parking')

    def test_invalid_non_map_poi_rejects_build(self):
        self.fixture(self.roads(), [('transport', b'bad', 'railway_station', 'Invalid')])
        with self.assertRaisesRegex(ValueError, 'Invalid geometry'):
            builder.build(self.archive, self.out)
        self.assertFalse(self.out.exists())

    def test_map_audit_detects_changed_name_even_if_count_matches(self):
        self.fixture(self.roads())
        builder.build(self.archive, self.out)
        with closing(sqlite3.connect(self.gpkg)) as src, closing(sqlite3.connect(self.out / 'derived' / 'geo' / 'national.sqlite')) as dst:
            dst.execute("UPDATE feat SET name='wrong' WHERE layer='road' AND id=1")
            with self.assertRaisesRegex(ValueError, 'Road feature mismatch'):
                builder.de_ni_places.verify_map(src, dst)

    def test_missing_priority_area_rejects_build(self):
        self.fixture(self.roads()[:1])
        with self.assertRaisesRegex(ValueError, 'Göttingen'):
            builder.build(self.archive, self.out)
        self.assertFalse(self.out.exists())

    def test_invalid_geometry_is_not_silently_lost(self):
        self.fixture(self.roads() + [(b'bad', 'residential', 'Invalid', None)])
        with self.assertRaisesRegex(ValueError, 'Road count mismatch'):
            builder.build(self.archive, self.out)
        self.assertFalse(self.out.exists())

    def test_existing_output_is_not_overwritten(self):
        self.out.mkdir()
        marker = self.out / 'existing'
        marker.write_text('keep', encoding='utf-8')
        with self.assertRaises(FileExistsError):
            builder.build(self.archive, self.out)
        self.assertEqual(marker.read_text(encoding='utf-8'), 'keep')


if __name__ == '__main__':
    unittest.main()
