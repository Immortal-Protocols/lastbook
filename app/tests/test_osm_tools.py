"""The OpenStreetMap map-set builders (tools/build_*_osm.py, build_region.py), run on a few hand-made objects around Westminster.

They need pyosmium, numpy and Pillow, which only a build machine has, so each group is skipped where they are missing.
"""
import json
import math
import os
import shutil
import sqlite3
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

REPO = Path(__file__).resolve().parents[2]
TOOLS = REPO / 'tools'
sys.path.insert(0, str(TOOLS))
sys.path.insert(0, str(REPO))

HAVE_POSIX = os.name == 'posix'      # build_region.lock_for uses fcntl, so the lock test needs a POSIX box

try:
    import osmium
    from osmium.osm import mutable
    HAVE_OSMIUM = True
except ImportError:
    HAVE_OSMIUM = False
try:
    import numpy       # noqa: F401
    import PIL         # noqa: F401
    HAVE_IMAGING = True
except ImportError:
    HAVE_IMAGING = False

BOX = '-0.30,51.40,0.10,51.60'          # W,S,E,N: Westminster and its surroundings (the west value is negative on purpose)
WESTMINSTER = (-0.1276, 51.5034)
EXETER = (-3.5339, 50.7236)


def square(lon, lat, size=0.0004):
    return [(lon, lat), (lon + size, lat), (lon + size, lat + size), (lon, lat + size), (lon, lat)]


def write_pbf(path, nodes=(), ways=()):
    """nodes: (id, lon, lat, tags); ways: (id, [node ids], tags)."""
    w = osmium.SimpleWriter(str(path))
    for nid, lon, lat, tags in sorted(nodes):
        w.add_node(mutable.Node(id=nid, location=(lon, lat), tags=tags))
    for wid, refs, tags in sorted(ways, key=lambda x: x[0]):
        w.add_way(mutable.Way(id=wid, nodes=refs, tags=tags))
    w.close()


def ring_way(first_id, wid, lon, lat, tags, size=0.0004):
    """A closed way and its nodes: (nodes, way)."""
    pts = square(lon, lat, size)
    ids = list(range(first_id, first_id + 4))
    nodes = [(i, p[0], p[1], {}) for i, p in zip(ids, pts)]
    return nodes, (wid, ids + [ids[0]], tags)


def run(script, *args, env=None):
    r = subprocess.run([sys.executable, '-B', str(TOOLS / script), *map(str, args)], cwd=REPO, capture_output=True, text=True,
                       env=dict(os.environ, **{k: str(v) for k, v in (env or {}).items()}))
    if r.returncode:
        raise AssertionError(f'{script} failed:\n{r.stdout[-800:]}\n{r.stderr[-1500:]}')
    return r.stdout


