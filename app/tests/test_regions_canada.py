"""Ontario and British Columbia builders: region files, boxes, the Canadian address rows and the builder's own pieces.

No network and no library: the region files are read from packaging/regions, and every input is made here. Packing,
Setup, credits and address search are the shared regional work (#146, #685, #31) and are not tested here.
"""
import hashlib
import struct
import importlib.util
import subprocess
import json
import re
import sqlite3
import sys
import tempfile
import unittest
import zipfile
import zlib
from array import array
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
REGIONS = ROOT / 'packaging' / 'regions'


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


regions = load('regions', REGIONS / '__init__.py')


class RegionFiles(unittest.TestCase):
    def test_loader_lists_both_provinces(self):
        self.assertIn('CA-ON', regions.codes())
        self.assertIn('CA-BC', regions.codes())
        self.assertTrue(regions.is_region('CA-ON'))
        self.assertFalse(regions.is_region('CA'))          # California stays a state
        self.assertFalse(regions.is_region('ON'))
        self.assertEqual(regions.get('CA-ON')['name'], 'Ontario')
        self.assertEqual(regions.get('CA-BC')['name'], 'British Columbia')

    def test_files_are_valid_json_with_every_key(self):
        for code in ('CA-ON', 'CA-BC'):
            with self.subTest(code=code):
                r = json.loads((REGIONS / f'{code}.json').read_text(encoding='utf-8'))
                regions.check(r, code)
                self.assertEqual((r['country'], r['kind']), ('CA', 'province'))
                for key in ('id', 'name', 'country', 'kind', 'bbox', 'bbox_source', 'includes', 'sources', 'address'):
                    self.assertIn(key, r)
                self.assertEqual(set(r['sources']), {'terrain', 'water', 'crops', 'buildings', 'places', 'roads', 'addresses'})
                for layer, group in r['sources'].items():
                    self.assertTrue(group, layer)
                    for s in group:
                        for key in ('dataset', 'publisher', 'url', 'licence', 'licence_url', 'attribution'):
                            self.assertTrue(s.get(key), f'{layer}: {s.get("dataset")} has no {key}')
                        self.assertTrue(s['url'].startswith('https://'))

    def test_boxes(self):
        expected = {'CA-ON': ((-95.5, -94.5), (41.5, 42.0), (-74.5, -74.0), (56.5, 57.0)),
                    'CA-BC': ((-139.5, -138.5), (48.0, 48.5), (-114.5, -113.5), (59.5, 60.5))}
        for code, ranges in expected.items():
            with self.subTest(code=code):
                bbox = regions.get(code)['bbox']
                for value, (lo, hi) in zip(bbox, ranges):
                    self.assertTrue(lo <= value <= hi, f'{code} {bbox}')
                w, s, e, n = regions.box(code)
                self.assertAlmostEqual(w, bbox[0] - .15)
                self.assertAlmostEqual(n, bbox[3] + .15)

    def test_postcode_rules(self):
        on, bc = regions.get('CA-ON')['address'], regions.get('CA-BC')['address']
        self.assertEqual(on['postcode_first_letters'], ['K', 'L', 'M', 'N', 'P'])
        self.assertEqual(bc['postcode_first_letters'], ['V'])
        for code in ('M5H 2N2', 'K2G 0P7', 'V8W 2C3', 'V6B1A1'):
            self.assertRegex(code, on['postcode_pattern'])
        for code in ('90210', 'D1A 1A1', 'M5H-2N2'):
            self.assertNotRegex(code, on['postcode_pattern'])

    def test_people_columns_are_never_read(self):
        """BC Dams names owners and safety officers; the builder must not ask for those columns."""
        text = (ROOT / 'tools' / 'build_region_canada.py').read_text(encoding='utf-8')
        props = re.search(r"props = \[.*?\] \+ list\(keep\)", text).group(0)
        self.assertNotIn('OWNER', props)
        self.assertNotIn('SAFETY', props)
        self.assertNotIn('DAM_OWNER_NAME', re.search(r'keep = \{.*?\}', text, re.S).group(0))


