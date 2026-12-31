"""Check that a nationwide build keeps spatial and search coverage from each extract."""
import sqlite3
import struct
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from engine.setup import install
from tools import build_map, build_region_es


class BuildControl:
    def check(self):
        pass


class NationwideMap(unittest.TestCase):
    def make_extract(self, geo, title, places):
        geo.mkdir()
        with closing(sqlite3.connect(geo / 'national.sqlite')) as db, db:
            db.executescript(build_map.MAP_SCHEMA)
            for fid, (name, lon, lat) in enumerate(places, 1):
                db.execute('INSERT INTO feat VALUES (?, ?, ?, ?, ?, ?)',
                           (fid, 'place', 'city', name, 6, build_map.pack([[lon, lat]])))
                db.execute('INSERT INTO feat_idx VALUES (?, ?, ?, ?, ?, ?, ?)', (fid, lon, lon, lat, lat, 6, 30))
            db.execute("INSERT INTO poi VALUES (1, 'drinking_water', NULL, -3.7, 40.4)")
            build_region_es.build_places(db, geo / 'places.sqlite', title)

    def test_merged_extracts_keep_spatial_matches_and_search_without_boundary_duplicates(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            mainland, islands = root / 'mainland', root / 'islands'
            country = root / 'ES' / build_region_es.GEO
            border = ('Boundary town', -3.7, 40.4)
            self.make_extract(mainland, 'Mainland', [border, ('Madrid', -3.7, 40.42)])
            self.make_extract(islands, 'Islands', [('Las Palmas', -15.4, 28.1), border])
            country.mkdir(parents=True)

            build_region_es.nationwide_databases(country, [('mainland', mainland), ('islands', islands)], {})
            bounds = (-18, 27, 5, 44)
            entry = build_region_es.pack_map(root, 'ES', 'All of Spain', bounds, build_region_es.CONTENTS)
            lib = install.unpack(root / 'Lastbook-Map-ES.zip', root / 'unpacked', entry['installed_bytes'],
                                 BuildControl(), lambda *_: None, allowed=install.map_member)
            self.assertEqual(install.map_name(lib), 'ES')

            geo = lib / build_region_es.GEO
            with closing(sqlite3.connect(geo / 'national.sqlite')) as db:
                query = ('SELECT f.name FROM feat_idx i JOIN feat f ON f.id=i.id '
                         'WHERE i.maxx BETWEEN ? AND ? AND i.maxy BETWEEN ? AND ? ORDER BY f.name')
                self.assertEqual(db.execute(query, (-3.8, -3.6, 40.3, 40.5)).fetchall(),
                                 [('Boundary town',), ('Madrid',)])
                self.assertEqual(db.execute(query, (-15.5, -15.3, 28, 28.2)).fetchall(), [('Las Palmas',)])
                self.assertEqual(db.execute("SELECT count(*) FROM poi WHERE cls='drinking_water'").fetchone(), (1,))
            with closing(sqlite3.connect(geo / 'places.sqlite')) as db:
                query = ("SELECT p.name, p.detail FROM place_fts JOIN place p ON p.id=place_fts.rowid "
                         "WHERE place_fts MATCH ?")
                self.assertEqual(db.execute(query, ('Madrid',)).fetchall(), [('Madrid', 'Mainland')])
                self.assertEqual(db.execute(query, ('Palmas',)).fetchall(), [('Las Palmas', 'Islands')])
                self.assertEqual(db.execute(query, ('Boundary',)).fetchall(), [('Boundary town', 'Mainland')])


def gpkg_point(x, y):
    """A GeoPackage geometry blob (little-endian header, no envelope, SRS 4326) holding a WKB point."""
    return b'GP\x00\x01' + struct.pack('<i', 4326) + struct.pack('<BIdd', 1, 1, x, y)


def gpkg_polygon(*ring):
    return (b'GP\x00\x01' + struct.pack('<i', 4326) + struct.pack('<BIII', 1, 3, 1, len(ring))
            + b''.join(struct.pack('<dd', *xy) for xy in ring))


class RegionWaterWells(unittest.TestCase):
    """build_map.py drops the water_well class; the Spain builder adds wells so the hand-pump layer is not empty."""

    def make_gpkg(self, path):
        tables = ('water_a', 'natural_a', 'landuse_a', 'protected_areas_a', 'waterways', 'railways', 'roads',
                  'buildings_a', 'places', 'pois', 'pois_a', 'natural')
        square = [(-3.71, 40.41), (-3.70, 40.41), (-3.70, 40.42), (-3.71, 40.42), (-3.71, 40.41)]
        rows = {
            'roads': [(gpkg_point(-3.7, 40.4), 'residential', 'Calle Mayor')],
            'buildings_a': [(gpkg_polygon(*square), 'house', None)],
            'places': [(gpkg_point(-3.7, 40.42), 'village', 'Villanueva')],
            'pois': [(gpkg_point(-3.701, 40.401), 'drinking_water', 'Fuente de la plaza'),
                     (gpkg_point(-3.702, 40.402), 'water_well', 'Pozo del Concejo'),
                     (gpkg_point(-3.703, 40.403), 'water_well', None),
                     (None, 'water_well', 'No geometry'),
                     (b'GP\x00\x01bad', 'water_well', 'Unreadable')],
            'pois_a': [(gpkg_polygon(*square), 'water_well', 'Noria')],
            'natural': [(gpkg_point(-3.704, 40.404), 'water_well', 'Ignored here, as build_map.py ignores this table')],
        }
        with closing(sqlite3.connect(path)) as db, db:
            for table in tables:
                db.execute(f'CREATE TABLE gis_osm_{table}_free(geom BLOB, fclass TEXT, name TEXT, ref TEXT, population TEXT)')
                db.executemany(f'INSERT INTO gis_osm_{table}_free(geom,fclass,name) VALUES (?,?,?)', rows.get(table, []))

    def test_wells_land_in_the_hand_pump_class_and_the_place_finder(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            gpkg, geo = root / 'source.gpkg', root / 'geo'
            geo.mkdir()
            self.make_gpkg(gpkg)
            build_region_es.region_databases(gpkg, geo, 'Comunidad de Madrid', {'data_as_of': '2026-11-01'})
            with closing(sqlite3.connect(geo / 'national.sqlite')) as db:
                wells = db.execute("SELECT name, round(lon, 4), round(lat, 4) FROM poi WHERE cls='water_well' "
                                   "ORDER BY lon DESC").fetchall()
                self.assertEqual(wells, [('Pozo del Concejo', -3.702, 40.402), (None, -3.703, 40.403),
                                         ('Noria', -3.705, 40.415)])
                self.assertEqual(db.execute("SELECT count(*) FROM poi WHERE cls='drinking_water'").fetchone(), (1,))
            with closing(sqlite3.connect(geo / 'places.sqlite')) as db:
                self.assertEqual(db.execute("SELECT p.kind FROM place_fts JOIN place p ON p.id=place_fts.rowid "
                                            "WHERE place_fts MATCH 'Pozo'").fetchall(), [('water well',)])
