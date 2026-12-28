"""Offline province build, Setup round trip and rebuild failures."""
import hashlib
import io
import json
import sqlite3
import struct
import tempfile
import unittest
import zipfile
from contextlib import closing, redirect_stderr
from pathlib import Path
from unittest import mock

from engine.setup import install
from tools import build_map, build_region_nl as nl

CODE = 'NL-FL'
AS_OF = '2026-11-01T21:21:36Z'


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def fixture(path):
    # GeoPackageBinary header followed by little-endian 2D WKB.
    header = b'GP\x00\x01' + struct.pack('<i', 4326)
    point = header + struct.pack('<BIdd', 1, 1, 5.21, 52.37)
    line = header + struct.pack('<BII4d', 1, 2, 2, 5.21, 52.37, 5.22, 52.38)
    area = header + struct.pack('<BIII8d', 1, 3, 1, 4, 5.21, 52.37, 5.22, 52.37, 5.22, 52.38, 5.21, 52.37)
    with closing(sqlite3.connect(path)) as db, db:
        db.executescript("""
            PRAGMA synchronous=OFF;
            PRAGMA journal_mode=OFF;
            CREATE TABLE gpkg_geometry_columns(table_name,column_name,geometry_type_name,srs_id);
            INSERT INTO gpkg_geometry_columns VALUES ('gis_osm_places_free','geom','POINT',4326);
            CREATE TABLE gpkg_spatial_ref_sys(srs_id,organization,organization_coordsys_id,definition);
            INSERT INTO gpkg_spatial_ref_sys VALUES (4326,'EPSG',4326,'');
        """)
        for layer in ('water_a', 'natural_a', 'landuse_a', 'protected_areas_a', 'waterways', 'railways',
                      'roads', 'buildings_a', 'places', 'pois', 'pois_a', 'natural', 'transport'):
            db.execute(f'CREATE TABLE gis_osm_{layer}_free(fid INTEGER PRIMARY KEY,geom,fclass,name,ref,population)')
        for layer, geom, kind, name in [
                ('water_a', area, 'lake', 'IJsselmeer'), ('landuse_a', area, 'park', None),
                ('waterways', line, 'canal', None), ('buildings_a', area, 'building', None),
                ('roads', line, 'residential', 'Ruïnelaan'), ('places', point, 'town', 'Fryslân'),
                ('places', point, 'city', '’s-Hertogenbosch'), ('pois', point, 'pharmacy', 'Apotheek Daniël'),
                ('pois', point, 'shelter', None), ('transport', point, 'ferry_terminal', 'IJsselveer')]:
            db.execute(f'INSERT INTO gis_osm_{layer}_free(geom,fclass,name) VALUES (?,?,?)', (geom, kind, name))


class ProvinceSources(unittest.TestCase):
    def test_all_twelve_provinces_use_dated_pins(self):
        proposal = Path(__file__).resolve().parents[2] / 'docs/regions-nl-proposed.json'
        regions = json.loads(proposal.read_text(encoding='utf-8'))['regions']
        self.assertEqual(len(nl.REGIONS), 12)
        self.assertEqual(set(nl.REGIONS), {r['code'] for r in regions})
        for r in regions:
            pin = nl.REGIONS[r['code']]
            self.assertEqual(pin.title, r['name'])
            self.assertEqual(pin.filename, r['osm_extract']['file'].replace('latest', '261101'))
            self.assertGreater(pin.size, 0)
            self.assertRegex(pin.digest, '^[0-9a-f]{64}$')