class AddressRows(unittest.TestCase):
    def setUp(self):
        self.tool = load('build_addresses_under_test', ROOT / 'tools' / 'build_addresses.py')

    def test_canadian_postcode_is_kept_whole(self):
        row = self.tool.row('CA', ' 1500 ', 'Riverside Drive', 'OTTAWA', 'ON', 'k2g0p7', 45.38, -75.71)
        self.assertEqual(row, ('1500', 'Riverside Drive', 'riverside dr', 'Ottawa', 'CA-ON', 'K2G 0P7', 45.38, -75.71))
        self.assertEqual(self.tool.row('CA', '1', 'Main St', 'Victoria', 'British Columbia', 'V8W 2C3', 48, -123)[4:6], ('CA-BC', 'V8W 2C3'))
        self.assertEqual(self.tool.region_code('CA', 'Québec'), 'CA-QC')
        self.assertEqual(self.tool.region_code('CA', ''), '')

    def test_us_rows_are_unchanged(self):
        row = self.tool.row('US', '18001', 'W Nine Mile Road', 'novi', 'mi', '48375', 42.45, -83.47)
        self.assertEqual(row, ('18001', 'W Nine Mile Road', 'w nine mile rd', 'Novi', 'MI', '48375', 42.45, -83.47))
        self.assertEqual(self.tool.region_code('US', 'California'), 'CA')    # two letters of whatever Overture gives, as before


