"""Offline Great Britain map, search and rebuild regressions."""
import hashlib
import io
import json
import shutil
import sqlite3
import struct
import tempfile
import unittest
import zipfile
from contextlib import closing, redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

from engine.setup import install
from tools import build_region_gb as gb

LONDON = 'GB-LND'
EXTRACTS = {
    LONDON: ('greater-london', 'London', -0.13, 51.51),
    'GB-ENG': ('england', 'London', -0.13, 51.51),
    'GB-SCT': ('scotland', 'Edinburgh', -3.19, 55.95),
    'GB-WLS': ('wales', 'Cardiff', -3.18, 51.48),
}
# Stand in for the build-only BNG converter. The Welsh extract is deliberately
# small enough to exclude the western point even though it is in Wales.
GRID = {(529090, 179645): (-0.14159, 51.50101), (531073, 182317): (-0.112, 51.525),
        (318000, 176000): (-3.181, 51.481), (265000, 193000): (-3.94, 51.62),
        (326000, 674000): (-3.191, 55.951)}


def extract(city, lon, lat):
    """The GeoPackage tables read by build_map, including a point, a line and a polygon."""
    header = b'GP\x00\x01' + struct.pack('<i', 4326)
    a = struct.pack('<dd', lon - .03, lat - .03)
    b = struct.pack('<dd', lon + .03, lat + .03)
    c = struct.pack('<dd', lon - .03, lat + .03)
    point = header + struct.pack('<BI', 1, 1)
    line = header + struct.pack('<BII', 1, 2, 2) + a + b
    area = header + struct.pack('<BIII', 1, 3, 1, 4) + a + b + c + a
    with closing(sqlite3.connect(':memory:')) as db:
        for layer in ('water_a', 'natural_a', 'landuse_a', 'protected_areas_a', 'waterways', 'railways',
                      'roads', 'buildings_a', 'places', 'pois', 'pois_a', 'natural'):
            db.execute(f'CREATE TABLE gis_osm_{layer}_free(geom, fclass, name, ref, population)')
        db.execute("INSERT INTO gis_osm_places_free VALUES (?, 'city', ?, NULL, 400000)",
                   (point + struct.pack('<dd', lon, lat), city))
        db.execute("INSERT INTO gis_osm_roads_free VALUES (?, 'primary', 'High Street', NULL, NULL)", (line,))
        db.execute("INSERT INTO gis_osm_buildings_a_free VALUES (?, 'house', NULL, NULL, NULL)", (area,))
        db.execute("INSERT INTO gis_osm_water_a_free VALUES (?, 'water', 'Pond', NULL, NULL)", (area,))
        db.execute("INSERT INTO gis_osm_pois_free VALUES (?, 'pharmacy', 'Renée Pharmacy', NULL, NULL)", (point + a,))
        # A partial match exercises the server's ranking for the full postcode.
        name = 'CF10 1DD Clinic' if city == 'Cardiff' else 'Clinic'
        db.execute("INSERT INTO gis_osm_pois_free VALUES (?, 'clinic', ?, NULL, NULL)", (point + b, name))
        db.commit()
        return db.serialize()


def open_name(name, grid, country, region='', alias='', kind='Named Road'):
    fields = [''] * 34
    fields[2], fields[4] = name, alias
    fields[6:10] = ['populatedPlace' if kind == 'City' else 'transportNetwork', kind, *map(str, grid)]
    fields[27], fields[29] = region, country.title()
    fields[30] = 'http://data.ordnancesurvey.co.uk/id/country/' + country
    return ','.join(fields) + '\r\n'


