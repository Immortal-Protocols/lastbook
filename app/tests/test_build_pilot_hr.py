"""Offline Croatia preview regressions. The small OSM fixture uses the builder's pyosmium dependency."""
import hashlib
import importlib.util
import io
import json
import shutil
import sqlite3
import stat
import tempfile
import unittest
from contextlib import closing, redirect_stderr
from pathlib import Path
from unittest import mock

from engine.setup import install
from tools import build_pilot_hr as hr


def box(x, y, width=1):
    return [[x, y], [x + width, y], [x + width, y + width], [x, y + width], [x, y]]


def boundaries():
    features = []
    for i, code in enumerate(hr.CODES):
        geometry = {'type': 'Polygon', 'coordinates': [box(20 + i, 45)]}
        if code == 'HR-18':
            geometry = {'type': 'MultiPolygon', 'coordinates': [
                [box(13, 43, 3), box(14, 44)], [box(17, 42)]]}
        features.append({'properties': {'shapeISO': code}, 'geometry': geometry})
    return {'type': 'FeatureCollection', 'features': features}


class CountyTests(unittest.TestCase):
    def test_islands_holes_edges_and_concave_coast(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'counties.json'
            doc = boundaries()
            path.write_text(json.dumps(doc), encoding='utf-8')
            pieces = hr.counties(path)
            self.assertEqual(hr.county_at(pieces, 17.5, 42.5), 'HR-18')
            self.assertEqual(hr.county_at(pieces, 21, 45.5), 'HR-01')
            self.assertEqual(hr.county_at(pieces, 13, 43), 'HR-18')
            self.assertIsNone(hr.county_at(pieces, 14.5, 44.5))
            self.assertIsNone(hr.county_at(pieces, 16.5, 43))
            doc['features'].pop()
            path.write_text(json.dumps(doc), encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'HR-21'):
                hr.counties(path)
        ring = [(0, 0), (4, 0), (4, 4), (3, 4), (3, 1), (1, 1), (1, 4), (0, 4), (0, 0)]
        self.assertFalse(hr.Ring(ring).contains(2, 2))
        self.assertEqual(hr.island_point([ring], 2, 2), (0.5, 2))
        self.assertIsNone(hr.island_point([ring], 0.5, 2))

    def test_only_backup_requires_restoration_before_any_other_work(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            old = root / 'build.old'
            old.mkdir()
            (old / 'keep').write_bytes(b'only copy')
            with self.assertRaisesRegex(ValueError, r'restore build\.old/ to build/'):
                hr.build(root, root / 'absent.pbf', root / 'absent.json')
            self.assertEqual((old / 'keep').read_bytes(), b'only copy')
            self.assertFalse((root / 'build.new').exists())

    def test_pins_reject_size_and_same_size_damage(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'sample'
            pin = {'bytes': 3, 'sha256': hashlib.sha256(b'abc').hexdigest()}
            for content in (b'ab', b'abd'):
                path.write_bytes(content)
                with self.assertRaisesRegex(ValueError, 'SHA-256'):
                    hr.verify_source(path, pin)


QUERIES = {
    'Šibenik': ('Sibenik',), 'Čakovec': ('Cakovec',), 'Varaždin': ('Varazdin',), 'Gospić': ('Gospic',),
    'Poreč': ('Porec', 'Parenzo'), 'Đakovo': ('Dakovo', 'Djakovo'), 'Brač': ('Brac',),
    'Korčula': ('Korcula',), 'Dubrovnik': (), 'Pula': ('Pola',), 'Rovinj': ('Rovigno',),
}


def sample_osm():
    nodes = ['<osm version="0.6">']
    for n, name in enumerate(QUERIES, 1):
        alias = {'Pula': 'Pola', 'Rovinj': 'Rovigno', 'Poreč': 'Parenzo'}.get(name)
        tags = f'<tag k="name:it" v="{alias}"/><tag k="name:en" v="Other"/>' if alias else ''
        lon, lat = (17.5, 42.5) if name == 'Dubrovnik' else (13.5, 45.5)
        nodes.append(f'<node id="{n}" lat="{lat}" lon="{lon}"><tag k="place" v="town"/>'
                     f'<tag k="name" v="{name}"/>{tags}</node>')
    nodes.append("""
      <node id="20" lat="44.5" lon="14.5"><tag k="place" v="city"/><tag k="name" v="Outside"/></node>
      <node id="21" lat="43" lon="16.5"><tag k="place" v="islet"/><tag k="name" v="Offshore"/></node>
      <node id="22" lat="43" lon="16.5"><tag k="amenity" v="clinic"/></node>
      <node id="23" lat="45.5" lon="13.5"><tag k="amenity" v="drinking_water"/><tag k="drinking_water" v="no"/></node>
      <node id="24" lat="45.5" lon="13.5"><tag k="amenity" v="shelter"/><tag k="shelter_type" v="public_transport"/></node>
      <node id="25" lat="43.3" lon="13.3"/><node id="26" lat="43.3" lon="13.4"/>
      <node id="27" lat="43.4" lon="13.4"/><node id="28" lat="43.4" lon="13.3"/>
      <node id="31" lat="43.5" lon="13.5"/><node id="32" lat="43.5" lon="15.5"/>
      <node id="33" lat="45.5" lon="15.5"/><node id="34" lat="45.5" lon="15"/>
      <node id="35" lat="44" lon="15"/><node id="36" lat="44" lon="14"/>
      <node id="37" lat="45.5" lon="14"/><node id="38" lat="45.5" lon="13.5"/>
      <way id="30"><nd ref="25"/><nd ref="26"/><nd ref="27"/><nd ref="28"/><nd ref="25"/>
        <tag k="amenity" v="hospital"/></way>
      <way id="40"><nd ref="31"/><nd ref="32"/><nd ref="33"/><nd ref="34"/><nd ref="35"/>
        <nd ref="36"/><nd ref="37"/><nd ref="38"/><nd ref="31"/>
        <tag k="place" v="island"/><tag k="name" v="Bent Island"/></way>
    </osm>""")
    return ''.join(nodes)


@unittest.skipUnless(importlib.util.find_spec('osmium'), 'needs the offline map builder dependency osmium')
class PreviewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.base = Path(tmp.name)
        cls.osm = cls.base / 'tiny.osm'
        cls.boundary = cls.base / 'tiny.json'
        cls.osm.write_text(sample_osm(), encoding='utf-8')
        cls.boundary.write_text(json.dumps(boundaries()), encoding='utf-8')
        for path, pin in ((cls.osm, hr.PBF), (cls.boundary, hr.ADM1)):
            patch = mock.patch.dict(pin, bytes=path.stat().st_size, sha256=hr.sha256(path))
            patch.start()
            cls.addClassCleanup(patch.stop)
        cls.result = hr.build(cls.base, cls.osm, cls.boundary)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=self.base)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.live = self.root / 'build'
        self.old = self.root / 'build.old'
        shutil.copytree(self.base / 'build', self.live)

    def rebuild(self):
        return hr.build(self.root, self.osm, self.boundary)

    def test_zip_round_trip_metadata_integrity_and_search(self):
        result = self.result
        self.assertEqual(result['counts'], {'places': len(QUERIES) + 1, 'poi': 2})
        change, = result['coverage']['island_changes']
        self.assertEqual(change['name'], 'Bent Island')
        self.assertAlmostEqual(change['centroid'][0], 14.5)
        self.assertAlmostEqual(change['point'][0], 13.75)
        self.assertEqual(result['coverage']['counties']['HR-18'], result['counts'])
        self.assertEqual({r['kind'] for r in result['coverage']['unmatched']}, {'city', 'islet', 'clinic'})
        unpacked = install.unpack(self.live / hr.ARCHIVE, self.root / 'unpacked', result['archive']['installed_bytes'],
                                  mock.Mock(), lambda *_: None, allowed=install.map_member)
        info = install.check_map(unpacked)
        self.assertEqual(info['name'], 'HR')
        self.assertEqual(info['credit'], result['credit'])
        self.assertIn('© OpenStreetMap contributors (ODbL 1.0)', info['credit'])
        self.assertIn('geoBoundaries', info['credit'])
        for name in hr.DBS:
            self.assertEqual(hr.sha256(unpacked / name), info['sha256'][name])
            with closing(sqlite3.connect(unpacked / name)) as db:
                self.assertEqual(db.execute('PRAGMA integrity_check').fetchall(), [('ok',)])
                self.assertEqual(dict(db.execute('SELECT * FROM build_meta'))['credit'], info['credit'])
                if name.endswith('national.sqlite'):
                    self.assertEqual(set(db.execute('SELECT cls FROM poi')), {('water_point',), ('hospital',)})
                    self.assertEqual(db.execute('SELECT count(*) FROM feat_idx JOIN feat USING(id)').fetchone(), (0,))
                else:
                    for target, aliases in QUERIES.items():
                        for query in (target, *aliases):
                            with self.subTest(query=query):
                                rows = db.execute('SELECT name FROM place_fts WHERE place_fts MATCH ?', (f'"{query}"*',))
                                self.assertIn((target,), rows.fetchall())
        self.assertEqual(self.rebuild(), result)
        self.assertFalse(self.old.exists())

    def test_corrupt_inputs_preserve_live_preview(self):
        for source in (self.boundary, self.osm):
            damaged = self.root / source.name
            damaged.write_bytes(b'!' + source.read_bytes()[1:])
            with mock.patch.object(hr, 'databases') as make:
                with self.assertRaisesRegex(ValueError, 'SHA-256'):
                    hr.build(self.root, damaged if source == self.osm else self.osm,
                             damaged if source == self.boundary else self.boundary)
                make.assert_not_called()
        self.assertEqual(hr.preview(self.live), hr.encoded(self.result))

    def test_database_zip_and_publish_failure_restore_all_files(self):
        rename = Path.rename

        def fail_swap(path, dest):
            if path.name == 'build.new':
                raise OSError('swap')
            return rename(path, dest)

        for fault in (mock.patch.object(hr, 'databases', side_effect=OSError('db')),
                      mock.patch.object(hr.zipfile.ZipFile, 'writestr', side_effect=OSError('zip')),
                      mock.patch.object(Path, 'rename', fail_swap)):
            with fault, self.assertRaises(OSError):
                self.rebuild()
            self.assertEqual(hr.preview(self.live), hr.encoded(self.result))
            self.assertFalse((self.root / 'build.new').exists())
            self.assertFalse(self.old.exists())

    def test_personal_file_before_and_during_rebuild(self):
        personal = self.live / 'data/derived/geo/čuvaj.txt'
        validate = hr.validate

        def add_personal(*args):
            validate(*args)
            personal.write_bytes(b'keep me')

        with mock.patch.object(hr, 'validate', add_personal), self.assertRaisesRegex(ValueError, 'Unexpected'):
            self.rebuild()
        with mock.patch.object(hr, 'databases') as make, self.assertRaisesRegex(ValueError, 'Unexpected'):
            self.rebuild()
        make.assert_not_called()
        self.assertEqual(personal.read_bytes(), b'keep me')
        self.assertFalse(self.old.exists())

    def test_modified_files_and_unexpected_directory_refused(self):
        library = self.live / 'data/library-data'
        library.mkdir()
        with self.assertRaisesRegex(ValueError, 'Unexpected'):
            self.rebuild()
        library.rmdir()
        for rel in ('data/' + hr.DBS[0], hr.ARCHIVE, 'data/map-set.json'):
            path = self.live / rel
            original = path.read_bytes()
            path.write_bytes(b'X' + original[1:])
            with self.assertRaisesRegex(ValueError, 'Modified'):
                self.rebuild()
            self.assertEqual(path.read_bytes()[:1], b'X')
            path.write_bytes(original)

    def test_link_in_place_of_expected_database_refused(self):
        path = self.live / 'data' / hr.DBS[0]
        target = self.root / 'outside'
        path.rename(target)
        try:
            path.symlink_to(target)
        except OSError:  # Some Windows volumes cannot create links. Simulate lstat on that file only.
            shutil.copyfile(target, path)
            lstat = Path.lstat
            link = mock.Mock(st_mode=stat.S_IFLNK, st_file_attributes=0)
            patch = mock.patch.object(Path, 'lstat', lambda p: link if p == path else lstat(p))
            patch.start()
            self.addCleanup(patch.stop)
        with self.assertRaisesRegex(ValueError, 'link'):
            self.rebuild()
        self.assertEqual(hr.sha256(target), self.result['sha256'][hr.DBS[0]])

    def test_junction_appearing_mid_build_is_not_followed(self):
        lstat = Path.lstat
        validate = hr.validate

        def inject(*args):
            validate(*args)
            junction = mock.Mock(st_mode=stat.S_IFDIR, st_file_attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT)
            patch = mock.patch.object(Path, 'lstat', lambda p: junction if p == self.live / 'data' else lstat(p))
            patch.start()
            self.addCleanup(patch.stop)

        with mock.patch.object(hr, 'validate', inject), self.assertRaisesRegex(ValueError, 'link'):
            self.rebuild()
        self.assertTrue(self.live.is_dir())
        self.assertFalse(self.old.exists())

    def test_cleanup_warning_preserves_new_and_blocks_next_build(self):
        extract = hr.extract

        def changed(*args):
            rows = extract(*args)
            rows.pois.append(('clinic', 'New', 13.5, 45.5))
            return rows

        stderr = io.StringIO()
        with mock.patch.object(hr, 'extract', changed), redirect_stderr(stderr), \
                mock.patch.object(shutil, 'rmtree', side_effect=OSError('locked č')):
            result = self.rebuild()
        self.assertTrue(result['retained_old'])
        self.assertIn('locked', result['cleanup_error'])
        self.assertTrue(stderr.getvalue().isascii())
        self.assertIn('WARNING', stderr.getvalue())
        self.assertEqual(hr.preview(self.old), hr.encoded(self.result))
        self.assertEqual(json.loads(hr.preview(self.live))['counts']['poi'], 3)
        with self.assertRaisesRegex(ValueError, 'build.old'):
            self.rebuild()