class BuilderPieces(unittest.TestCase):
    """The parts of tools/build_region_canada.py that need no download."""
    def setUp(self):
        self.tool = load('build_region_canada_under_test', ROOT / 'tools' / 'build_region_canada.py')

    def test_names_become_place_rows(self):
        text = ('CGNDB ID,Geographical Name,Generic Term,Generic Category,Concise Code,Latitude,Longitude,Location,Province - Territory\n'
                'A,Ottawa,City,Populated Place,CITY,45.42,-75.69,,Ontario\n'
                'B,Dows Lake,Lake,Water Feature,LAKE,45.40,-75.70,Ottawa,Ontario\n'
                'C,Far Away,City,Populated Place,CITY,49.0,-90.0,,Ontario\n')
        rows = list(self.tool.cgn_rows(regions.get('CA-ON'), (-75.8, 45.3, -75.6, 45.5), text))
        self.assertEqual([(r[0], r[1], r[5]) for r in rows], [('Ottawa', 'town or neighborhood', 3), ('Dows Lake', 'lake', 4)])
        self.assertEqual(rows[1][2], 'Ottawa, Ontario')

    def test_building_record_matches_the_us_format(self):
        tiles = {}
        ring = [(-75.70, 45.40), (-75.6999, 45.40), (-75.6999, 45.4001), (-75.70, 45.4001), (-75.70, 45.40)]
        key = self.tool.add_building(tiles, ring, 12.5)
        buf, n = tiles[key]
        rec = array('i', zlib.decompress(zlib.compress(buf.tobytes())))
        self.assertEqual((n, rec[0], rec[1]), (1, 4, 125))                 # four points (closing point dropped), height in decimetres
        self.assertEqual((rec[2] >> 16, rec[3] >> 16), key)

    def test_geojson_shapes(self):
        poly = {'type': 'MultiPolygon', 'coordinates': [[[[0, 0, 5], [1, 0, 5], [1, 1, 5], [0, 0, 5]]]]}
        self.assertEqual(self.tool.rings_of(poly), [[[(0, 0), (1, 0), (1, 1), (0, 0)]]])
        self.assertEqual(tuple(self.tool.point_of({'type': 'LineString', 'coordinates': [[0, 0], [1, 1], [2, 2]]})), (1, 1))

    def test_six_extracts_read_as_one_map(self):
        """BC comes as six Geofabrik extracts that overlap at their edges: every layer is read from all of them, and a
        feature two extracts both carry becomes one road, not two."""
        def line(x0, y0, x1, y1):      # a GeoPackage blob (no envelope) holding a WKB LineString
            return b'GP\x00\x01' + struct.pack('<i', 4326) + struct.pack('<bII4d', 1, 2, 2, x0, y0, x1, y1)
        shared = line(-123.11, 49.26, -123.10, 49.26)
        with tempfile.TemporaryDirectory() as tmp:
            extracts = []
            for i, own in enumerate((line(-123.4, 48.4, -123.3, 48.4), line(-120.0, 50.0, -119.9, 50.0))):
                path = Path(tmp) / f'part{i}.gpkg'
                with closing(sqlite3.connect(path)) as db, db:
                    for table, cols in self.tool.OSM_LAYERS.items():
                        db.execute(f'CREATE TABLE {table}(fid INTEGER PRIMARY KEY, geom BLOB, {cols})')
                    db.executemany('INSERT INTO gis_osm_roads_free(geom,fclass,name,ref) VALUES (?,?,?,?)',
                                   [(shared, 'primary', 'W 12th Ave', None), (own, 'residential', f'Road {i}', None)])
                extracts.append(path)
            with closing(self.tool.osm_extracts(extracts)) as src:
                self.assertEqual(src.execute('SELECT count(*) FROM gis_osm_roads_free').fetchone(), (3,))
            with closing(self.tool.osm_extracts(extracts[:1])) as src:      # one extract (Ontario) reads as before
                self.assertEqual(src.execute('SELECT count(*) FROM gis_osm_roads_free').fetchone(), (2,))
            out = Path(tmp) / 'out'
            out.mkdir()
            self.tool.build_roads('CA-BC', regions.get('CA-BC'), regions.box('CA-BC'), out, gpkg=extracts)
            with closing(sqlite3.connect(out / 'national.sqlite')) as db:
                roads = sorted(n for (n,) in db.execute("SELECT name FROM feat WHERE layer='road'"))
                self.assertEqual(roads, ['Road 0', 'Road 1', 'W 12th Ave'])
                meta = dict(db.execute('SELECT key,value FROM meta'))
                self.assertIn('part0.gpkg, part1.gpkg', meta['source'])
                self.assertIn('ODbL', meta['source'])

    def test_british_columbia_reads_all_six_geofabrik_extracts(self):
        access = regions.get('CA-BC')['sources']['roads'][0]['access']
        self.assertEqual(len(access), 6)
        self.assertTrue(all(u.startswith('https://download.geofabrik.de/north-america/canada/british-columbia/') for u in access))

    def test_microsoft_only_build_skips_statcan_and_credits_the_footprints(self):
        sources = regions.get('CA-BC')['sources']['buildings']
        microsoft = next(s for s in sources if s['publisher'] == 'Microsoft')
        ring = [[-123.11, 49.26], [-123.1099, 49.26], [-123.11, 49.2601], [-123.11, 49.26]]
        feature = {'type': 'Feature', 'geometry': {'type': 'Polygon', 'coordinates': [ring]}}
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            archive = out / 'BritishColumbia.zip'
            with zipfile.ZipFile(archive, 'w') as z:
                z.writestr('BritishColumbia.geojson', json.dumps(feature) + '\n')
            args = ['builder', 'CA-BC', 'buildings', '--ms-only', '--out', tmp]
            with patch.object(sys, 'argv', args), patch.object(self.tool, 'CACHE', out), \
                    patch.object(self.tool, 'download', return_value=archive) as download:
                self.tool.main()
                download.assert_called_once_with(microsoft['access'], out / 'msbuildings-ca' / archive.name)
            with closing(sqlite3.connect(out / 'buildings.sqlite')) as db:
                meta = dict(db.execute('SELECT key,value FROM meta'))
                self.assertEqual(meta['buildings'], '1')
                self.assertEqual(meta['source'], 'Microsoft Canadian Building Footprints (ODbL)')
                self.assertEqual(db.execute('SELECT n FROM bldg').fetchall(), [(1,)])

    def test_bad_microsoft_archive_preserves_the_last_build(self):
        region = regions.get('CA-BC')
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            archive = out / 'bad.zip'
            archive.write_bytes(b'incomplete')
            dest = out / 'buildings.sqlite'
            with patch.object(self.tool, 'download', return_value=archive):
                with self.assertRaises(zipfile.BadZipFile):
                    self.tool.build_buildings('CA-BC', region, regions.box('CA-BC'), out, ms_only=True)
                self.assertFalse(dest.exists())
                with closing(sqlite3.connect(dest)) as db, db:
                    db.execute('CREATE TABLE bldg(n INT)')
                    db.execute('INSERT INTO bldg VALUES (9)')
                with self.assertRaises(zipfile.BadZipFile):
                    self.tool.build_buildings('CA-BC', region, regions.box('CA-BC'), out, ms_only=True)
                with closing(sqlite3.connect(dest)) as db:
                    self.assertEqual(db.execute('SELECT n FROM bldg').fetchall(), [(9,)])