def sources(folder):
    folder.mkdir()
    for slug, city, lon, lat in EXTRACTS.values():
        with zipfile.ZipFile(folder / f'{slug}-261101-free.gpkg.zip', 'w') as archive:
            archive.writestr(f'{slug}.gpkg', extract(city, lon, lat))
    with zipfile.ZipFile(folder / gb.POSTCODES, 'w') as archive:
        archive.writestr('Data/CSV/sw.csv', '"SW1A 1AA",10,529090,179645,E92000001,,,,E09000033,\r\n'
                         '"SW1A 9ZZ",10,529090,179645,E92000001,,,,E07000001,\r\n')
        archive.writestr('Data/CSV/ec.csv', '"EC1A 1BB",10,531073,182317,E92000001,,,,E09000019,\r\n')
        archive.writestr('Data/CSV/cf.csv', '"CF10 1DD",10,318000,176000,W92000004,,,,W06000015,\r\n'
                         '"CF10 1EP",10,318000,176000,W92000004,,,,W06000015,\r\n'
                         '"CF10 9ZZ",10,318000,176000,E92000001,,,,E07000001,\r\n')
        archive.writestr('Data/CSV/sa.csv', '"SA1 1AA",10,265000,193000,W92000004,,,,W06000011,\r\n')
        archive.writestr('Data/CSV/sy.csv', '"SY18 9AA",90,0,0,W92000004,,,,,\r\n')
        archive.writestr('Data/CSV/eh.csv', '"EH1 1YZ",10,326000,674000,S92000003,,,,S12000036,\r\n')
    with zipfile.ZipFile(folder / gb.NAMES, 'w') as archive:
        archive.writestr('Data/TQ28.csv', open_name('Café Road', (529090, 179645), 'england', 'London')
                         + open_name('Elsewhere', (529090, 179645), 'england', 'South East'))
        archive.writestr('Data/ST18.csv', open_name('Ffordd Dŵr', (318000, 176000), 'wales')
                         + open_name('Cardiff', (318000, 176000), 'wales', alias='Caerdydd', kind='City')
                         + open_name('Wrongcountry', (318000, 176000), 'england'))
        archive.writestr('Data/SS69.csv', open_name('Outofbounds', (265000, 193000), 'wales'))
        archive.writestr('Data/NT26.csv', open_name('Rathad Mòr', (326000, 674000), 'scotland')
                         + open_name('Edinburgh', (326000, 674000), 'scotland', alias='Dùn Èideann', kind='City'))
    return {p.name: {**gb.SOURCES[p.name], 'size': p.stat().st_size, 'sha256': hashlib.sha256(p.read_bytes()).hexdigest()}
            for p in folder.iterdir()}


def snapshot(folder):
    return {p.relative_to(folder): p.read_bytes() for p in folder.rglob('*') if p.is_file()}


