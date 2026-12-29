"""Offline Czech pilot tests. Only the small XML extraction test needs pyosmium."""
import hashlib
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

from tools import build_pilot_cz as cz


def box(x, y, width, height):
    return [[x, y], [x + width, y], [x + width, y + height], [x, y + height], [x, y]]


def place(name, lon, lat):
    return name, 'town', 'Czechia (OpenStreetMap)', lat, lon, 2, 'OpenStreetMap'


def fixture():
    # A city in a hole, a detached piece, a genuine unfilled hole and shared borders.
    prague = box(13.5, 49.5, 0.25, 0.25)
    features, places, pois = [], [], []
    for i, (code, name) in enumerate(cz.TOWNS.items()):
        x, y = 13 + (i % 5), 49 + (i // 5) * 0.5
        geometry = {'type': 'Polygon', 'coordinates': [box(x, y, 1, 0.5)]}
        lon, lat = x + 0.1, y + 0.1
        if code == 'CZ-10':
            geometry['coordinates'] = [prague]
            lon, lat = 13.6, 49.6
        elif code == 'CZ-20':
            geometry['coordinates'] = [box(13, 49, 2, 1), prague, box(14.5, 49.2, 0.1, 0.1)]
        elif code == 'CZ-31':
            geometry = {'type': 'MultiPolygon', 'coordinates': [geometry['coordinates'], [box(12, 49, 0.2, 0.2)]]}
        elif code in ('CZ-42', 'CZ-51'):
            geometry['coordinates'] = [box(x, 50.5, 1, 0.25)]
            lat = 50.6
        features.append({'properties': {'shapeISO': code}, 'geometry': geometry})
        places.append(place(name, lon, lat))
        pois.append(('clinic', '', lon, lat))
        if code == 'CZ-63':
            places.append(place('Žďár nad Sázavou', lon, lat))
    places.extend([places[0], place('á č ď é ě í ň ó ř š ť ú ů ý ž', 12.1, 49.1)])
    pois.extend([pois[0], ('pharmacy', 'Lékárna', 15, 49.25)])
    for name, point in {**cz.FOREIGN, 'Hole': (14.55, 49.25), 'Fringe': (12.21, 49.1)}.items():
        places.append(place(name, *point))
        pois.append(('hospital', name, *point))
    return {'type': 'FeatureCollection', 'features': features[::-1]}, places, pois


class Pilot(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.live = self.root / 'build'
        self.stage = self.root / 'build.new'
        self.old = self.root / 'build.old'
        self.pbf, self.adm = self.root / 'test.pbf', self.root / 'test.geojson'
        shape, self.places, self.pois = fixture()
        self.adm.write_bytes(json.dumps(shape).encode())
        self.pbf.write_bytes(b'local sample')
        for path, pin in [(self.pbf, cz.OSM), (self.adm, cz.ADM1)]:
            self.enterContext(mock.patch.dict(pin, bytes=path.stat().st_size,
                                              sha256=hashlib.sha256(path.read_bytes()).hexdigest()))
        self.reader = self.enterContext(mock.patch.object(cz, 'extract', return_value=(self.places, self.pois)))

    def build(self):
        return cz.build(self.root, self.pbf, self.adm)

    def contents(self, folder):
        return {p.relative_to(folder): p.read_bytes() for p in folder.rglob('*') if p.is_file()}

    def test_regions_holes_detached_piece_and_shared_edge(self):
        regions = cz.Regions(self.adm)
        self.assertEqual(regions.locate(13.6, 49.6), 'CZ-10')
        self.assertEqual(regions.locate(14.1, 49.1), 'CZ-20')
        self.assertEqual(regions.locate(12.1, 49.1), 'CZ-31')
        self.assertEqual(regions.locate(15, 49.25), 'CZ-20')
        self.assertEqual(regions.locate(15, 49), 'CZ-20')
        self.assertIsNone(regions.locate(14.55, 49.25))
        for point in cz.FOREIGN.values():
            self.assertIsNone(regions.locate(*point))

    def test_clipped_search_credits_counts_and_repeatability(self):
        report = self.build()
        original = self.contents(self.live)
        self.assertEqual(json.loads(original[Path('build.json')]), report)
        info = json.loads(original[Path('map-set.json')])
        self.assertEqual(info, report['map'])
        self.assertEqual(info['bytes'], sum(len(v) for p, v in original.items() if p.suffix == '.sqlite'))
        self.assertEqual(report['regions']['CZ-10'], {'place': 1, 'poi': 1})
        self.assertEqual(report['regions']['CZ-20'], {'place': 1, 'poi': 2})
        self.assertEqual(report['regions']['CZ-31']['place'], 2)
        for filename, table in cz.DATABASES.items():
            path = cz.GEO / filename
            self.assertEqual(report['sha256'][path.as_posix()], hashlib.sha256(original[path]).hexdigest())
            self.assertEqual(report['counts'][table]['outside'], 8)
            with closing(sqlite3.connect(self.live / path)) as db:
                self.assertEqual(db.execute('PRAGMA integrity_check').fetchall(), [('ok',)])
                meta = dict(db.execute('SELECT * FROM build_meta'))
                for credit in ('© OpenStreetMap contributors (ODbL 1.0)', 'https://www.geoboundaries.org/',
                               'ČÚZK, 2021', 'CC BY 4.0'):
                    self.assertIn(credit, meta['credit'])
                    self.assertIn(credit, info['credit'])
                self.assertEqual(json.loads(meta['osm']), info['sources']['osm'])
                self.assertEqual(json.loads(meta['boundary']), info['sources']['boundary'])
                names = [name for name, in db.execute(f'SELECT name FROM {table}')]
                self.assertFalse(set(names) & (set(cz.FOREIGN) | {'Hole', 'Fringe'}))
                self.assertEqual(len(names), 16 if table == 'place' else 15)
                if table == 'poi':
                    self.assertEqual(names.count(''), 14)
                    self.assertFalse(db.execute('SELECT 1 FROM feat JOIN feat_idx USING(id)').fetchall())
                    continue
                for query, name in [('Plzen', 'Plzeň'), ('Ceske Budejovice', 'České Budějovice'),
                                    ('Usti nad Labem', 'Ústí nad Labem'), ('Hradec Kralove', 'Hradec Králové'),
                                    ('Zdar nad Sazavou', 'Žďár nad Sázavou'),
                                    ('a c d e e i n o r s t u u y z', 'á č ď é ě í ň ó ř š ť ú ů ý ž')]:
                    for text in (query, name):
                        hits = db.execute('SELECT name FROM place_fts WHERE place_fts MATCH ?', (f'"{text}"',))
                        self.assertEqual(hits.fetchall(), [(name,)])
        self.assertEqual(self.build(), report)
        self.assertEqual(self.contents(self.live), original)
        self.assertFalse(self.old.exists())

    def test_wrong_digest_and_size_refused_before_extraction(self):
        for source in (self.pbf, self.adm):
            data = source.read_bytes()
            for damaged in (data[:-1], data[:-1] + b'!'):
                source.write_bytes(damaged)
                with self.assertRaisesRegex(ValueError, 'SHA-256'):
                    self.build()
            source.write_bytes(data)
        self.reader.assert_not_called()
        self.assertFalse(self.stage.exists())

    def test_failure_during_database_receipt_or_rename_rolls_back(self):
        self.build()
        original = self.contents(self.live)
        self.pois.append(('fuel', 'New', 14.1, 49.1))
        rename = Path.rename

        def fail_publish(src, dst):
            if src == self.stage:
                self.assertTrue(self.old.is_dir())
                raise OSError('swap')
            return rename(src, dst)

        for failure in (mock.patch.object(cz, 'databases', side_effect=OSError('db')),
                        mock.patch.object(cz, 'receipts', side_effect=OSError('receipt')),
                        mock.patch.object(Path, 'rename', fail_publish)):
            with failure, self.assertRaises(OSError):
                self.build()
            self.assertEqual(self.contents(self.live), original)
            self.assertFalse(self.old.exists())
            self.assertFalse(self.stage.exists())

    def test_unknown_files_directories_and_changed_library_survive(self):
        self.build()
        self.reader.reset_mock()
        extra = self.live / 'derived' / 'notes'
        extra.mkdir()
        with self.assertRaises(ValueError):
            self.build()
        extra.rmdir()
        extra.write_bytes(b'private')
        with self.assertRaises(ValueError):
            self.build()
        self.assertEqual(extra.read_bytes(), b'private')
        extra.unlink()
        for rel in ('library-data/catalog.json', 'derived/geo/places.sqlite'):
            path = self.live / rel
            original = path.read_bytes()
            path.write_bytes(b'private')
            with self.assertRaises(ValueError):
                self.build()
            self.assertEqual(path.read_bytes(), b'private')
            path.write_bytes(original)
        self.reader.assert_not_called()

    def test_mid_build_personal_file_survives(self):
        self.build()
        extra = self.live / 'library-data' / 'notes.txt'

        def add_file(pbf):
            extra.write_bytes(b'private')
            return self.places, self.pois

        self.reader.side_effect = add_file
        with self.assertRaisesRegex(ValueError, 'unexpected'):
            self.build()
        self.assertEqual(extra.read_bytes(), b'private')
        self.assertFalse(self.old.exists())

    def test_links_before_and_during_rebuild_are_not_followed(self):
        self.build()
        # An allowed path with exactly the expected content. Only the link should trigger refusal.
        link = self.live / 'library-data'
        dest = self.root / 'personal'
        shutil.copytree(link, dest)
        probe = self.root / 'probe'
        try:
            probe.symlink_to(dest, target_is_directory=True)
        except OSError:
            # FAT/exFAT and restricted Windows accounts cannot create links. Simulate lstat there.
            original = Path.lstat

            def substitute():
                def lstat(path):
                    if path == link:
                        return mock.Mock(st_mode=stat.S_IFLNK, st_file_attributes=0)
                    return original(path)
                self.enterContext(mock.patch.object(Path, 'lstat', lstat))
        else:
            probe.unlink()

            def substitute():
                link.rename(self.root / 'original')
                link.symlink_to(dest, target_is_directory=True)

        def add_link(pbf):
            substitute()
            return self.places, self.pois

        self.reader.side_effect = add_link
        with self.assertRaisesRegex(ValueError, 'unsafe'):
            self.build()
        self.reader.reset_mock()
        with self.assertRaisesRegex(ValueError, 'unsafe'):
            self.build()
        self.reader.assert_not_called()
        self.assertEqual((dest / 'catalog.json').read_bytes(), b'[]\n')

    def test_stray_staging_directory_is_never_reused_or_removed(self):
        self.stage.mkdir()
        note = self.stage / 'note.txt'
        note.write_bytes(b'private')
        with self.assertRaisesRegex(ValueError, 'build.new'):
            self.build()
        self.reader.assert_not_called()
        self.assertEqual(note.read_bytes(), b'private')

    def test_cleanup_warning_retains_old_and_blocks_next_build(self):
        self.build()
        original = self.contents(self.live)
        self.pois.append(('fuel', 'New', 14.1, 49.1))
        log = io.StringIO()
        with mock.patch.object(shutil, 'rmtree', side_effect=OSError('Plzeň')), redirect_stderr(log):
            report = self.build()
        self.assertIn('warning', log.getvalue())
        self.assertTrue(log.getvalue().isascii())
        self.assertEqual(Path(report['retained_old']), self.old)
        self.assertIn('Plzeň', report['cleanup_error'])
        self.assertEqual(self.contents(self.old), original)
        self.assertEqual(cz.preview(self.live)['counts']['poi']['rows'], 16)
        with self.assertRaisesRegex(ValueError, 'build.old'):
            self.build()

    def test_interrupted_swap_sole_old_preserves_and_guides_restore(self):
        self.build()
        original = self.contents(self.live)
        self.live.rename(self.old)
        self.assertFalse(self.live.exists())
        self.reader.reset_mock()
        with self.assertRaises(ValueError) as ctx:
            self.build()
        message = str(ctx.exception)
        self.assertTrue(message.isascii())
        self.assertIn(str(self.old), message)
        self.assertIn(str(self.live), message)
        self.assertIn('restore', message)
        self.assertIn('preserve', message)
        self.assertIn('discard', message)
        self.assertIn('verification', message)
        self.assertNotIn('inspect and remove', message)
        self.reader.assert_not_called()
        self.assertFalse(self.live.exists())
        self.assertFalse(self.stage.exists())
        self.assertEqual(self.contents(self.old), original)
        self.old.rename(self.live)
        self.assertEqual(cz.preview(self.live)['counts']['place']['rows'], 16)


class Sources(unittest.TestCase):
    def test_pins_match_proposal(self):
        proposal = json.loads((Path(__file__).resolve().parents[2] / 'docs/regions-cz-proposed.json').read_bytes())
        for pin, key, url in [(cz.OSM, 'osm_extract', 'download'), (cz.ADM1, 'bbox_source', 'url')]:
            self.assertEqual(pin['url'], proposal[key][url])
            for field in ('bytes', 'sha256'):
                self.assertEqual(pin[field], proposal[key][field])

    def test_osm_nodes_and_area(self):
        try:
            import osmium  # noqa: F401
        except ImportError:
            self.skipTest('pyosmium is optional for the app test suite')
        with tempfile.TemporaryDirectory() as tmp:
            sample = Path(tmp) / 'cz.osm'
            sample.write_text("""<osm version="0.6">
              <node id="1" lat="50" lon="14"><tag k="place" v="city"/><tag k="name" v="Praha"/></node>
              <node id="2" lat="50" lon="15"/><node id="3" lat="51" lon="15"/>
              <node id="4" lat="50" lon="16"><tag k="emergency" v="defibrillator"/></node>
              <way id="5"><nd ref="2"/><nd ref="3"/><nd ref="4"/><nd ref="2"/>
                <tag k="amenity" v="hospital"/></way></osm>""", encoding='utf-8')
            places, pois = cz.extract(sample)
            self.assertEqual([p[0] for p in places], ['Praha'])
            self.assertEqual([p[:2] for p in pois], [('hospital', '')])
            self.assertAlmostEqual(pois[0][2], 15 + 1/3)
            self.assertAlmostEqual(pois[0][3], 50 + 1/3)