def gpkg_line(x0, y0, x1, y1):
    """A GeoPackage geometry blob (no envelope) holding a WKB LineString."""
    return b'GP\x00\x01' + struct.pack('<i', 4326) + struct.pack('<bII4d', 1, 2, 2, x0, y0, x1, y1)


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def rows(path, query):
    with closing(sqlite3.connect(f'file:{path}?mode=ro', uri=True)) as db:
        return db.execute(query).fetchall()


class InterruptedRebuild(unittest.TestCase):
    """A rebuild that fails while a completed layer exists leaves that file byte for byte (same hash, same rows) and
    leaves nothing staged beside it; a clean retry then replaces it. Places, roads, water and terrain, as buildings."""
    def setUp(self):
        self.tool = load('build_region_canada_under_test', ROOT / 'tools' / 'build_region_canada.py')
        self.tmp = tempfile.TemporaryDirectory()
        self.out = Path(self.tmp.name)
        self.box = (-75.8, 45.3, -75.6, 45.5)

    def tearDown(self):
        self.tmp.cleanup()

    def staged_files(self):
        return sorted(p.name for p in self.out.iterdir() if p.name.startswith('.'))

    def assert_survives(self, dest, digest, before, query):
        self.assertEqual(sha256(dest), digest)
        self.assertEqual(rows(dest, query), before)
        self.assertEqual([p.name for p in self.out.iterdir() if p.name.startswith(dest.name + '-')], [])

    def cgn_zip(self, names):
        z = self.out / 'cgn.zip'
        head = 'CGNDB ID,Geographical Name,Generic Term,Generic Category,Concise Code,Latitude,Longitude,Location,Province - Territory\n'
        body = ''.join(f'{i},{n},City,Populated Place,CITY,45.4{i},-75.7,,Ontario\n' for i, n in enumerate(names))
        with zipfile.ZipFile(z, 'w') as zf:
            zf.writestr('cgn_on_csv_eng.csv', head + body)
        return z

    def test_places(self):
        region, dest, query = regions.get('CA-ON'), self.out / 'places.sqlite', 'SELECT name FROM place ORDER BY name'
        with patch.object(self.tool, 'download', return_value=self.cgn_zip(['Ottawa', 'Kanata'])):
            self.tool.build_places('CA-ON', region, self.box, self.out)
        digest, before = sha256(dest), rows(dest, query)
        self.assertEqual(before, [('Kanata',), ('Ottawa',)])
        real = self.tool.cgn_rows

        def first_row_then_fail(*a):
            yield next(real(*a))
            raise RuntimeError('injected after the first incoming place row')
        with patch.object(self.tool, 'download', return_value=self.cgn_zip(['Nepean', 'Orleans'])), \
                patch.object(self.tool, 'cgn_rows', first_row_then_fail), self.assertRaises(RuntimeError):
            self.tool.build_places('CA-ON', region, self.box, self.out)
        self.assert_survives(dest, digest, before, query)
        self.assertEqual(self.staged_files(), [])
        with patch.object(self.tool, 'download', return_value=self.cgn_zip(['Nepean', 'Orleans'])):
            self.tool.build_places('CA-ON', region, self.box, self.out)
        self.assertEqual(rows(dest, query), [('Nepean',), ('Orleans',)])
        self.assertEqual(rows(dest, "SELECT name FROM place_fts WHERE place_fts MATCH 'nepean'"), [('Nepean',)])
        self.assertEqual(self.staged_files(), [])

    def extract(self, name, roads):
        path = self.out / name
        path.unlink(missing_ok=True)
        with closing(sqlite3.connect(path)) as db, db:
            for table, cols in self.tool.OSM_LAYERS.items():
                db.execute(f'CREATE TABLE {table}(fid INTEGER PRIMARY KEY, geom BLOB, {cols})')
            db.executemany('INSERT INTO gis_osm_roads_free(geom,fclass,name,ref) VALUES (?,?,?,?)',
                           [(gpkg_line(-75.7 + i / 100, 45.4, -75.69 + i / 100, 45.4), 'residential', n, None) for i, n in enumerate(roads)])
        return path

    def test_roads(self):
        region, dest, query = regions.get('CA-ON'), self.out / 'national.sqlite', "SELECT name FROM feat WHERE layer='road' ORDER BY name"
        self.tool.build_roads('CA-ON', region, self.box, self.out, gpkg=[self.extract('a.gpkg', ['Bank St', 'Elgin St'])])
        digest, before = sha256(dest), rows(dest, query)
        self.assertEqual(before, [('Bank St',), ('Elgin St',)])
        real = self.tool.build_map.build

        def drop_tables_then_fail(src, dst, meta):        # build_map drops and recreates its tables first
            dst.executescript(self.tool.build_map.MAP_SCHEMA)
            dst.execute("INSERT INTO feat(layer,cls,name,minz,geom) VALUES ('road','primary','Half built',10,x'00')")
            raise RuntimeError('injected after build_map recreated its tables')
        newer = self.extract('b.gpkg', ['Bank St', 'Elgin St', 'Laurier Ave'])
        with patch.object(self.tool.build_map, 'build', drop_tables_then_fail), self.assertRaises(RuntimeError):
            self.tool.build_roads('CA-ON', region, self.box, self.out, gpkg=[newer])
        self.assert_survives(dest, digest, before, query)
        self.assertEqual(self.staged_files(), [])
        self.assertIs(self.tool.build_map.build, real)
        self.tool.build_roads('CA-ON', region, self.box, self.out, gpkg=[newer])
        self.assertEqual(rows(dest, query), [('Bank St',), ('Elgin St',), ('Laurier Ave',)])
        self.assertEqual(self.staged_files(), [])

    def test_water(self):
        region, dest = regions.get('CA-ON'), self.out / 'water.sqlite'
        query = 'SELECT kind, name, origin FROM resource ORDER BY name'
        lake = {'type': 'Polygon', 'coordinates': [[[-75.71, 45.40], [-75.70, 45.40], [-75.70, 45.41], [-75.71, 45.41], [-75.71, 45.40]]]}

        def features(name):
            return {'25': [{'id': 1, 'geometry': lake, 'properties': {'OGF_ID': 1, 'WATERBODY_TYPE': 'Lake', 'OFFICIAL_NAME_LABEL': name, 'PERMANENCY': 'Permanent'}}],
                    '26': [{'id': 2, 'geometry': {'type': 'LineString', 'coordinates': [[-75.72, 45.42], [-75.71, 45.43]]},
                            'properties': {'OGF_ID': 2, 'OFFICIAL_NAME_LABEL': 'Rideau River'}}],
                    '0': [{'id': 3, 'geometry': {'type': 'Point', 'coordinates': [-75.70, 45.39]},
                           'properties': {'OGF_ID': 3, 'DAM_ID': 'D1', 'DAM_NAME': 'HOGS BACK DAM', 'DAM_OWNERSHIP': 'Provincial'}}]}

        def service(name, fail=False):
            def arcgis(layer, box, where='1=1', fields='*'):
                for f in features(name)[layer.rsplit('/', 1)[1]]:
                    yield f
                    if fail:
                        raise RuntimeError('injected after the first incoming waterbody')
            return arcgis
        with patch.object(self.tool, 'arcgis', service("Dow's Lake")):
            self.tool.build_water('CA-ON', region, self.box, self.out)
        digest, before = sha256(dest), rows(dest, query)
        self.assertEqual([r[:2] for r in before], [('lake', "Dow's Lake"), ('dam', 'Hogs Back Dam')])
        with patch.object(self.tool, 'arcgis', service('Mooney Bay', fail=True)), self.assertRaises(RuntimeError):
            self.tool.build_water('CA-ON', region, self.box, self.out)
        self.assert_survives(dest, digest, before, query)
        self.assertEqual(self.staged_files(), [])
        with patch.object(self.tool, 'arcgis', service('Mooney Bay')):
            self.tool.build_water('CA-ON', region, self.box, self.out)
        self.assertEqual([r[:2] for r in rows(dest, query)], [('dam', 'Hogs Back Dam'), ('lake', 'Mooney Bay')])
        self.assertEqual(self.staged_files(), [])

    def test_terrain_keeps_its_progress_but_not_over_the_last_build(self):
        """build_terrain.py records each finished supertile, so a failed run keeps its staged file and the next run
        carries on from it, while terrain.sqlite stays the last completed build until a run finishes."""
        region, dest, query = regions.get('CA-ON'), self.out / 'terrain.sqlite', 'SELECT x, y FROM done ORDER BY x'
        calls = []

        def terrain(tiles, fail=False):
            def run(cmd, check):
                out = Path(cmd[cmd.index('--out') + 1])
                calls.append((out, sorted(rows(out, 'SELECT x FROM done')) if out.exists() else None))
                with closing(sqlite3.connect(out)) as db, db:
                    db.execute('CREATE TABLE IF NOT EXISTS done(x INT, y INT, h8 BLOB, PRIMARY KEY(x,y)) WITHOUT ROWID')
                    for x in tiles[:1] if fail else tiles:
                        db.execute('INSERT OR REPLACE INTO done VALUES (?,0,NULL)', (x,))
                if fail:
                    raise subprocess.CalledProcessError(1, cmd)
            return run
        with patch.object(self.tool, 'mrdem_cells'), patch.object(self.tool.subprocess, 'run', terrain([1, 2])):
            self.tool.build_terrain('CA-ON', region, self.box, self.out, 1)
        digest, before = sha256(dest), rows(dest, query)
        self.assertEqual(calls[0][0].parent, self.out)
        self.assertNotEqual(calls[0][0], dest)
        with patch.object(self.tool, 'mrdem_cells'), patch.object(self.tool.subprocess, 'run', terrain([1, 2, 3, 4], fail=True)), \
                self.assertRaises(subprocess.CalledProcessError):
            self.tool.build_terrain('CA-ON', region, self.box, self.out, 1)
        self.assert_survives(dest, digest, before, query)
        self.assertEqual(self.staged_files(), ['.terrain.sqlite.partial'])
        with patch.object(self.tool, 'mrdem_cells'), patch.object(self.tool.subprocess, 'run', terrain([1, 2, 3, 4])):
            self.tool.build_terrain('CA-ON', region, self.box, self.out, 1)
        self.assertEqual(calls[-1][1], [(1,), (2,)])            # resumed from the staged file, not from nothing
        self.assertEqual(rows(dest, query), [(1, 0), (2, 0), (3, 0), (4, 0)])
        self.assertEqual(self.staged_files(), [])

    def test_microsoft_footprints_point_at_microsofts_odbl_link(self):
        for code in ('CA-ON', 'CA-BC'):
            microsoft = next(s for s in regions.get(code)['sources']['buildings'] if s['publisher'] == 'Microsoft')
            self.assertEqual((microsoft['licence'], microsoft['licence_url']), ('ODbL-1.0', 'https://opendatacommons.org/licenses/odbl/'))
            self.assertTrue(microsoft['access'].startswith('https://minedbuildings.z5.web.core.windows.net/legacy/canadian-buildings-v2/'))


if __name__ == '__main__':
    unittest.main()