class BritainMap(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.work = self.root / LONDON / 'build'
        self.previous = self.work.with_name('build.old')
        self.archive = self.work / 'Lastbook-Map-GB-LND.zip'
        self.catalog = self.work / 'manifest-v1.json'
        self.enterContext(mock.patch.dict(gb.SOURCES, sources(self.root / 'sources')))
        self.enterContext(mock.patch('socket.create_connection', side_effect=AssertionError('network')))
        self.convert = self.enterContext(mock.patch.object(gb, 'grid_converter', return_value=lambda e, n: GRID[e, n]))
        self.enterContext(redirect_stdout(io.StringIO()))

    def test_setup_round_trip_and_credits(self):
        gb.build(self.root, LONDON)
        entry, = json.loads(self.catalog.read_text(encoding='utf-8'))['maps']
        self.assertEqual(entry['id'], 'GB-LND')
        file, = entry['files']
        self.assertEqual(file['name'], self.archive.name)
        self.assertEqual(file['size'], self.archive.stat().st_size)
        self.assertEqual(file['sha256'], hashlib.sha256(self.archive.read_bytes()).hexdigest())
        lib = install.unpack(self.archive, self.root / 'unpacked', entry['installed_bytes'],
                             mock.Mock(), lambda *_: None, allowed=install.map_member)
        info = install.check_map(lib)
        self.assertEqual((info['name'], info['title'], info['country']), ('GB-LND', 'Greater London', 'GB'))
        self.assertEqual(info['sources'], gb.sources_for(LONDON))
        self.assertEqual(info['data_as_of'], '2026-11-01')
        for credit in ('© OpenStreetMap contributors', 'ODbL', 'Open Government Licence v3.0', gb.ODBL, gb.OGL,
                       'Contains Ordnance Survey data © Crown copyright and database right 2026.',
                       'Contains OS data © Crown Copyright and database rights 2026.',
                       'Contains Royal Mail data © Royal Mail copyright and database right 2026.',
                       'Contains National Statistics data © Crown copyright and database right 2026.'):
            self.assertIn(credit, info['credit'])
        self.assertIn('Contains National Statistics data © Crown copyright and database right 2026',
                      info['credit'].splitlines())  # Open Names omits the final full stop
        self.assertEqual(info['bytes'], sum(info['files'].values()))
        self.assertEqual(entry['installed_bytes'], info['bytes'] + (lib / 'map-set.json').stat().st_size)
        self.assertEqual(snapshot(lib), {Path(rel): (self.work / 'data' / rel).read_bytes()
                                         for rel in (*info['files'], 'map-set.json')})
        for name in ('map', 'national', 'places'):
            with closing(sqlite3.connect(lib / 'derived' / 'geo' / f'{name}.sqlite')) as db:
                self.assertEqual(db.execute('PRAGMA integrity_check').fetchall(), [('ok',)])

    def test_shared_cache_separate_bundles_and_regional_search(self):
        import server
        for code in EXTRACTS:
            gb.fetch(self.root, code)  # all sources already cached
            gb.build(self.root, code)
        london = {'SW1A 1AA': (529090, 179645), 'EC1A 1BB': (531073, 182317)}
        for code, postcodes, road, folded in [
                (LONDON, london, 'Café Road', 'Cafe Road'),
                ('GB-ENG', {**london, 'SW1A 9ZZ': (529090, 179645)}, 'Café Road', 'Cafe Road'),
                ('GB-SCT', {'EH1 1YZ': (326000, 674000)}, 'Rathad Mòr', 'Rathad Mor'),
                ('GB-WLS', {'CF10 1DD': (318000, 176000), 'CF10 1EP': (318000, 176000)}, 'Ffordd Dŵr', 'Ffordd Dwr')]:
            work = self.root / code / 'build'
            data = work / 'data'
            geo = data / 'derived' / 'geo'
            with self.subTest(code=code), mock.patch.multiple(
                    server, HERE=data, PLACEDB=geo / 'places.sqlite', WATERDB=geo / 'water.sqlite',
                    _pack={}, home_area=lambda: None, national_mapdb=lambda: None):
                gb.validate(work, code)
                info = install.check_map(data)
                self.assertEqual(info['name'], code)
                slug, city, lon, lat = EXTRACTS[code]
                self.assertEqual(set(info['sources']), {gb.POSTCODES, gb.NAMES, slug + '-261101-free.gpkg.zip'})
                for actual, expected in zip(info['bounds'], [lon - .03, lat - .03, lon + .03, lat + .03], strict=True):
                    self.assertAlmostEqual(actual, expected, places=4)
                with closing(sqlite3.connect(geo / 'places.sqlite')) as db:
                    found = db.execute("SELECT name FROM place WHERE kind='postcode'").fetchall()
                    self.assertCountEqual([row[0] for row in found], postcodes)
                for postcode, grid in postcodes.items():
                    for query in (postcode, postcode.replace(' ', '').lower()):
                        hit = server.places(query)[0]
                        self.assertEqual((hit['name'], hit['kind'], hit['onMap']), (postcode, 'postcode', True))
                        self.assertEqual((hit['lon'], hit['lat']), GRID[grid])
                for query in (road, folded):
                    self.assertEqual(server.places(query)[0]['name'], road)
                self.assertEqual(server.places('Renee Pharmacy')[0]['name'], 'Renée Pharmacy')
                self.assertEqual(bool(server.places('Elsewhere')), code == 'GB-ENG')
                self.assertEqual(server.places('Wrongcountry'), [])
                self.assertEqual(server.places('Outofbounds'), [])
                self.assertEqual(server.places(city)[0]['name'], city)
                if code == 'GB-WLS':
                    self.assertEqual(server.places('Caerdydd')[0]['name'], 'Caerdydd')
                    self.assertEqual([r['name'] for r in server.places('CF10 1DD')], ['CF10 1DD', 'CF10 1DD Clinic'])
                if code == 'GB-SCT':
                    self.assertEqual(server.places('Dùn Èideann')[0]['name'], 'Dùn Èideann')

    def test_bad_size_and_same_size_corruption_are_refused_before_build(self):
        for name in gb.sources_for(LONDON):
            path = self.root / 'sources' / name
            raw = path.read_bytes()
            for damage, reason in [(raw[:-1], 'size'), (b'X' + raw[1:], 'SHA-256')]:
                with self.subTest(name=name, reason=reason):
                    path.write_bytes(damage)
                    with mock.patch.object(gb, 'build_databases') as build, self.assertRaisesRegex(ValueError, reason):
                        gb.build(self.root, LONDON)
                    build.assert_not_called()
                    self.assertFalse(self.work.exists())
            path.write_bytes(raw)

    def test_tampered_catalog_is_refused(self):
        gb.build(self.root, LONDON)
        catalog = json.loads(self.catalog.read_text(encoding='utf-8'))
        catalog['maps'][0]['files'][0]['sha256'] = '0' * 64
        self.catalog.write_text(json.dumps(catalog), encoding='utf-8')
        with self.assertRaises(ValueError):
            gb.validate(self.work, LONDON)

    def test_changed_member_is_refused_even_with_a_matching_catalog(self):
        gb.build(self.root, LONDON)
        with zipfile.ZipFile(self.archive) as z:
            members = {name: z.read(name) for name in z.namelist()}
        members['derived/geo/socal-cells.json'] = b'{}'  # same size as []
        with zipfile.ZipFile(self.archive, 'w') as z:
            for name, data in members.items():
                z.writestr(name, data)
        catalog = json.loads(self.catalog.read_text(encoding='utf-8'))
        catalog['maps'][0]['files'][0].update(size=self.archive.stat().st_size,
                                              sha256=hashlib.sha256(self.archive.read_bytes()).hexdigest())
        self.catalog.write_text(json.dumps(catalog), encoding='utf-8')
        with self.assertRaises(ValueError):
            gb.validate(self.work, LONDON)

    def test_rebuild_keeps_previous_data_zip_and_catalog_on_each_failure(self):
        gb.build(self.root, LONDON)
        before = snapshot(self.work)
        self.convert.return_value = lambda e, n: (-0.14, 51.50)  # distinguish a partial replacement
        rename = Path.rename

        def fail_after_backup(path, target):
            if path == self.work.with_name('build.new') and target == self.work:
                self.assertEqual(snapshot(self.previous), before)
                raise OSError('injected swap failure')
            return rename(path, target)

        for stage, failure in [('database', mock.patch.object(gb, 'build_databases', side_effect=OSError('injected DB'))),
                               ('zip', mock.patch.object(gb, 'package', side_effect=OSError('injected ZIP'))),
                               ('swap', mock.patch.object(Path, 'rename', fail_after_backup))]:
            with self.subTest(stage=stage):
                with failure, self.assertRaisesRegex(OSError, 'injected'):
                    gb.build(self.root, LONDON)
                self.assertEqual(snapshot(self.work), before)
                gb.validate(self.work, LONDON)

    def test_refuses_personal_files_and_modified_preview_before_build(self):
        gb.build(self.root, LONDON)
        data = self.work / 'data'
        for rel in ('library-data/catalog.json', 'library-data/summary.json', 'pack.json', 'library-data/journal.txt'):
            with self.subTest(rel=rel):
                path = data / rel
                original = path.read_bytes() if path.exists() else None
                path.write_bytes(b'{"private":"keep me"}')
                before = snapshot(self.work)
                with mock.patch.object(gb, 'build_databases') as build, self.assertRaises(ValueError):
                    gb.build(self.root, LONDON)
                build.assert_not_called()
                self.assertEqual(snapshot(self.work), before)
                if original is not None:
                    path.write_bytes(original)
                else:
                    path.unlink()
        personal = data / 'derived' / 'notes'
        personal.mkdir()
        with self.assertRaises(ValueError):
            gb.build(self.root, LONDON)
        self.assertTrue(personal.is_dir())

    def test_refuses_links_even_at_expected_preview_paths(self):
        gb.build(self.root, LONDON)
        before = snapshot(self.work)
        # Exercise the guard even on filesystems where we cannot create links.
        for rel in ('data/library-data', 'data/derived/geo', 'data/pack.json'):
            with self.subTest(rel=rel), mock.patch.object(Path, 'is_symlink', lambda path: path == self.work / rel):
                with self.assertRaisesRegex(ValueError, 'link'):
                    gb.build(self.root, LONDON)
            self.assertEqual(snapshot(self.work), before)

    def test_personal_file_created_during_build_survives(self):
        gb.build(self.root, LONDON)
        before = snapshot(self.work)
        rel = Path('data/library-data/notes.txt')
        validate = gb.validate

        def late_write(*args, **kwargs):
            result = validate(*args, **kwargs)
            (self.work / rel).write_bytes(b'private')
            return result

        with mock.patch.object(gb, 'validate', late_write), self.assertRaises(ValueError):
            gb.build(self.root, LONDON)
        self.assertEqual(snapshot(self.work), {**before, rel: b'private'})
        self.assertFalse(self.previous.exists())

    def test_cleanup_failure_retains_old_and_blocks_next_build(self):
        gb.build(self.root, LONDON)
        before = snapshot(self.work)
        self.convert.return_value = lambda e, n: (-0.14, 51.50)
        remove = shutil.rmtree

        def fail_cleanup(path, *args, **kwargs):
            if Path(path) == self.previous:
                raise OSError('locked by Renée')
            return remove(path, *args, **kwargs)

        warning = io.StringIO()
        with mock.patch.object(shutil, 'rmtree', fail_cleanup), redirect_stderr(warning):
            result = gb.build(self.root, LONDON)
        self.assertEqual(Path(result['retained_old']), self.previous)
        self.assertIn('locked', result['cleanup_error'])
        self.assertTrue(warning.getvalue().isascii())
        self.assertIn('warning', warning.getvalue().lower())
        self.assertIn('build.old', warning.getvalue())
        gb.validate(self.work, LONDON)
        current = snapshot(self.work)
        self.assertNotEqual(current[self.archive.relative_to(self.work)], before[self.archive.relative_to(self.work)])
        self.assertEqual(snapshot(self.previous), before)
        with self.assertRaises(ValueError):
            gb.build(self.root, LONDON)
        self.assertEqual(snapshot(self.work), current)
        self.assertEqual(snapshot(self.previous), before)
        self.previous.rename(self.root / 'reviewed')
        gb.build(self.root, LONDON)
        self.assertFalse(self.previous.exists())
