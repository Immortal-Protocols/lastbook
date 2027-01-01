"""A tiny GeoPackage uses the same builder and archive checker as the real map."""
import json
import sqlite3
import struct
import tempfile
import unittest
import zipfile
from contextlib import closing
from pathlib import Path

from engine.setup import install
from tools import build_region_za as za


def geometry(points):
    # GeoPackage header (little endian, no envelope, EPSG:4326), then WKB point/line.
    header = b'GP\x00\x01' + struct.pack('<i', 4326)
    if len(points) == 1:
        return header + struct.pack('<BIdd', 1, 1, *points[0])
    return header + struct.pack('<BII', 1, 2, len(points)) + b''.join(
        struct.pack('<dd', *p) for p in points)


class SouthAfricaMap(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        gpkg = self.root / 'south-africa.gpkg'
        with closing(sqlite3.connect(gpkg)) as db, db:
            for name in ('water_a', 'natural_a', 'landuse_a', 'protected_areas_a',
                         'waterways', 'railways', 'roads', 'buildings_a', 'places',
                         'pois', 'pois_a', 'natural'):
                db.execute(f'CREATE TABLE gis_osm_{name}_free (geom BLOB,fclass TEXT,name TEXT,ref TEXT,population INTEGER)')
            for table, kind, name, coords in (
                ('roads', 'primary', 'Fixture road', [(18.4, -33.9), (28.1, -26.2)]),
                ('buildings_a', 'building', '', [(18.4, -33.9), (18.41, -33.91)]),
                ('waterways', 'river', 'Fixture river', [(18.5, -33.8), (18.6, -33.7)]),
                ('places', 'city', 'Cape Town', [(18.4, -33.9)]),
                ('places', 'city', 'Johannesburg', [(28.1, -26.2)]),
                ('pois', 'hospital', 'Fixture hospital', [(28.1, -26.2)]),
            ):
                db.execute(f'INSERT INTO gis_osm_{table}_free VALUES (?,?,?,?,?)',
                           (geometry(coords), kind, name, '', 0))
        self.source = self.root / 'south-africa-261101-free.gpkg.zip'
        with zipfile.ZipFile(self.source, 'w') as z:
            z.write(gpkg, 'south-africa.gpkg')
        self.out = self.root / 'out'

    def test_build_archive_and_read_offline(self):
        entry = za.build(self.source, za.regions.sha256(self.source), '2026-11-01', self.out)
        archive = self.out / entry['files'][0]['name']
        class Control:
            def check(self):
                pass
        data = install.unpack(archive, self.root / 'unpacked', entry['installed_bytes'],
                              Control(), lambda *_: None, allowed=install.map_member)
        receipt = install.check_map(data)
        self.assertEqual((receipt['name'], receipt['country'], receipt['data_as_of']),
                         ('ZA', 'ZA', '2026-11-01'))
        self.assertEqual(receipt['credit'], za.CREDIT)
        self.assertAlmostEqual(receipt['bounds'][0], 18.4, places=3)
        geo = data / za.regions.GEO
        with closing(sqlite3.connect(geo / 'national.sqlite')) as db:
            self.assertEqual(db.execute('PRAGMA integrity_check').fetchone()[0], 'ok')
            self.assertEqual(db.execute("SELECT name FROM poi WHERE cls='hospital'").fetchone()[0],
                             'Fixture hospital')
            self.assertEqual(db.execute("SELECT count(*) FROM feat WHERE layer='road'").fetchone()[0], 1)
        with closing(sqlite3.connect(geo / 'places.sqlite')) as db:
            self.assertEqual(db.execute('SELECT name FROM place_fts WHERE place_fts MATCH ?',
                                        ('Johannesburg',)).fetchone()[0], 'Johannesburg')
        review = json.loads((self.out / 'map-review.json').read_text(encoding='utf-8'))
        self.assertEqual(review['map']['files'][0]['sha256'], za.regions.sha256(archive))

    def test_hash_mismatch_does_not_publish(self):
        with self.assertRaisesRegex(ValueError, 'SHA-256 does not match'):
            za.build(self.source, '0' * 64, '2026-11-01', self.out)
        self.assertFalse(self.out.exists())

    def test_wrong_snapshot_name_is_refused(self):
        with self.assertRaisesRegex(ValueError, 'dated South Africa extract'):
            za.build(self.source, za.regions.sha256(self.source), '2026-11-02', self.out)
        self.assertFalse(self.out.exists())
