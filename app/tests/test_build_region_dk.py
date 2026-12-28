"""Offline Denmark map, place search, Setup and rebuild checks."""
import hashlib
import io
import json
import sqlite3
import struct
import tempfile
import unittest
import zipfile
from contextlib import ExitStack, closing, redirect_stderr, redirect_stdout
from dataclasses import asdict, replace
from pathlib import Path
from unittest.mock import Mock, patch

from engine.setup import install
from tools import build_region_dk as dk


ADDRESSES = """x,y,number,street,unit,postcode,city,district,region
724000,6176000,1,Rådhuspladsen,,1550,København V,,Region Hovedstaden
724100,6177000,20,Nørrebrogade,2 tv,2200,København N,,Region Hovedstaden
724100,6177000,20,Nørrebrogade,2 th,2200,København N,,Region Hovedstaden
500000,6200000,1,Prøvevej,,7330,Brande,,Region Midtjylland
"""


def geopackage(path):
    # GeoPackageBinary header, EPSG:4326, then little-endian WKB.
    header = struct.pack('<2sBBi', b'GP', 0, 1, 4326)
    point = header + struct.pack('<BIdd', 1, 1, 12.57, 55.68)
    line = header + struct.pack('<BII4d', 1, 2, 2, 12.57, 55.68, 12.58, 55.69)
    polygon = header + struct.pack('<BIII8d', 1, 3, 1, 4, 12.57, 55.68, 12.58, 55.68, 12.58, 55.69, 12.57, 55.68)
    with closing(sqlite3.connect(path)) as db, db:
        for layer in ('water_a', 'natural_a', 'landuse_a', 'protected_areas_a', 'waterways', 'railways',
                      'roads', 'buildings_a', 'places', 'pois', 'pois_a', 'natural'):
            db.execute(f'CREATE TABLE gis_osm_{layer}_free(fid INTEGER PRIMARY KEY,geom,fclass,name,population,ref)')
        db.execute("INSERT INTO gis_osm_water_a_free(geom,fclass) VALUES (?, 'lake')", (polygon,))
        db.execute("INSERT INTO gis_osm_buildings_a_free(geom,fclass) VALUES (?, 'house')", (polygon,))
        db.execute("INSERT INTO gis_osm_roads_free(geom,fclass) VALUES (?, 'residential')", (line,))
        db.executemany('INSERT INTO gis_osm_places_free(geom,fclass,name) VALUES (?,?,?)', [
            (point, 'national_capital', 'København'), (point, 'city', 'Aarhus'), (point, 'town', 'Ærøskøbing'),
            (point, 'suburb', 'Østerbro'), (point, 'suburb', 'Nørrebro')])
        db.executemany('INSERT INTO gis_osm_pois_free(geom,fclass,name) VALUES (?,?,?)', [
            (point, 'pharmacy', 'Søapoteket'), (point, 'shelter', 'Busstop')])


def pin(directory, source, member, payload):
    path = directory / source.name
    with zipfile.ZipFile(path, 'w') as archive:
        archive.writestr(member, payload)
    return replace(source, size=path.stat().st_size, sha256=hashlib.sha256(path.read_bytes()).hexdigest())


def contents(directory):
    return {f.relative_to(directory): f.read_bytes() for f in directory.rglob('*') if f.is_file()}


