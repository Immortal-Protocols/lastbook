"""Build a small country extract and check the map that Setup will install."""
import json
import sqlite3
import struct
import tempfile
import unittest
import zipfile
from contextlib import closing
from pathlib import Path

from app.tests.test_build_region_de_be import gpkg, point, polygon
from engine.setup import install, manifest
from tools import build_country_map, region_map


class BuildControl:
    def check(self):
        pass


class CountryMaps(unittest.TestCase):
    def make_extract(self, folder, *, detailed=True, source='north-america/mexico/mexico'):
        path = folder / (source.rsplit('/', 1)[-1] + '.gpkg')
        with closing(sqlite3.connect(path)) as db, db:
            layers = ('water_a', 'natural_a', 'landuse_a', 'protected_areas_a', 'waterways', 'railways',
                      'roads', 'buildings_a', 'places', 'pois', 'pois_a', 'natural')
            for layer in layers:
                db.execute(f'CREATE TABLE gis_osm_{layer}_free (geom BLOB, fclass TEXT, name TEXT, ref TEXT, population INTEGER)')
            line = struct.pack('<BIIdddd', 1, 2, 2, -99.14, 19.43, -99.13, 19.44)
            ring = polygon([(-99.14, 19.43), (-99.13, 19.43), (-99.13, 19.44), (-99.14, 19.43)])
            db.execute("INSERT INTO gis_osm_places_free VALUES (?, 'city', 'Ciudad de México', NULL, 9000000)",
                       (gpkg(point(-99.13, 19.43)),))
            if detailed:
                db.execute("INSERT INTO gis_osm_roads_free VALUES (?, 'primary', 'Paseo de la Reforma', NULL, NULL)", (gpkg(line),))
                db.execute("INSERT INTO gis_osm_buildings_a_free (geom) VALUES (?)", (gpkg(ring),))
                db.execute("INSERT INTO gis_osm_pois_free VALUES (?, 'hospital', NULL, NULL, NULL)",
                           (gpkg(point(-99.14, 19.43)),))
        archive = folder / 'mexico-source.zip'
        with zipfile.ZipFile(archive, 'w') as z:
            z.writestr('README', 'This file contains OpenStreetMap data as of 2026-12-09T21:20:55Z\n'
                       f'https://download.geofabrik.de/{source}-latest-free.gpkg.zip\n')
            z.write(path, path.name)
        return archive

    def test_mexico_archive_is_installable_and_searchable(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            out = root / 'release'
            build_country_map.build('na-mx', self.make_extract(root), out)

            catalog = json.loads((out / 'manifest-v1.json').read_text(encoding='utf-8'))
            entry = manifest.validate(catalog)['maps'][0]
            self.assertEqual((entry['id'], entry['title'], entry['kind'], entry['available']),
                             ('na-mx', 'México', 'country', True))
            file = entry['files'][0]
            archive = out / file['name']
            self.assertEqual((file['size'], file['sha256']), (archive.stat().st_size, region_map.sha256(archive)))

            lib = install.unpack(archive, root / 'unpack', entry['installed_bytes'], BuildControl(),
                                 lambda *_: None, allowed=install.map_member, verify=install.check_map)
            self.assertEqual(install.map_name(lib), 'na-mx')
            info = install.map_set(lib)
            self.assertEqual((info['country'], info['data_as_of']), ('MX', '2026-12-09'))
            self.assertIn('OpenStreetMap contributors', info['credit'])

            geo = lib / region_map.GEO
            with closing(sqlite3.connect(geo / 'national.sqlite')) as db:
                roads = db.execute("""SELECT f.name FROM feat_idx i JOIN feat f ON f.id=i.id
                    WHERE f.layer='road' AND i.minx<=-99.13 AND i.maxx>=-99.14
                    AND i.miny<=19.44 AND i.maxy>=19.43""").fetchall()
                self.assertEqual(roads, [('Paseo de la Reforma',)])
                self.assertEqual(db.execute("SELECT cls FROM poi").fetchall(), [('hospital',)])
            with closing(sqlite3.connect(geo / 'places.sqlite')) as db:
                names = db.execute("""SELECT p.name FROM place_fts JOIN place p ON p.id=place_fts.rowid
                    WHERE place_fts MATCH 'Mexico'""").fetchall()
                self.assertEqual(names, [('Ciudad de México',)])

    def test_extract_without_detail_leaves_no_release(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            out = root / 'release'
            with self.assertRaisesRegex(ValueError, 'lacks roads'):
                build_country_map.build('na-mx', self.make_extract(root, detailed=False), out)
            self.assertFalse(out.exists())

    def test_build_accepts_another_country_without_changing_the_tool(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            out = root / 'release'
            archive = self.make_extract(root, source='europe/liechtenstein/liechtenstein')
            build_country_map.build('LI', archive, out, name='Liechtenstein')
            catalog = json.loads((out / 'manifest-v1.json').read_text(encoding='utf-8'))
            entry = manifest.validate(catalog)['maps'][0]
            self.assertEqual((entry['id'], entry['title'], entry['kind']),
                             ('country-li', 'Liechtenstein', 'country'))
            with self.assertRaisesRegex(ValueError, 'expected extract'):
                build_country_map.build('na-mx', archive, root / 'wrong-country')