class ProvinceMap(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.bundle = self.root / CODE / 'build'
        self.archive = self.bundle / 'Lastbook-Map-NL-FL.zip'
        self.catalog = self.bundle / 'manifest-v1.json'
        self.source = self.root / 'sources' / 'flevoland-261101-free.gpkg.zip'
        self.source.parent.mkdir()
        gpkg = self.root / 'flevoland.gpkg'
        fixture(gpkg)
        with zipfile.ZipFile(self.source, 'w') as z:
            z.writestr('README', f'This file contains OpenStreetMap data as of {AS_OF}\n')
            z.write(gpkg, gpkg.name)
        self.enterContext(mock.patch('urllib.request.urlopen', side_effect=AssertionError('unexpected network request')))
        self.enterContext(mock.patch.dict(nl.REGIONS, {CODE: self.pin()}))

    def pin(self):
        return nl.Region('Flevoland', 'flevoland', self.source.stat().st_size, digest(self.source))

    def snapshot(self):
        return {p.relative_to(self.bundle): digest(p) for p in self.bundle.rglob('*') if p.is_file()}

    def test_setup_round_trip_and_dutch_search(self):
        nl.build(self.root, CODE)
        entry, = json.loads(self.catalog.read_text(encoding='utf-8'))['maps']
        self.assertEqual(entry['id'], CODE)
        item, = entry['files']
        self.assertEqual(item['name'], self.archive.name)
        self.assertEqual(item['sha256'], digest(self.archive))
        self.assertEqual(item['size'], self.archive.stat().st_size)
        lib = install.unpack(self.archive, self.root / 'unpack', entry['installed_bytes'],
                             mock.Mock(), lambda *_: None, allowed=install.map_member)
        self.assertEqual(install.map_bytes(lib), entry['installed_bytes'])
        receipt = install.check_map(lib)
        self.assertEqual(receipt, install.check_map(self.bundle / 'data'))
        self.assertEqual((receipt['name'], receipt['country'], receipt['title']), (CODE, 'NL', 'Flevoland'))
        self.assertEqual(receipt['data_as_of'], AS_OF)
        self.assertEqual(receipt['source_sha256'], digest(self.source))
        self.assertIn(self.source.name, receipt['source'])
        self.assertIn('OpenStreetMap contributors', receipt['credit'])
        self.assertIn('ODbL', receipt['credit'])
        self.assertEqual(receipt['bytes'], sum(receipt['files'].values()))
        for rel in (*receipt['files'], 'map-set.json'):
            self.assertEqual(digest(lib / rel), digest(self.bundle / 'data' / rel))
        geo = lib / 'derived' / 'geo'
        for name in ('map.sqlite', 'national.sqlite', 'places.sqlite'):
            with closing(sqlite3.connect(geo / name)) as db:
                self.assertEqual(db.execute('PRAGMA integrity_check').fetchall(), [('ok',)])
        with closing(sqlite3.connect(geo / 'national.sqlite')) as db:
            layers = {r[0] for r in db.execute('SELECT layer FROM feat JOIN feat_idx USING(id)')}
            self.assertTrue({'road', 'water', 'waterway', 'place', 'land', 'bldg'} <= layers)
            self.assertEqual(set(db.execute('SELECT cls FROM poi')), {('pharmacy',), ('ferry_terminal',)})
        with closing(sqlite3.connect(geo / 'places.sqlite')) as db:
            sql = ('SELECT p.name FROM place_fts f JOIN place p ON p.id=f.rowid '
                   'WHERE place_fts MATCH ? ORDER BY p.rank,bm25(place_fts)')
            for name, folded in [('Fryslân', 'Fryslan'), ('Ruïnelaan', 'Ruinelaan'),
                                 ('’s-Hertogenbosch', 's Hertogenbosch'), ('Apotheek Daniël', 'Apotheek Daniel')]:
                for query in (name, folded):
                    with self.subTest(query=query):
                        self.assertIn((name,), db.execute(sql, (f'"{query}"*',)).fetchall())

    def test_wrong_hash_and_wrong_size_refused_before_conversion(self):
        original = self.source.read_bytes()
        for damaged in (original[:-1], b'X' + original[1:]):
            self.source.write_bytes(damaged)
            with self.subTest(size=len(damaged)), mock.patch.object(build_map, 'build') as convert:
                with self.assertRaises(ValueError):
                    nl.build(self.root, CODE)
                convert.assert_not_called()
                self.assertFalse(self.bundle.exists())

    def test_fetch_only_promotes_the_pinned_bytes(self):
        original = self.source.read_bytes()
        self.source.unlink()
        with mock.patch('urllib.request.urlopen', return_value=io.BytesIO(b'X' + original[1:])):
            with self.assertRaises(ValueError):
                nl.fetch(self.root, CODE)
        self.assertFalse(self.source.exists())
        with mock.patch('urllib.request.urlopen', return_value=io.BytesIO(original)) as request:
            nl.fetch(self.root, CODE)
            nl.fetch(self.root, CODE)
            request.assert_called_once_with(nl.REGIONS[CODE].url, timeout=mock.ANY)
        self.assertEqual(self.source.read_bytes(), original)

    def test_same_input_rebuild_is_repeatable(self):
        nl.build(self.root, CODE)
        before = self.snapshot()
        nl.build(self.root, CODE)
        self.assertEqual(self.snapshot(), before)

    def test_bad_receipt_or_catalog_fails_before_publication(self):
        package = nl.package

        def damaged(bundle, code):
            package(bundle, code)
            (bundle / target).write_text('{}', encoding='utf-8')

        for target in ('data/map-set.json', 'manifest-v1.json'):
            with self.subTest(target=target), mock.patch.object(nl, 'package', damaged):
                with self.assertRaises((ValueError, install.Refused)):
                    nl.build(self.root, CODE)
                self.assertFalse(self.bundle.exists())
                self.assertFalse((self.bundle.parent / 'build.new').exists())

    def test_rehashed_archive_still_has_to_match_each_member(self):
        nl.build(self.root, CODE)
        with zipfile.ZipFile(self.archive) as z:
            members = {name: z.read(name) for name in z.namelist()}
        members['map-set.json'] = members['map-set.json'].replace(b'NL-FL', b'NL-UT')
        with zipfile.ZipFile(self.archive, 'w') as z:
            for name, content in members.items():
                z.writestr(name, content)
        catalog = json.loads(self.catalog.read_text(encoding='utf-8'))
        catalog['maps'][0]['files'][0].update(size=self.archive.stat().st_size, sha256=digest(self.archive))
        self.catalog.write_text(json.dumps(catalog), encoding='utf-8')
        with self.assertRaises(ValueError):
            nl.check(self.bundle, CODE)

    def test_failed_rebuild_keeps_the_whole_previous_bundle(self):
        nl.build(self.root, CODE)
        before = self.snapshot()
        self.assertIn(Path('data/library-data/catalog.json'), before)
        self.assertIn(Path('data/pack.json'), before)
        # A new source digest makes accidental publication observable even for a deterministic build.
        with zipfile.ZipFile(self.source, 'a') as z:
            z.comment = b'new snapshot'
        nl.REGIONS[CODE] = self.pin()
        rename = Path.rename

        def fail_swap(src, dst):
            if src.name == 'build.new':
                self.assertFalse(self.bundle.exists())
                raise OSError('swap')
            return rename(src, dst)

        for step, failure in [
                ('database', mock.patch.object(build_map, 'build', side_effect=OSError('database'))),
                ('archive', mock.patch.object(nl, 'package', side_effect=OSError('archive'))),
                ('swap', mock.patch.object(Path, 'rename', fail_swap))]:
            with self.subTest(step=step):
                with failure, self.assertRaisesRegex(OSError, step):
                    nl.build(self.root, CODE)
                self.assertEqual(self.snapshot(), before)
                self.assertFalse((self.bundle.parent / 'build.new').exists())

    def test_refuses_to_replace_preview_with_unexpected_files(self):
        nl.build(self.root, CODE)
        note = self.bundle / 'data' / 'note-marker.txt'
        note.write_text('keep me\n', encoding='utf-8')
        before = self.snapshot()
        with mock.patch.object(build_map, 'build') as convert:
            with self.assertRaisesRegex(ValueError, 'note-marker.txt'):
                nl.build(self.root, CODE)
            convert.assert_not_called()
        self.assertEqual(self.snapshot(), before)
        self.assertFalse((self.bundle.parent / 'build.new').exists())

        # Also catch a file created in the preview directory while a build is running.
        note.unlink()
        nested = self.bundle / 'data' / 'notes' / 'mid-build.txt'
        real_package = nl.package

        def drop_file_mid_build(bundle, code):
            real_package(bundle, code)
            nested.parent.mkdir()
            nested.write_text('created mid-build\n', encoding='utf-8')

        with mock.patch.object(nl, 'package', drop_file_mid_build):
            with self.assertRaisesRegex(ValueError, 'notes'):
                nl.build(self.root, CODE)
        self.assertEqual(nested.read_text(encoding='utf-8'), 'created mid-build\n')
        self.assertFalse((self.bundle.parent / 'build.new').exists())
        self.assertFalse((self.bundle.parent / 'build.old').exists())

    def test_cleanup_failure_publishes_new_build_and_retains_old(self):
        nl.build(self.root, CODE)
        v1 = self.snapshot()
        with zipfile.ZipFile(self.source, 'a') as z:
            z.comment = b'second snapshot'
        nl.REGIONS[CODE] = self.pin()

        real_rmtree = nl.shutil.rmtree

        def fail_old_cleanup(path, *args, **kwargs):
            if Path(path).name == 'build.old':
                raise PermissionError('locked old preview')
            return real_rmtree(path, *args, **kwargs)

        err = io.StringIO()
        with mock.patch.object(nl.shutil, 'rmtree', fail_old_cleanup), redirect_stderr(err):
            counts = nl.build(self.root, CODE)

        self.assertEqual(counts['retained_old'], 'build.old')
        self.assertIn('locked old preview', counts['cleanup_error'])
        self.assertIn('published new build', err.getvalue())
        self.assertTrue(err.getvalue().isascii())
        # New build is live and verified; old bundle is preserved separately in build.old.
        nl.check(self.bundle, CODE)
        v2 = self.snapshot()
        self.assertNotEqual(v2, v1)
        old = self.bundle.parent / 'build.old'
        self.assertEqual({p.relative_to(old): digest(p) for p in old.rglob('*') if p.is_file()}, v1)
        self.assertFalse((self.bundle.parent / 'build.new').exists())
        # A follow-up build refuses until build.old is inspected and removed, keeping v2 intact.
        with self.assertRaisesRegex(ValueError, 'build.old'):
            nl.build(self.root, CODE)
        self.assertEqual(self.snapshot(), v2)