class Denmark(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.source = self.root / 'source'
        self.source.mkdir()
        self.data = self.root / 'data'
        self.archive = self.root / 'Lastbook-Map-DK.zip'
        self.catalog = self.root / 'manifest-v1.json'
        gpkg = self.root / 'denmark.gpkg'
        geopackage(gpkg)
        self.enterContext(patch.object(dk, 'OSM', pin(self.source, dk.OSM, gpkg.name, gpkg.read_bytes())))
        self.enterContext(patch.object(dk, 'DAR', pin(self.source, dk.DAR, 'dk_addresses.csv', ADDRESSES)))
        self.enterContext(patch('urllib.request.urlopen', side_effect=AssertionError('unexpected network access')))
        self.log = self.enterContext(redirect_stdout(io.StringIO()))

    def published(self):
        return contents(self.data), self.archive.read_bytes(), self.catalog.read_bytes()

    def test_setup_round_trip_and_reproducibility(self):
        dk.build(self.root)
        original = self.published()
        dk.build(self.root)
        self.assertEqual(self.published(), original)
        self.assertTrue(self.log.getvalue().isascii())
        entry, = json.loads(self.catalog.read_bytes())['maps']
        self.assertEqual(entry['id'], 'DK')
        archive, = entry['files']
        self.assertEqual(archive['name'], self.archive.name)
        self.assertEqual(archive['size'], self.archive.stat().st_size)
        self.assertEqual(archive['sha256'], hashlib.sha256(self.archive.read_bytes()).hexdigest())
        lib = install.unpack(self.archive, self.root / 'setup', entry['installed_bytes'], Mock(),
                             lambda *_: None, allowed=install.map_member)
        receipt = install.check_map(lib)
        self.assertEqual(receipt['name'], 'DK')
        self.assertEqual(receipt['country'], 'DK')
        self.assertEqual(receipt['title'], 'Denmark')
        self.assertEqual(receipt['data_as_of'], dk.OSM.date)
        self.assertEqual(receipt['sources'], {'osm': asdict(dk.OSM), 'dar': asdict(dk.DAR)})
        for credit in ('OpenStreetMap', 'ODbL 1.0', 'DAR', 'CC BY 4.0'):
            self.assertIn(credit, receipt['credit'])
        files = contents(lib)
        self.assertEqual(set(files), {Path(p) for p in receipt['files']} | {Path('map-set.json')})
        self.assertEqual(sum(map(len, files.values())), entry['installed_bytes'])
        for rel, data in files.items():
            self.assertEqual(data, (self.data / rel).read_bytes())
        geo = lib / 'derived/geo'
        for name in ('map', 'national', 'places'):
            with closing(sqlite3.connect(geo / f'{name}.sqlite')) as db:
                self.assertEqual(db.execute('PRAGMA integrity_check').fetchall(), [('ok',)])
        with closing(sqlite3.connect(geo / 'national.sqlite')) as db:
            layers = db.execute('SELECT DISTINCT layer FROM feat JOIN feat_idx USING(id)').fetchall()
            self.assertEqual(set(layers), {('road',), ('water',), ('bldg',), ('place',)})
            self.assertEqual(db.execute('SELECT cls FROM poi').fetchall(), [('pharmacy',)])

    def test_finder_returns_danish_names_for_local_and_ascii_queries(self):
        dk.build(self.root)
        with closing(sqlite3.connect(self.data / 'derived/geo/places.sqlite')) as db:
            # The central meridian of UTM zone 32N is 9 degrees east.
            self.assertEqual(db.execute("SELECT lon FROM place WHERE name='Prøvevej'").fetchall(), [(9.0,)])
            for name, queries in (
                ('København', ('København', 'Koebenhavn', 'Kobenhavn')),
                ('Aarhus', ('Aarhus',)),
                ('Århus', ('Århus', 'Arhus')),
                ('Ærøskøbing', ('Ærøskøbing', 'Aeroeskoebing', 'Aeroskobing', 'Aroskobing')),
                ('Østerbro', ('Østerbro', 'Oesterbro', 'Osterbro')),
                ('Nørrebro', ('Nørrebro', 'Noerrebro', 'Norrebro')),
                ('Søapoteket', ('Søapoteket', 'Soeapoteket')),
                ('Rådhuspladsen', ('Rådhuspladsen', 'Raadhuspladsen', 'Radhuspladsen')),
                ('Nørrebrogade', ('Nørrebrogade', 'Noerrebrogade 2200', 'Norrebrogade Kobenhavn')),
                ('2200', ('2200',)),
            ):
                for query in queries:
                    with self.subTest(query=query):
                        match = ' AND '.join(f'"{word}"*' for word in query.split())
                        rows = db.execute('SELECT p.name FROM place_fts f JOIN place p ON p.id=f.rowid '
                                          'WHERE place_fts MATCH ? ORDER BY p.rank,bm25(place_fts)', (match,))
                        self.assertEqual([row[0] for row in rows].count(name), 1)

    def test_city_is_not_hidden_by_twenty_literal_street_prefixes(self):
        import server
        streets = ''.join(f'724000,6176000,1,Århusvej {n},,1550,København V,,Region Hovedstaden\n'
                          for n in range(25))
        with patch.object(dk, 'DAR', pin(self.source, dk.DAR, 'dk_addresses.csv', ADDRESSES + streets)):
            dk.build(self.root)
        with patch.object(server, 'HERE', self.data), patch.object(server, 'PLACEDB', self.data / dk.GEO / 'places.sqlite'), \
                patch.object(server, 'WATERDB', self.data / 'no-water.sqlite'), patch.object(server, 'home_area', return_value=None), \
                patch.object(server, 'national_mapdb', return_value=None), patch.object(server, 'pack_info', return_value=None):
            city = server.places('Aarhus')[0]
            for spelling in ('Århus', 'Arhus'):
                other = server.places(spelling)[0]
                self.assertEqual((other['kind'], other['name']), ('city', 'Århus'))
                self.assertEqual((city['lat'], city['lon']), (other['lat'], other['lon']))

    def test_damaged_and_wrong_hash_sources_are_refused(self):
        dk.build(self.root)
        previous = self.published()
        for source in (dk.OSM, dk.DAR):
            path = self.source / source.name
            good = path.read_bytes()
            for bad in (good[:-1], bytes([good[0] ^ 1]) + good[1:]):
                with self.subTest(name=path.name, size=len(bad)):
                    path.write_bytes(bad)
                    with self.assertRaises(ValueError):
                        dk.build(self.root)
                    self.assertEqual(self.published(), previous)
            path.write_bytes(good)

    def test_database_and_zip_failures_keep_all_outputs(self):
        dk.build(self.root)
        previous = self.published()
        for step in ('build_databases', 'pack_map'):
            with self.subTest(step=step), patch.object(dk, step, side_effect=OSError(step)):
                with self.assertRaisesRegex(OSError, step):
                    dk.build(self.root)
                self.assertEqual(self.published(), previous)
                dk.check(self.root)

    def test_refuses_to_replace_a_desktop_library(self):
        dk.build(self.root)
        library = self.data / 'library-data'
        library.mkdir()
        (library / 'catalog.json').write_bytes(b'[]')
        previous = self.published()
        with self.assertRaises(ValueError):
            dk.build(self.root)
        self.assertEqual(self.published(), previous)

    def test_valid_same_size_database_that_disagrees_with_zip_is_not_published(self):
        dk.build(self.root)
        previous = self.published()
        pack = dk.pack_map

        def change_after_packing(*args, **kwargs):
            entry = pack(*args, **kwargs)
            path = self.root / 'build.new/data/derived/geo/places.sqlite'
            size = path.stat().st_size
            with closing(sqlite3.connect(path)) as db:
                db.execute('PRAGMA user_version=12345')
            self.assertEqual(path.stat().st_size, size)
            return entry

        with patch.object(dk, 'pack_map', change_after_packing):
            with self.assertRaises((ValueError, install.Refused)):
                dk.build(self.root)
        self.assertEqual(self.published(), previous)

    def test_partial_swaps_restore_the_previous_generation(self):
        dk.build(self.root)
        previous = self.published()
        # A visibly different second generation catches mixed old and new artifacts.
        new = pin(self.source, dk.DAR, 'dk_addresses.csv', ADDRESSES.replace('Nørrebrogade', 'Andenvej'))
        move = Path.replace
        for output in (self.data, self.archive, self.catalog):
            def fail_swap(src, dst):
                if src == self.root / 'build.new' / output.name and dst == output:
                    raise OSError('injected swap failure')
                return move(src, dst)

            with self.subTest(output=output.name):
                with patch.object(dk, 'DAR', new), patch.object(Path, 'replace', fail_swap):
                    with self.assertRaisesRegex(OSError, 'injected swap failure'):
                        dk.build(self.root)
                self.assertEqual(self.published(), previous)
                dk.check(self.root)

    def test_refuses_to_replace_data_with_unexpected_empty_dir_or_note(self):
        dk.build(self.root)
        note = self.data / 'user-note.txt'
        note.write_text('keep me\n', encoding='utf-8')
        previous = self.published()
        with self.assertRaisesRegex(ValueError, 'user-note.txt'):
            dk.build(self.root)
        self.assertEqual(self.published(), previous)
        note.unlink()
        extra_dir = self.data / 'notes'
        extra_dir.mkdir()
        with self.assertRaisesRegex(ValueError, 'notes'):
            dk.build(self.root)
        self.assertTrue(extra_dir.is_dir())

    def test_cleanup_failure_publishes_new_build_and_retains_old(self):
        dk.build(self.root)
        v1 = self.published()
        new = pin(self.source, dk.DAR, 'dk_addresses.csv', ADDRESSES.replace('Nørrebrogade', 'Andenvej'))
        real_rmtree = dk.shutil.rmtree

        def fail_old(path, *args, **kwargs):
            if Path(path).name == 'build.old':
                raise PermissionError('locked old build')
            return real_rmtree(path, *args, **kwargs)

        err = io.StringIO()
        with patch.object(dk, 'DAR', new), patch.object(dk.shutil, 'rmtree', fail_old), redirect_stderr(err):
            warning = dk.build(self.root)
        self.assertEqual(warning['retained_old'], 'build.old')
        self.assertIn('locked old build', warning['cleanup_error'])
        self.assertIn('published new build', err.getvalue())
        self.assertTrue(err.getvalue().isascii())
        v2 = self.published()
        self.assertNotEqual(v2, v1)
        with patch.object(dk, 'DAR', new):
            dk.check(self.root)
        old = self.root / 'build.old'
        self.assertEqual(
            (contents(old / 'data'), (old / dk.ARCHIVE).read_bytes(), (old / dk.CATALOG).read_bytes()),
            v1,
        )
        with patch.object(dk, 'DAR', new), self.assertRaisesRegex(ValueError, 'build.old'):
            dk.build(self.root)
        self.assertEqual(self.published(), v2)


if __name__ == '__main__':
    unittest.main()