class Temp(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(t.cleanup)
        self.dir = Path(t.name)

    def db(self, path):
        """A connection that is closed before the folder is removed (Windows will not delete an open file)."""
        c = sqlite3.connect(path)
        self.addCleanup(c.close)
        return c


@unittest.skipUnless(HAVE_OSMIUM, 'pyosmium is not installed')
class AddressTests(Temp):
    def build(self):
        pbf = self.dir / 'x.osm.pbf'
        nodes = [
            (1, *WESTMINSTER, {'addr:housenumber': '10', 'addr:street': 'Downing Street', 'addr:postcode': 'sw1a2aa', 'addr:city': 'London'}),
            (2, *EXETER, {'addr:housenumber': '5', 'addr:street': 'High Street', 'addr:postcode': 'EX4 3LS'}),     # outside the box
            (3, -0.12, 51.50, {'addr:housenumber': '7'}),                                                          # no street
            (4, -0.11, 51.51, {'addr:housenumber': '9', 'addr:street': "St James's Road", 'addr:postcode': 'not one', 'addr:hamlet': 'Soho'}),
        ]
        ring, way = ring_way(100, 1000, -0.2, 51.45, {'addr:housenumber': '22b', 'addr:street': 'Marsh Lane', 'addr:postcode': 'E1 6AN',
                                                       'building': 'yes'})
        write_pbf(pbf, nodes + ring, [way])
        out = self.dir / 'addr' / 'GB-LON.sqlite'
        text = run('build_addresses_osm.py', pbf, out, f'--bbox={BOX}', '--source', 'test source')
        return self.db(out), text

    def test_keeps_addresses_inside_the_box_with_a_street(self):
        db, _ = self.build()
        rows = {r[0]: r for r in db.execute('SELECT num, street, norm, city, state, zip, lat, lon FROM addr')}
        self.assertEqual(sorted(rows), ['10', '22b', '9'])       # Exeter and the street-less one are gone

    def test_postcodes_are_written_in_the_canonical_form_or_left_empty(self):
        db, _ = self.build()
        zips = dict(db.execute('SELECT num, zip FROM addr'))
        self.assertEqual(zips, {'10': 'SW1A 2AA', '22b': 'E1 6AN', '9': ''})

    def test_city_falls_back_to_other_place_keys_and_state_is_empty(self):
        db, _ = self.build()
        city = dict(db.execute('SELECT num, city FROM addr'))
        self.assertEqual((city['10'], city['9'], city['22b']), ('London', 'Soho', ''))
        self.assertEqual({s for (s,) in db.execute('SELECT state FROM addr')}, {''})

    def test_a_building_outline_is_placed_at_the_middle_of_its_nodes(self):
        db, _ = self.build()
        lat, lon = db.execute("SELECT lat, lon FROM addr WHERE num='22b'").fetchone()
        # the mean of the way's five node positions (the first corner is listed twice to close the ring)
        self.assertAlmostEqual(lon, -0.2 + 0.0004 * 2 / 5, places=5)
        self.assertAlmostEqual(lat, 51.45 + 0.0004 * 2 / 5, places=5)

    def test_the_same_address_on_a_node_and_its_building_is_kept_once(self):
        pbf = self.dir / 'dup.osm.pbf'
        tags = {'addr:housenumber': '12', 'addr:street': 'Baker Street', 'addr:postcode': 'NW1 6XE'}
        ring, way = ring_way(100, 1000, -0.1580, 51.5200, {**tags, 'building': 'yes'})
        nodes = [(1, -0.15785, 51.52015, dict(tags)),                                    # an entrance node inside that outline
                 (2, -0.1580, 51.5300, dict(tags)),                                      # the same address text 1 km away: a different house
                 (3, -0.15790, 51.52010, {**tags, 'addr:housenumber': '14'})]             # a neighbour: different number
        write_pbf(pbf, nodes + ring, [way])
        out = self.dir / 'dup.sqlite'
        text = run('build_addresses_osm.py', pbf, out, f'--bbox={BOX}')
        rows = self.db(out).execute('SELECT num, lat FROM addr ORDER BY num, lat').fetchall()
        self.assertEqual([r[0] for r in rows], ['12', '12', '14'])
        self.assertEqual([round(r[1], 2) for r in rows if r[0] == '12'], [51.52, 51.53])
        self.assertIn('1 repeats dropped', text)

    def test_a_repeat_is_merged_into_the_row_with_a_postcode_and_a_town(self):
        pbf = self.dir / 'merge.osm.pbf'
        ring, way = ring_way(100, 1000, -0.1580, 51.5200, {'addr:housenumber': '12', 'addr:street': 'Baker Street', 'addr:postcode': 'NW1 6XE',
                                                           'addr:city': 'London', 'building': 'yes'})
        nodes = [(1, -0.15785, 51.52015, {'addr:housenumber': '12', 'addr:street': 'Baker Street'}),        # the entrance: no postcode, no town
                 (2, -0.1580, 51.5300, {'addr:housenumber': '12', 'addr:street': 'Baker Street', 'addr:postcode': 'NW1 7AA'})]   # 1 km away
        write_pbf(pbf, nodes + ring, [way])
        out = self.dir / 'merge.sqlite'
        text = run('build_addresses_osm.py', pbf, out, f'--bbox={BOX}')
        rows = self.db(out).execute('SELECT zip, city, round(lat, 2) FROM addr ORDER BY lat').fetchall()
        self.assertEqual(rows, [('NW1 6XE', 'London', 51.52), ('NW1 7AA', '', 51.53)])       # the node's row went; its place was not lost
        self.assertIn('1 repeats dropped', text)
        meta = dict(self.db(out).execute('SELECT key, value FROM meta'))
        self.assertEqual((meta['count'], meta['with_postcode']), ('2', '2'))

    def merge(self, pairs, limit=None):
        """merge_repeats() on `pairs` houses that each appear twice (an entrance node and its building), numbered apart so none merge with another."""
        with patch.object(sys, 'argv', ['build_addresses_osm.py']):
            import build_addresses_osm
        db = self.db(self.dir / 'many.sqlite')
        db.execute('CREATE TABLE addr(num TEXT, street TEXT, norm TEXT, city TEXT, state TEXT, zip TEXT, lat REAL, lon REAL)')
        db.executemany('INSERT INTO addr VALUES (?,?,?,?,?,?,?,?)',
                       [(str(i), 'High Street', 'high st', '', '', '', 51.5, -0.1 + extra) for i in range(pairs) for extra in (0, 0.0001)])
        db.execute('CREATE INDEX addr_norm ON addr(norm, num)')
        if limit and hasattr(db, 'setlimit'):
            db.setlimit(sqlite3.SQLITE_LIMIT_VARIABLE_NUMBER, limit)
        dropped = build_addresses_osm.merge_repeats(db)
        return dropped, db.execute('SELECT count(*) FROM addr').fetchone()[0]

    def test_more_repeats_than_sqlite_allows_in_one_statement_are_still_merged(self):
        self.assertEqual(self.merge(33_000), (33_000, 33_000))              # over the 32,766 variable limit some SQLite builds have

    def test_merging_does_not_depend_on_the_variable_limit(self):
        if not hasattr(sqlite3.Connection, 'setlimit'):
            self.skipTest('this Python cannot lower the SQLite variable limit')
        self.assertEqual(self.merge(3_000, limit=999), (3_000, 3_000))

    def test_two_postcodes_close_together_are_two_houses(self):
        pbf = self.dir / 'two.osm.pbf'
        write_pbf(pbf, [(1, -0.15785, 51.52015, {'addr:housenumber': '12', 'addr:street': 'Baker Street', 'addr:postcode': 'NW1 6XE'}),
                        (2, -0.15790, 51.52010, {'addr:housenumber': '12', 'addr:street': 'Baker Street', 'addr:postcode': 'NW1 9ZZ'})])
        out = self.dir / 'two.sqlite'
        run('build_addresses_osm.py', pbf, out, f'--bbox={BOX}')
        self.assertEqual(sorted(z for (z,) in self.db(out).execute('SELECT zip FROM addr')), ['NW1 6XE', 'NW1 9ZZ'])

    def test_meta_and_index_the_address_search_reads(self):
        db, text = self.build()
        meta = dict(db.execute('SELECT key, value FROM meta'))
        self.assertEqual((meta['source'], meta['count'], meta['with_postcode'], meta['bbox']), ('test source', '3', '2', BOX))
        self.assertIn('addr_norm', {r[1] for r in db.execute("PRAGMA index_list('addr')")})
        self.assertIn('3 addresses', text)

    def test_the_address_search_finds_what_was_built(self):
        db, _ = self.build()
        self.assertEqual(db.execute("SELECT num FROM addr WHERE norm='downing st'").fetchall(), [('10',)])


@unittest.skipUnless(HAVE_OSMIUM, 'pyosmium is not installed')
class AtlasTests(Temp):
    def test_mines_quarries_slipways_and_marinas(self):
        pbf = self.dir / 'x.osm.pbf'
        quarry, quarry_way = ring_way(100, 1000, -0.2, 51.45, {'landuse': 'quarry', 'name': 'Big Pit', 'resource': 'gravel', 'operator': 'Acme'})
        nodes = [(1, -0.10, 51.50, {'leisure': 'slipway', 'name': 'Thames Slip'}),
                 (2, -0.09, 51.50, {'historic': 'mine', 'disused': 'yes'}),
                 (3, -0.08, 51.50, {'man_made': 'mineshaft'}),
                 (4, -0.07, 51.50, {'leisure': 'marina'}),
                 (5, *EXETER, {'leisure': 'slipway', 'name': 'Far Slip'}),                  # outside the box
                 (6, -0.06, 51.50, {'amenity': 'bench'})]
        write_pbf(pbf, nodes + quarry, [quarry_way])
        out = self.dir / 'atlas.sqlite'
        run('build_atlas_osm.py', pbf, out, f'--bbox={BOX}', '--source', 'test source')
        db = self.db(out)
        rows = {r[0]: r for r in db.execute('SELECT name, kind, detail, source_id, origin FROM resource')}
        self.assertEqual(sorted(rows), ['Big Pit', 'Marina', 'Mine', 'Mine shaft', 'Thames Slip'])
        self.assertEqual({n: r[1] for n, r in rows.items()},
                         {'Big Pit': 'mineral', 'Mine': 'mineral', 'Mine shaft': 'mineral', 'Marina': 'boat_launch', 'Thames Slip': 'boat_launch'})
        quarry_detail = json.loads(rows['Big Pit'][2])
        self.assertEqual((quarry_detail['commodity'], quarry_detail['owner'], quarry_detail['feature']), ('gravel', 'Acme', 'Quarry'))
        self.assertEqual(json.loads(rows['Mine'][2])['status'], 'Disused')
        self.assertTrue(rows['Big Pit'][3].startswith('osm:w'))
        self.assertEqual({r[4] for r in rows.values()}, {'osm'})
        self.assertEqual(db.execute('SELECT count(*) FROM spatial').fetchone()[0], 5)
        self.assertEqual(json.loads(db.execute("SELECT value FROM meta WHERE key='built'").fetchone()[0])['source'], 'test source')


@unittest.skipUnless(HAVE_OSMIUM, 'pyosmium is not installed')
class BuildingHeightTests(Temp):
    def build(self, box=BOX):
        pbf = self.dir / 'x.osm.pbf'
        nodes, ways = [], []
        for i, (lon, lat, tags) in enumerate([
                (-0.20, 51.45, {'building': 'yes', 'height': '45'}),
                (-0.19, 51.45, {'building': 'yes', 'building:levels': '4'}),
                (-0.18, 51.45, {'building': 'yes'}),                                       # no height, not kept
                (-0.17, 51.45, {'building': 'yes', 'building:levels': '300'}),             # a typo, not kept
                (-0.16, 51.45, {'building': 'yes', 'height': '1'}),                        # too low to be a building
                (*EXETER, {'building': 'yes', 'height': '30'})]):                          # outside the box
            n, w = ring_way(100 + i * 10, 1000 + i, lon, lat, tags)
            nodes += n
            ways.append(w)
        write_pbf(pbf, nodes, ways)
        out = self.dir / 'b.sqlite'
        run('build_osm_heights.py', pbf, env={'BUILDINGS_OUT': out, 'LASTBOOK_BBOX': box, 'LASTBOOK_BUILDINGS_SOURCE': 'test source'})
        return self.db(out)

    def test_keeps_only_buildings_with_a_height_inside_the_box(self):
        db = self.build()
        meta = dict(db.execute('SELECT key, value FROM meta'))
        self.assertEqual(meta['osm_heights'], '2')
        self.assertEqual(meta['source'], 'test source')       # the new meta table exists on a fresh file
        self.assertIn('built', meta)

    def test_a_storey_count_becomes_a_height(self):
        import zlib
        from array import array
        db = self.build()
        heights = []
        for (blob,) in db.execute('SELECT data FROM bldg_osm'):
            a = array('i')
            a.frombytes(zlib.decompress(blob))
            i = 0
            while i < len(a):
                heights.append(a[i + 1] / 10)
                i += 6 + 2 * (a[i] - 1)
        self.assertEqual(sorted(heights), [14.3, 45.0])         # 4 storeys: 4 x 3.2 m + 1.5 m

    def test_a_box_that_holds_nothing_keeps_nothing(self):
        db = self.build('10,10,11,11')
        self.assertEqual(dict(db.execute('SELECT key, value FROM meta'))['osm_heights'], '0')


class HeightParsingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not HAVE_OSMIUM:
            raise unittest.SkipTest('pyosmium is not installed')
        with patch.object(sys, 'argv', ['build_osm_heights.py']):
            import build_osm_heights
        cls.metres = staticmethod(build_osm_heights.metres)

    def test_units(self):
        self.assertEqual(self.metres('45'), 45)
        self.assertEqual(self.metres('45 m'), 45)
        self.assertAlmostEqual(self.metres('150 ft'), 45.72)
        self.assertAlmostEqual(self.metres("150'"), 45.72)
        self.assertEqual(self.metres('12,5'), 12.5)

    def test_nonsense_is_none(self):
        for v in (None, '', 'tall', '5000', '-3'):
            with self.subTest(v=v):
                self.assertIsNone(self.metres(v))


@unittest.skipUnless(HAVE_OSMIUM, 'pyosmium is not installed')
class WaterTests(Temp):
    def test_dams_inside_the_box_become_points_and_a_rerun_replaces_them(self):
        pbf = self.dir / 'x.osm.pbf'
        nodes = [(1, -0.20, 51.45, {}), (2, -0.19, 51.45, {}), (3, *EXETER, {}), (4, -3.52, 50.72, {}),
                 (5, -0.15, 51.50, {'man_made': 'dam', 'name': 'Node Dam'})]
        ways = [(1000, [1, 2], {'waterway': 'dam', 'name': 'Long Dam', 'operator': 'Thames Water', 'height': '12'}),
                (1001, [3, 4], {'waterway': 'dam', 'name': 'Far Dam'})]
        write_pbf(pbf, nodes, ways)
        env = {'LASTBOOK_GEO': self.dir, 'LASTBOOK_UNITS': 'metric'}
        for _ in range(2):
            run('build_water.py', 'dams-osm', pbf, BOX, env=env)
        db = self.db(self.dir / 'water.sqlite')
        rows = {r[0]: r for r in db.execute("SELECT name, kind, detail, origin FROM resource")}
        self.assertEqual(sorted(rows), ['Long Dam', 'Node Dam'])
        self.assertEqual({r[1] for r in rows.values()}, {'dam'})
        detail = json.loads(rows['Long Dam'][2])
        self.assertEqual((detail['owner'], detail['height']), ('Thames Water', '12'))
        self.assertEqual(db.execute('SELECT count(*) FROM spatial').fetchone()[0], 2)

    def test_ring_area_and_inside_point(self):
        import build_water
        lon, lat, d = -2.0, 51.0, 0.01
        ring = [(lon, lat), (lon + d, lat), (lon + d, lat + d), (lon, lat + d)]
        # 0.01 degrees of latitude is 1.113 km, and a degree of longitude is shorter by cos(latitude)
        self.assertAlmostEqual(build_water.ring_area_km2(ring), 1.1132 ** 2 * 0.629, delta=0.02)
        # a "U" shape: the middle of its box is in the gap, so the point must be found on one of the arms
        u = [(0, 0), (3, 0), (3, 3), (2, 3), (2, 1), (1, 1), (1, 3), (0, 3)]
        x, y = build_water.inside_point(u)
        self.assertTrue(x < 1 or x > 2 or y < 1, (x, y))


def gpkg_polygon(lon, lat, size):
    """A GeoPackage geometry blob for one square polygon: 8-byte header with an envelope, then WKB."""
    ring = square(lon, lat, size)
    wkb = struct.pack('<BII', 1, 3, 1) + struct.pack('<I', len(ring)) + b''.join(struct.pack('<2d', *p) for p in ring)
    header = b'GP' + bytes([0, 0b011]) + struct.pack('<i', 4326) + struct.pack('<4d', lon, lon + size, lat, lat + size)
    return header + wkb


@unittest.skipUnless(HAVE_OSMIUM and HAVE_IMAGING, 'numpy and Pillow are not installed')
class CropTests(Temp):
    def test_orchards_and_vineyards_inside_the_box(self):
        gpkg = self.dir / 'x.gpkg'
        db = sqlite3.connect(gpkg)
        db.execute('CREATE TABLE gis_osm_landuse_a_free(osm_id TEXT, fclass TEXT, name TEXT, geom BLOB)')
        db.executemany('INSERT INTO gis_osm_landuse_a_free VALUES (?,?,?,?)', [
            ('1', 'orchard', 'Apple Farm', gpkg_polygon(-0.20, 51.45, 0.002)),
            ('2', 'vineyard', None, gpkg_polygon(-0.18, 51.46, 0.002)),
            ('3', 'orchard', 'Far Orchard', gpkg_polygon(*EXETER, 0.002)),            # outside the box
            ('4', 'forest', 'Wood', gpkg_polygon(-0.17, 51.46, 0.002)),               # not a crop
            ('5', 'orchard', 'No Shape', None)])
        db.commit()
        db.close()
        out = self.dir / 'crops.sqlite'
        run('build_crops_osm.py', gpkg, out, f'--bbox={BOX}', '--source', 'test source')
        c = self.db(out)
        rows = {r[0]: r for r in c.execute('SELECT name, kind, detail, source FROM resource')}
        self.assertEqual(sorted(rows), ['Apple Farm', 'Grapes'])          # a vineyard with no name is called Grapes
        self.assertEqual((rows['Apple Farm'][1], rows['Grapes'][1]), ('orchard', 'vineyard'))
        detail = json.loads(rows['Apple Farm'][2])
        self.assertEqual(detail['crop'], 'Orchard')
        self.assertTrue(2.5 < detail['crop_ha'] < 3.7, detail)           # 0.002 degrees square at 51 N is about 139 m by 222 m, 3.1 ha
        self.assertEqual(rows['Apple Farm'][3], 'https://www.openstreetmap.org/way/1')
        zooms = {z for (z,) in c.execute('SELECT DISTINCT z FROM tile')}
        self.assertEqual(zooms, set(range(7, 14)))
        self.assertEqual(json.loads(c.execute("SELECT value FROM meta WHERE key='built'").fetchone()[0])['cells'], 2)

    def test_polygons_reads_single_and_multi_polygons_and_holes(self):
        import build_crops_osm
        single = build_crops_osm.polygons(gpkg_polygon(0, 0, 1))
        self.assertEqual(len(single), 1)
        self.assertEqual(len(single[0]), 1)
        self.assertEqual(len(single[0][0]), 5)
        self.assertEqual(build_crops_osm.polygons(b'GP' + bytes([0, 0b011]) + b'\0' * 38 + struct.pack('<BI', 1, 1)), [])   # a point is no area


def national_fixture(directory):
    """A small national.sqlite: named places (some that must be left out), roads and help points."""
    path = Path(directory) / 'national.sqlite'
    db = sqlite3.connect(path)
    db.executescript("""CREATE TABLE feat(id INTEGER PRIMARY KEY, layer TEXT, cls TEXT, name TEXT, geom BLOB);
                        CREATE TABLE poi(id INTEGER PRIMARY KEY, cls TEXT, name TEXT, lon REAL, lat REAL);""")
    point = lambda lon, lat: struct.pack('<iiii', 0, 0, round(lon * 1e6), round(lat * 1e6))
    db.executemany('INSERT INTO feat(layer, cls, name, geom) VALUES (?,?,?,?)', [
        ('place', 'town', 'Camden Town', point(-0.1428, 51.5393)),
        ('place', 'farm', 'Rose Farm', point(-0.2, 51.4)),                     # farms and localities would bury the towns
        ('place', 'locality', 'The Heath', point(-0.2, 51.45)),
        ('place', 'village', None, point(-0.3, 51.5)),                         # no name
        ('road', 'primary', 'High Road', point(0, 51.5))])
    db.executemany('INSERT INTO poi(cls, name, lon, lat) VALUES (?,?,?,?)', [
        ('police_station', 'Holborn Police Station', -0.12, 51.52), ('hospital', None, -0.1, 51.5)])
    db.commit()
    db.close()
    return path


def addresses_fixture(directory):
    path = Path(directory) / 'addr.sqlite'
    db = sqlite3.connect(path)
    db.execute('CREATE TABLE addr(num TEXT, street TEXT, norm TEXT, city TEXT, state TEXT, zip TEXT, lat REAL, lon REAL)')
    db.executemany('INSERT INTO addr VALUES (?,?,?,?,?,?,?,?)', [
        ('1', 'A St', 'a st', '', '', 'NW1 8AA', 51.50, -0.10), ('2', 'A St', 'a st', '', '', 'NW1 8AA', 51.52, -0.12),
        ('3', 'B St', 'b st', '', '', 'NW1 9ZZ', 51.60, -0.20), ('4', 'C St', 'c st', '', '', '', 51.0, 0.0)])
    db.commit()
    db.close()
    return path


class PlaceFinderTests(Temp):
    def national(self):
        return national_fixture(self.dir)

    def addresses(self):
        return addresses_fixture(self.dir)

    def build(self):
        out = self.dir / 'places.sqlite'
        text = run('build_places_osm.py', self.national(), self.addresses(), out, '--area', 'London')
        return self.db(out), text

    def test_towns_and_named_points_but_not_farms_localities_or_unnamed(self):
        db, _ = self.build()
        names = {r[0] for r in db.execute("SELECT name FROM place WHERE kind NOT LIKE 'postcode%'")}
        self.assertEqual(names, {'Camden Town', 'Holborn Police Station'})
        self.assertEqual(db.execute("SELECT kind FROM place WHERE name='Holborn Police Station'").fetchone()[0], 'police station')

    def test_a_point_per_postcode_in_the_middle_of_its_addresses(self):
        db, _ = self.build()
        lat, lon, detail = db.execute("SELECT lat, lon, detail FROM place WHERE name='NW1 8AA'").fetchone()
        self.assertEqual((round(lat, 3), round(lon, 3)), (51.51, -0.11))
        self.assertIn('2 OpenStreetMap addresses', detail)
        self.assertIn('1 OpenStreetMap address', db.execute("SELECT detail FROM place WHERE name='NW1 9ZZ'").fetchone()[0])
        self.assertEqual(db.execute("SELECT count(*) FROM place WHERE kind='postcode'").fetchone()[0], 2)     # the address with no postcode adds none

    def test_a_point_per_postcode_district(self):
        db, _ = self.build()
        lat, lon, detail = db.execute("SELECT lat, lon, detail FROM place WHERE kind='postcode district' AND name='NW1'").fetchone()
        self.assertEqual((round(lat, 3), round(lon, 3)), (51.555, -0.155))             # the middle of the two postcode points
        self.assertIn('2 postcodes', detail)

    def test_the_names_can_be_searched(self):
        db, _ = self.build()
        hits = db.execute("SELECT p.name FROM place_fts JOIN place p ON p.id = place_fts.rowid WHERE place_fts MATCH 'camden'").fetchall()
        self.assertEqual(hits, [('Camden Town',)])

    def test_the_whole_chain_from_the_addresses_built_on_the_openstreetmap_tool(self):
        if not HAVE_OSMIUM:
            self.skipTest('pyosmium is not installed')
        pbf = self.dir / 'x.osm.pbf'
        write_pbf(pbf, [(1, *WESTMINSTER, {'addr:housenumber': '10', 'addr:street': 'Downing Street', 'addr:postcode': 'SW1A 2AA'})])
        addr = self.dir / 'real-addr.sqlite'
        run('build_addresses_osm.py', pbf, addr, f'--bbox={BOX}')
        out = self.dir / 'chain.sqlite'
        run('build_places_osm.py', self.national(), addr, out, '--area', 'London')
        self.assertEqual(self.db(out).execute("SELECT count(*) FROM place WHERE name IN ('SW1A 2AA','SW1A')").fetchone()[0], 2)


class ToolDocsTests(unittest.TestCase):
    def test_no_tool_documents_a_negative_bbox_with_a_space(self):
        # argparse reads '--bbox -6.57,...' as a flag and fails; '--bbox=-6.57,...' is the form that works
        for path in sorted(TOOLS.glob('*.py')):
            with self.subTest(tool=path.name):
                self.assertIsNone(__import__('re').search(r'--bbox\s+-\d', path.read_text(encoding='utf-8')))

    def test_build_map_accepts_the_documented_negative_box(self):
        r = subprocess.run([sys.executable, '-B', str(TOOLS / 'build_map.py'), 'missing.gpkg', 'out.sqlite', f'--bbox={BOX}'],
                           cwd=tempfile.gettempdir(), capture_output=True, text=True)
        self.assertNotIn('expected one argument', r.stderr)     # it fails later, on the missing file, not on the box


def gpkg_geom(kind, coords, envelope=True):
    """A GeoPackage geometry blob: a point, a line or a one-ring polygon, with or without the header's envelope."""
    if kind == 'point':
        wkb = struct.pack('<BI', 1, 1) + struct.pack('<2d', *coords[0])
    elif kind == 'line':
        wkb = struct.pack('<BII', 1, 2, len(coords)) + b''.join(struct.pack('<2d', *c) for c in coords)
    else:
        wkb = struct.pack('<BIII', 1, 3, 1, len(coords)) + b''.join(struct.pack('<2d', *c) for c in coords)
    xs, ys = [c[0] for c in coords], [c[1] for c in coords]
    if envelope:
        return b'GP' + bytes([0, 0b011]) + struct.pack('<i', 4326) + struct.pack('<4d', min(xs), max(xs), min(ys), max(ys)) + wkb
    return b'GP' + bytes([0, 0b001]) + struct.pack('<i', 4326) + wkb


@unittest.skipUnless(HAVE_OSMIUM, 'pyosmium is not installed')
class StandaloneRebuildTests(Temp):
    """tools/build_*_osm.py write their output through a temporary file, so a failed rebuild cannot destroy the last one."""

    def output_with_history(self):
        out = self.dir / 'atlas.sqlite'
        out.write_bytes(b'the last good atlas')
        return out

    def test_a_missing_input_leaves_the_previous_output_untouched(self):
        out = self.output_with_history()
        r = subprocess.run([sys.executable, '-B', str(TOOLS / 'build_atlas_osm.py'), str(self.dir / 'missing.osm.pbf'),
                            str(out), '--bbox=0,51,1,52'], capture_output=True, text=True)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('no such file', r.stderr)
        self.assertEqual(out.read_bytes(), b'the last good atlas')
        self.assertEqual([p.name for p in self.dir.iterdir() if 'building' in p.name], [])

    def test_the_same_for_the_place_finder_and_the_crops(self):
        """Both also wrote their output before reading the input, so both are checked on the same failure."""
        missing = str(self.dir / 'missing.osm.pbf')
        for script in ('build_places_osm.py', 'build_crops_osm.py'):
            with self.subTest(script=script):
                out = self.output_with_history()
                if script.startswith('build_places'):        # national, addresses, out, --area
                    argv = [missing, str(self.dir / 'missing.sqlite'), str(out), '--area', 'X']
                else:                                        # src, out, --bbox
                    argv = [missing, str(out), '--bbox=0,51,1,52']
                r = subprocess.run([sys.executable, '-B', str(TOOLS / script), *argv], capture_output=True, text=True)
                self.assertNotEqual(r.returncode, 0)
                self.assertIn('no such file', r.stderr)
                self.assertEqual(out.read_bytes(), b'the last good atlas', r.stderr[-300:])


    def test_each_attempt_owns_its_temporary_file_and_only_a_finished_one_is_promoted(self):
        """Two runs of one builder must not share a temporary path: the first to finish would promote a file the second is
        still writing. And the live file is replaced only by a database that opens and holds its table."""
        import build_atlas_osm, build_crops_osm, build_places_osm
        for tool, table in ((build_atlas_osm, 'resource'), (build_crops_osm, 'resource'), (build_places_osm, 'place')):
            with self.subTest(tool=tool.__name__):
                out = Path('/tmp/example/atlas.sqlite')
                tmp = tool.temp_for(out)
                self.assertEqual(tmp.name, f'atlas.sqlite.building.{os.getpid()}')   # this attempt, not a shared name
                self.assertNotEqual(tmp, out)
                empty = self.dir / f'empty-{tool.__name__}.sqlite'                   # a file with no table in it
                empty.write_bytes(b'')
                self.assertFalse(tool.finished(empty, table))
                good = self.dir / f'good-{tool.__name__}.sqlite'
                db = sqlite3.connect(good); db.executescript(f'CREATE TABLE {table}(id INTEGER)'); db.close()
                self.assertTrue(tool.finished(good, table))


class MapCutTests(Temp):
    """build_map.py --bbox keeps only features that meet the box, whether or not the GeoPackage header carries an envelope."""

    def gpkg(self):
        path = self.dir / 'x.gpkg'
        db = sqlite3.connect(path)
        for table, extra in [('water_a', ''), ('natural_a', ''), ('landuse_a', ''), ('protected_areas_a', ''), ('waterways', ''), ('railways', ''),
                             ('roads', ', ref TEXT'), ('buildings_a', ''), ('places', ', population TEXT'), ('pois', ''), ('pois_a', ''),
                             ('natural', '')]:
            db.execute(f'CREATE TABLE gis_osm_{table}_free(geom BLOB, fclass TEXT, name TEXT{extra})')

        def insert(table, extra_col, row):
            marks = ','.join('?' * len(row))
            db.execute(f'INSERT INTO gis_osm_{table}_free(geom, fclass, name{extra_col}) VALUES ({marks})', row)

        london, far = (-0.1276, 51.5034), EXETER
        line = lambda lon, lat, d=0.01: [(lon, lat), (lon + d, lat + d)]
        insert('roads', ', ref', (gpkg_geom('line', line(*london)), 'primary', 'In Box Road', ''))
        insert('roads', ', ref', (gpkg_geom('line', line(*far)), 'primary', 'Far Road', ''))
        insert('roads', ', ref', (gpkg_geom('line', line(*london), envelope=False), 'primary', 'In Box No Envelope', ''))
        insert('roads', ', ref', (gpkg_geom('line', line(*far), envelope=False), 'primary', 'Far No Envelope', ''))
        insert('roads', ', ref', (gpkg_geom('line', [(-0.40, 51.50), (-0.20, 51.50)]), 'primary', 'Crosses The Edge', ''))   # starts outside, ends inside
        insert('places', ', population', (gpkg_geom('point', [london]), 'town', 'Camden Town', '0'))
        insert('places', ', population', (gpkg_geom('point', [far]), 'town', 'Exeter', '0'))
        insert('pois', '', (gpkg_geom('point', [london]), 'pharmacy', 'Boots'))
        insert('pois', '', (gpkg_geom('point', [far]), 'pharmacy', 'Far Pharmacy'))
        db.commit()
        db.close()
        return path

    def names(self, out):
        db = self.db(out)
        feats = {n for (n,) in db.execute('SELECT name FROM feat WHERE name IS NOT NULL')}
        return feats, {n for (n,) in db.execute('SELECT name FROM poi')}, dict(db.execute('SELECT key, value FROM meta'))

    def test_the_box_keeps_what_meets_it_and_drops_the_rest(self):
        out = self.dir / 'cut.sqlite'
        run('build_map.py', self.gpkg(), out, f'--bbox={BOX}', '--source', 'test source', '--as-of', '2026-11-17T02:05:48Z')
        feats, pois, meta = self.names(out)
        self.assertEqual(feats, {'In Box Road', 'In Box No Envelope', 'Crosses The Edge', 'Camden Town'})
        self.assertEqual(pois, {'Boots'})
        self.assertEqual((meta['source'], meta['data_as_of'], meta['bounds']), ('test source', '2026-11-17T02:05:48Z', BOX))

    def test_without_a_box_everything_is_kept(self):
        out = self.dir / 'all.sqlite'
        run('build_map.py', self.gpkg(), out)
        feats, pois, meta = self.names(out)
        self.assertEqual(feats, {'In Box Road', 'Far Road', 'In Box No Envelope', 'Far No Envelope', 'Crosses The Edge', 'Camden Town', 'Exeter'})
        self.assertEqual(pois, {'Boots', 'Far Pharmacy'})
        self.assertIn('socal', meta['source'].lower())          # the Southern California defaults, unchanged


class LakeTests(Temp):
    def lakes(self, env):
        import build_water
        db = sqlite3.connect(self.dir / 'national.sqlite')
        db.execute('CREATE TABLE feat(id INTEGER PRIMARY KEY, layer TEXT, cls TEXT, name TEXT, minz INTEGER, geom BLOB)')
        lon, lat, d = -2.5, 51.0, 0.02
        outer = square(lon, lat, d)
        island = [(lon + d / 2 + 0.002 * math.cos(a / 15 * math.pi), lat + d / 2 + 0.002 * math.sin(a / 15 * math.pi)) for a in range(31)]
        fragment = square(lon + 0.005, lat + 0.005, 0.002)
        # the fragment is stored first; the lake's own outline lists the island (more points) before the outline itself
        db.execute("INSERT INTO feat(layer, cls, name, geom) VALUES ('water', 'water', 'Test Lake', ?)", (build_water.pack([fragment]),))
        db.execute("INSERT INTO feat(layer, cls, name, geom) VALUES ('water', 'water', 'Test Lake', ?)", (build_water.pack([island, outer]),))
        db.commit()
        db.close()
        run('build_water.py', 'osm', env={'LASTBOOK_GEO': self.dir, **env})
        return self.db(self.dir / 'water.sqlite').execute("SELECT name, kind, detail FROM resource WHERE origin='osm'").fetchall()

    def test_a_lake_is_measured_by_its_outline_not_its_island_and_counted_once(self):
        rows = self.lakes({'LASTBOOK_UNITS': 'metric'})
        self.assertEqual([(r[0], r[1]) for r in rows], [('Test Lake', 'lake')])        # the fragment is a duplicate of the bigger outline
        ha = json.loads(rows[0][2])['area_ha']
        self.assertTrue(300 < ha < 325, ha)            # 0.02 degrees square at 51 N is about 1.4 km by 2.2 km, 311 ha (the island's ring read 0.1 ha)

    def test_the_same_lake_in_acres_when_the_map_set_is_not_metric(self):
        rows = self.lakes({'LASTBOOK_UNITS': ''})
        detail = json.loads(rows[0][2])
        self.assertTrue(740 < detail['area_acres'] < 800, detail)
        self.assertNotIn('area_ha', detail)


@unittest.skip("tests server.py map-set paths, which land with the map-set half of the change, not with the builders")
class ServerUkPathTests(Temp):
    """server.places() and water_places() on a UK map set: postcodes in any form, kilometres, 'United Kingdom'."""

    def setUp(self):
        super().setUp()
        if not HAVE_OSMIUM:
            self.skipTest('pyosmium is not installed')
        import server
        self.server = server
        run('build_places_osm.py', national_fixture(self.dir), addresses_fixture(self.dir), self.dir / 'places.sqlite', '--area', 'London')
        pbf = self.dir / 'dam.osm.pbf'
        write_pbf(pbf, [(1, -0.20, 51.45, {}), (2, -0.19, 51.45, {})], [(1000, [1, 2], {'waterway': 'dam', 'name': 'Long Dam'})])
        run('build_water.py', 'dams-osm', pbf, BOX, env={'LASTBOOK_GEO': self.dir})
        for name, value in [('HERE', self.dir), ('PLACEDB', self.dir / 'places.sqlite'), ('WATERDB', self.dir / 'water.sqlite'),
                            ('national_mapdb', lambda: None), ('home_area', lambda: None), ('pack_info', lambda: {})]:
            patcher = patch.object(server, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_a_postcode_is_found_with_or_without_the_space_in_any_case(self):
        for query in ('NW1 8AA', 'nw1 8aa', 'nw18aa', 'NW18AA'):
            with self.subTest(query=query):
                first = self.server.places(query)[0]
                self.assertEqual((first['name'], first['kind']), ('NW1 8AA', 'postcode'))

    def test_a_dam_on_a_metric_map_set_is_in_kilometres_in_the_united_kingdom(self):
        (self.dir / 'map-set.json').write_text(json.dumps({'name': 'GB-LON', 'files': {}, 'units': 'metric', 'country': 'GB'}), encoding='utf-8')
        hit = self.server.water_places('Long Dam', near=(50.45, -0.195))[0]
        self.assertEqual(hit['detail'], 'United Kingdom · 111 km away')

    def test_a_us_map_set_keeps_miles_and_the_united_states(self):
        hit = self.server.water_places('Long Dam', near=(50.45, -0.195))[0]
        self.assertEqual(hit['detail'], 'United States · 69 mi away')

    def test_the_map_set_file_is_read_once_until_it_changes(self):
        path = self.dir / 'map-set.json'
        path.write_text(json.dumps({'name': 'A', 'files': {}, 'country': 'GB', 'units': 'metric'}), encoding='utf-8')
        with patch.object(self.server, '_read_map_set_meta', wraps=self.server._read_map_set_meta) as read:
            for _ in range(5):
                self.assertEqual(self.server.map_set_meta()['country'], 'GB')
            self.assertEqual(read.call_count, 1)
            path.write_text(json.dumps({'name': 'B', 'files': {}, 'country': 'IE', 'units': 'metric', 'as_of': '1 Jan 2027'}), encoding='utf-8')
            self.assertEqual(self.server.map_set_meta()['country'], 'IE')
            self.assertEqual(read.call_count, 2)
            path.unlink()
            self.assertEqual(self.server.map_set_meta(), {})


@unittest.skip("tests server.py map-set paths, which land with the map-set half of the change, not with the builders")
class LakeRankingTests(Temp):
    def test_a_bigger_lake_ranks_first_on_a_metric_map_set(self):
        import build_water, server
        db = sqlite3.connect(self.dir / 'national.sqlite')
        db.execute('CREATE TABLE feat(id INTEGER PRIMARY KEY, layer TEXT, cls TEXT, name TEXT, minz INTEGER, geom BLOB)')
        # the small one is stored first, so on equal scores it would come first
        for name, lon, size in (('Mere Small', -2.5, 0.002), ('Mere Big', -1.5, 0.02)):
            db.execute("INSERT INTO feat(layer, cls, name, geom) VALUES ('water', 'water', ?, ?)", (name, build_water.pack([square(lon, 51.0, size)])))
        db.commit()
        db.close()
        run('build_water.py', 'osm', env={'LASTBOOK_GEO': self.dir, 'LASTBOOK_UNITS': 'metric'})
        (self.dir / 'map-set.json').write_text(json.dumps({'name': 'GB-SW', 'files': {}, 'units': 'metric', 'country': 'GB'}), encoding='utf-8')
        with patch.object(server, 'WATERDB', self.dir / 'water.sqlite'), patch.object(server, 'HERE', self.dir):
            names = [r['name'] for r in server.water_places('mere')]
        self.assertEqual(names[:2], ['Mere Big', 'Mere Small'])


class RegionDriverTests(Temp):
    """build_region.py is run with its sub-builders replaced by a recorder, so it checks order, arguments and the map-set file."""
    FILES = {'map': 'derived/geo/national.sqlite', 'terrain': 'derived/geo/terrain.sqlite', 'water': 'derived/geo/water.sqlite',
             'crops': 'derived/geo/crops.sqlite', 'atlas': 'library-data/geography/resources/atlas.sqlite',
             'heights': 'derived/geo/buildings.sqlite', 'places': 'derived/geo/places.sqlite'}

    def generation(self, folder, payload=b'build', declared='derived/geo/water.sqlite'):
        """A folder that verifies: a readable manifest declaring a file that is really there at the declared size."""
        (folder / declared).parent.mkdir(parents=True, exist_ok=True)
        (folder / declared).write_bytes(payload)
        (folder / 'map-set.json').write_text(
            json.dumps({'name': folder.name, 'files': {declared: len(payload)}}), encoding='utf-8')
        return folder

    def build(self, code='GB-SW', fail_at=None):
        import build_region
        calls = []
        out = self.dir / 'regions' / code
        work = build_region.staging(self.dir / 'regions', code)      # its own folder per run

        def fake(label, args, env=None):
            calls.append((label, [str(a) for a in args], env or {}))
            if fail_at == label:
                raise SystemExit(f'{label} failed')
            if label in self.FILES:
                f = work / self.FILES[label]
                f.parent.mkdir(parents=True, exist_ok=True)
                if label == 'terrain':      # a real database with a tile in it: the driver refuses an empty or unreadable one
                    db = sqlite3.connect(f)
                    db.executescript("CREATE TABLE tile(z INT, x INT, y INT, png BLOB); INSERT INTO tile VALUES (12,1,1,x'00')")
                    db.commit(); db.close()
                else:
                    f.write_bytes(b'x' * 10)

        with patch.object(build_region, 'run', fake):
            build_region.build(code, self.dir / 'src', self.dir / 'regions', '2026-11-17T02:05:48Z', '17 Nov 2026', '4')
        return calls, out

    def test_the_builders_run_in_order(self):
        calls, _ = self.build()
        self.assertEqual([c[0] for c in calls], ['map', 'addresses', 'terrain', 'water', 'dams', 'crops', 'atlas', 'heights', 'places'])

    def test_the_box_comes_from_the_proposal_and_a_negative_west_stays_attached_to_its_flag(self):
        calls, _ = self.build('GB-SW')
        boxes = {r['code']: r['bbox']['padded_0_15'] for r in json.loads((REPO / 'docs/regions-uk-proposed.json').read_text(encoding='utf-8'))['regions']}
        want = ','.join(str(v) for v in boxes['GB-SW'])
        self.assertLess(boxes['GB-SW'][0], 0)
        self.assertIn(f'--bbox={want}', calls[0][1])
        self.assertIn(f'--bbox={want}', calls[1][1])

    def test_each_builder_is_pointed_at_this_regions_folder(self):
        calls, final = self.build('GB-LON')
        import build_region
        out = build_region.staging(final.parent, 'GB-LON')    # builders write here, and the result is moved over the region's folder at the end
        by = {c[0]: c for c in calls}
        self.assertEqual(by['terrain'][2]['LASTBOOK_TERRAIN_OUT'], str(out / 'derived/geo/terrain.sqlite'))
        self.assertEqual(by['terrain'][2]['LASTBOOK_TERRAIN_SRC'], str(self.dir / 'src' / 'dem'))
        self.assertIn('4', by['terrain'][1])                                    # the worker count
        self.assertEqual(by['water'][2], {'LASTBOOK_GEO': str(out / 'derived/geo'), 'LASTBOOK_UNITS': 'metric'})
        self.assertEqual(by['addresses'][1][2], str(out / 'derived/geo/addresses/GB-LON.sqlite'))
        self.assertEqual(by['places'][1][-2:], ['--area', 'London'])

    def test_the_map_set_file_says_metric_gb_and_lists_every_file_with_its_size(self):
        _, out = self.build()
        m = json.loads((out / 'map-set.json').read_text(encoding='utf-8'))
        self.assertEqual((m['name'], m['units'], m['country'], m['as_of']), ('GB-SW', 'metric', 'GB', '17 Nov 2026'))
        self.assertIn('Copernicus', m['credit'])
        self.assertEqual(len(m['files']), 9)
        self.assertEqual(m['bytes'], sum(m['files'].values()))
        self.assertEqual(m['files']['derived/geo/water.sqlite'], 10)
        self.assertEqual(self.db(out / 'derived/geo/map.sqlite').execute('SELECT count(*) FROM feat').fetchone()[0], 0)
        self.assertEqual((out / 'derived/geo/national-status.json').read_text(encoding='utf-8'), '{"state":"complete"}')

    def stale_region(self):
        out = self.dir / 'regions' / 'GB-SW'
        stale = ['derived/geo/terrain.sqlite', 'derived/geo/terrain.sqlite-wal', 'derived/geo/water.sqlite', 'derived/geo/addresses/GB-SW.sqlite',
                 'library-data/geography/resources/atlas.sqlite', 'map-set.json']
        for f in stale:
            (out / f).parent.mkdir(parents=True, exist_ok=True)
            (out / f).write_bytes(b'stale')
        (out / 'notes.txt').write_text('mine', encoding='utf-8')
        return out, stale

    def test_a_rerun_replaces_the_files_of_an_earlier_run_and_leaves_the_rest(self):
        out, stale = self.stale_region()
        self.build('GB-SW')
        import build_region
        self.assertEqual(build_region.terrain_tiles(out / 'derived/geo/terrain.sqlite'), 1)   # the new database, not the old 'stale' file
        self.assertEqual((out / 'derived/geo/water.sqlite').read_bytes(), b'x' * 10)
        self.assertNotEqual((out / 'map-set.json').read_bytes(), b'stale')
        self.assertFalse((out / 'derived/geo/terrain.sqlite-wal').exists())                  # an old journal is not left beside a new file
        self.assertEqual((out / 'notes.txt').read_text(encoding='utf-8'), 'mine')            # nothing else in the folder was touched
        self.assertEqual([p.name for p in (self.dir / 'regions').glob('GB-SW.building*')], [])   # this run's own folder is gone

    def test_a_failed_run_leaves_the_earlier_output_alone(self):
        out, stale = self.stale_region()
        with self.assertRaises(SystemExit):
            self.build('GB-SW', fail_at='terrain')
        for f in stale:
            with self.subTest(file=f):
                self.assertEqual((out / f).read_bytes(), b'stale')
        self.assertEqual((out / 'notes.txt').read_text(encoding='utf-8'), 'mine')

    def test_a_failure_during_the_swap_puts_the_earlier_build_back(self):
        """The review's fixture: the second file replacement fails. The region must not end up holding new files and an old
        map-set.json."""
        import build_region
        out, stale = self.stale_region()
        final, real, failed = out, os.replace, []

        def replace(src, dst, *a, **k):
            if Path(dst) == final and not failed:      # the staging -> region rename, once
                failed.append(src)
                raise OSError('injected: the second replacement failed')
            return real(src, dst, *a, **k)

        with patch.object(build_region.os, 'replace', replace):
            with self.assertRaises(OSError):
                self.build('GB-SW')
        self.assertEqual(len(failed), 1)
        for f in stale:
            with self.subTest(file=f):
                self.assertEqual((out / f).read_bytes(), b'stale')
        self.assertEqual((out / 'notes.txt').read_text(encoding='utf-8'), 'mine')
        leftovers = sorted(p.name for p in out.parent.iterdir() if '.building' in p.name or '.replaced' in p.name)
        self.assertEqual(leftovers, [])

    @unittest.skipUnless(HAVE_POSIX, 'the region lock needs fcntl (POSIX)')
    def test_a_note_survives_an_interruption_after_promotion(self):
        """The review's second fixture: interrupt while a pre-existing note is being preserved, after the new build is
        live. The note must not end up only in the backup, where the next run's recover() would delete it."""
        import build_region
        out, _ = self.stale_region()                       # has notes.txt
        real_copy, real_replace = shutil.copy2, os.replace

        def interrupt(path, *a, **k):
            if Path(path).name == 'notes.txt':
                raise KeyboardInterrupt('interrupted while preserving notes')
            return real_copy(path, *a, **k)

        def interrupt_move(src, dst, *a, **k):
            if Path(src).name == 'notes.txt':
                raise KeyboardInterrupt('interrupted while preserving notes')
            return real_replace(src, dst, *a, **k)

        with patch.object(build_region.shutil, 'copy2', interrupt), patch.object(build_region.os, 'replace', interrupt_move):
            with self.assertRaises(KeyboardInterrupt):
                self.build('GB-SW')
        build_region.recover(out.parent, 'GB-SW')          # what the next run does
        self.assertEqual((out / 'notes.txt').read_text(encoding='utf-8'), 'mine')
        leftovers = sorted(p.name for p in out.parent.iterdir() if '.building' in p.name or '.replaced' in p.name)
        self.assertEqual(leftovers, [])

    def test_a_note_ending_in_journal_is_kept_but_a_replaced_databases_journal_is_not(self):
        """The sidecar exclusion is for the databases this tool replaces. A person's own 'field-journal' is a note."""
        out, _ = self.stale_region()
        (out / 'field-journal').write_text('my notes', encoding='utf-8')
        (out / 'derived/geo/terrain.sqlite-wal').write_bytes(b'old journal')
        self.build('GB-SW')
        self.assertEqual((out / 'field-journal').read_text(encoding='utf-8'), 'my notes')
        self.assertFalse((out / 'derived/geo/terrain.sqlite-wal').exists())

    def test_a_missing_or_unreadable_terrain_database_fails_the_build(self):
        import build_region
        for name, write in (('missing', False), ('garbage', True)):
            with self.subTest(case=name):
                calls = []
                work = build_region.staging(self.dir / 'regions', 'GB-SW')

                def fake(label, args, env=None):
                    calls.append(label)
                    if label == 'terrain' and write:          # not a database at all
                        (work / 'derived/geo/terrain.sqlite').write_bytes(b'not a database')

                with patch.object(build_region, 'run', fake):
                    with self.assertRaises(SystemExit) as caught:
                        build_region.build('GB-SW', self.dir / 'src', self.dir / 'regions', '2026-11-17T02:05:48Z', 'Nov 2026', '4')
                self.assertIn('terrain database is missing or unreadable', str(caught.exception))
                self.assertEqual(calls[-1], 'terrain')
                for stale in (self.dir / 'regions').glob('GB-SW.building*'):
                    self.fail(f'left {stale.name} behind')

    def test_a_region_whose_terrain_wrote_no_tiles_fails_instead_of_shipping(self):
        """The terrain builder exits 0 when no DEM cell covers the box. A measured London build did that and reported a
        finished region with no relief, contours, spot heights or 3D at all."""
        import build_region
        calls = []
        out = self.dir / 'regions' / 'GB-SW'
        work = build_region.staging(self.dir / 'regions', 'GB-SW')

        def fake(label, args, env=None):
            calls.append(label)
            if label == 'terrain':                     # a real, empty terrain database: the silent case
                db = sqlite3.connect(work / 'derived/geo/terrain.sqlite')
                db.executescript('CREATE TABLE tile(z INT, x INT, y INT, png BLOB)')
                db.commit(); db.close()

        with patch.object(build_region, 'run', fake):
            with self.assertRaises(SystemExit) as caught:
                build_region.build('GB-SW', self.dir / 'src', self.dir / 'regions', '2026-11-17T02:05:48Z', '17 Nov 2026', '4')
        self.assertIn('terrain wrote no tiles', str(caught.exception))
        self.assertIn('n52w1', str(caught.exception))          # names the convention that goes wrong
        self.assertEqual(calls[-1], 'terrain')                 # it stops there, before paying for the rest
        self.assertFalse(out.exists())
        self.assertEqual([p.name for p in (self.dir / 'regions').glob('GB-SW.building*')], [])

    def test_a_second_run_for_the_same_region_stops_without_touching_the_first(self):
        import build_region
        out, stale = self.stale_region()
        regions = self.dir / 'regions'
        fd = build_region.lock_for(regions, 'GB-SW')      # what a first run holds for the whole build
        try:
            r = subprocess.run([sys.executable, '-B', str(TOOLS / 'build_region.py'), 'GB-SW', '--src', str(self.dir),
                                '--out', str(regions), '--as-of', '2026-11-17T02:05:48Z'], capture_output=True, text=True)
        finally:
            os.close(fd)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('already being built by another run', r.stderr)
        for f in stale:
            with self.subTest(file=f):
                self.assertEqual((out / f).read_bytes(), b'stale')
        self.assertEqual((out / 'notes.txt').read_text(encoding='utf-8'), 'mine')

    def test_a_run_killed_mid_swap_is_put_back_before_the_next_build(self):
        import build_region
        regions = self.dir / 'regions'
        dead = self.generation(regions / 'GB-SW.replaced.4242', b'earlier')
        (regions / 'GB-SW.building.4242').mkdir(parents=True)      # a killed run's scratch folder
        build_region.recover(regions, 'GB-SW')
        self.assertEqual((regions / 'GB-SW/derived/geo/water.sqlite').read_bytes(), b'earlier')
        self.assertTrue((regions / 'GB-SW/map-set.json').is_file())
        self.assertFalse(dead.exists())
        self.assertFalse((regions / 'GB-SW.building.4242').exists())
    def test_two_waiting_builds_and_no_region_stop_without_deleting_either(self):
        """Two verified backups and no live region: nothing says which is current, so both are kept and the run stops."""
        import build_region
        regions = self.dir / 'regions'
        self.generation(regions / 'GB-SW.replaced.11', b'first')
        self.generation(regions / 'GB-SW.replaced.22', b'second')
        with self.assertRaises(SystemExit) as caught:
            build_region.recover(regions, 'GB-SW')
        message = str(caught.exception)
        self.assertIn('2 waiting builds verify complete', message)
        self.assertEqual((regions / 'GB-SW.replaced.11/derived/geo/water.sqlite').read_bytes(), b'first')
        self.assertEqual((regions / 'GB-SW.replaced.22/derived/geo/water.sqlite').read_bytes(), b'second')
        self.assertFalse((regions / 'GB-SW').exists())
    def test_a_symlink_or_empty_directory_stops_the_build_before_it_starts(self):
        """A whole-folder swap cannot carry either across, so the region is left as it is rather than losing them."""
        import build_region
        for case in ('symlink', 'empty directory'):
            with self.subTest(case=case):
                out, stale = self.stale_region()
                if case == 'symlink':
                    (out / 'shortcut').symlink_to(self.dir / 'src')
                else:
                    (out / 'empty').mkdir()
                calls = []
                with patch.object(build_region, 'run', lambda *a, **k: calls.append(a)):
                    with self.assertRaises(SystemExit) as caught:
                        build_region.build('GB-SW', self.dir / 'src', self.dir / 'regions', '2026-11-17T02:05:48Z', 'Nov 2026', '4')
                self.assertIn('cannot carry across', str(caught.exception))
                self.assertEqual(calls, [])                        # stopped before any builder ran
                for f in stale:
                    self.assertEqual((out / f).read_bytes(), b'stale')
                self.assertEqual((out / 'notes.txt').read_text(encoding='utf-8'), 'mine')

    def test_recovery_keeps_the_backup_when_a_declared_file_is_missing(self):
        """The review's case: a readable map-set.json, one declared file removed, and a complete previous generation beside
        it. The manifest alone must not be taken as proof the generation is whole."""
        import build_region
        regions = self.dir / 'regions'
        live = self.generation(regions / 'GB-SW', b'half a database', declared='derived/geo/terrain.sqlite')
        (live / 'derived/geo/terrain.sqlite').unlink()                  # declared, now missing
        self.generation(regions / 'GB-SW.replaced.88', b'the complete build')
        build_region.recover(regions, 'GB-SW')
        self.assertEqual((regions / 'GB-SW/derived/geo/water.sqlite').read_bytes(), b'the complete build')
        self.assertFalse((regions / 'GB-SW/derived/geo/terrain.sqlite').exists())
        kept = [p for p in regions.iterdir() if '.partial.' in p.name]
        self.assertEqual(len(kept), 1, 'the remains should be kept, not deleted')
        self.assertTrue((kept[0] / 'map-set.json').is_file())           # the manifest that fooled the old check, kept
    def test_a_verified_region_is_left_alone(self):
        import build_region
        regions = self.dir / 'regions'
        self.generation(regions / 'GB-SW', b'whole')
        build_region.recover(regions, 'GB-SW')
        self.assertEqual((regions / 'GB-SW/derived/geo/water.sqlite').read_bytes(), b'whole')
        self.assertEqual([p.name for p in regions.iterdir() if '.partial.' in p.name], [])

    def test_recovery_leaves_everything_when_no_generation_verifies(self):
        """If nothing verifies, deleting anything risks the only copy: stop and say so."""
        import build_region
        regions = self.dir / 'regions'
        live = self.generation(regions / 'GB-SW', b'half', declared='derived/geo/terrain.sqlite')
        (live / 'derived/geo/terrain.sqlite').unlink()
        half = self.generation(regions / 'GB-SW.replaced.99', b'also half', declared='derived/geo/crops.sqlite')
        (half / 'derived/geo/crops.sqlite').unlink()
        with self.assertRaises(SystemExit) as caught:
            build_region.recover(regions, 'GB-SW')
        self.assertIn('no generation verifies', str(caught.exception))
        self.assertTrue((regions / 'GB-SW/map-set.json').is_file())
        self.assertTrue((regions / 'GB-SW.replaced.99/map-set.json').is_file())
        self.assertEqual([p.name for p in regions.iterdir() if '.partial.' in p.name], [])
    def test_recovery_keeps_the_only_backup_when_the_region_is_an_empty_folder(self):
        """An empty region folder is not a verified generation: the backup is the only copy."""
        import build_region
        regions = self.dir / 'regions'
        (regions / 'GB-SW').mkdir(parents=True)
        self.generation(regions / 'GB-SW.replaced.77', b'only copy')
        build_region.recover(regions, 'GB-SW')
        self.assertEqual((regions / 'GB-SW/derived/geo/water.sqlite').read_bytes(), b'only copy')
        self.assertFalse((regions / 'GB-SW.replaced.77').exists())
    def test_each_run_builds_in_its_own_folder(self):
        import build_region
        regions = self.dir / 'regions'
        self.assertNotEqual(build_region.staging(regions, 'GB-SW'), build_region.staging(regions, 'GB-LON'))
        self.assertIn(str(os.getpid()), build_region.staging(regions, 'GB-SW').name)

    def test_an_unknown_region_code_is_refused_before_anything_runs(self):
        r = subprocess.run([sys.executable, '-B', str(TOOLS / 'build_region.py'), 'GB-XX', '--src', str(self.dir), '--out', str(self.dir / 'o'),
                            '--as-of', '2026-11-17T02:05:48Z'], capture_output=True, text=True)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('unknown region code GB-XX', r.stderr)
        self.assertFalse((self.dir / 'o').exists())

    def test_every_code_has_a_box_and_a_name(self):
        import build_region
        codes = {r['code'] for r in json.loads((REPO / 'docs/regions-uk-proposed.json').read_text(encoding='utf-8'))['regions']}
        self.assertTrue(set(build_region.NAMES) <= codes)


if __name__ == '__main__':
    unittest.main()
