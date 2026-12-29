"""Offline checks for the JP-37 pilot. Only the OSM XML integration test needs osmium."""
import hashlib
import importlib.util
import io
import json
import shutil
import sqlite3
import stat
import tempfile
import unittest
import zipfile
from contextlib import closing, redirect_stderr
from dataclasses import replace
from pathlib import Path
from unittest import mock

from engine.setup import install
from tools import build_pilot_jp_kagawa as jp


def box(x, y, width=.06):
    return [[x, y], [x + width, y], [x + width, y + width], [x, y + width], [x, y]]


def feature(name, code, polygons):
    return dict(type='Feature', properties=dict(N03_001=name, N03_007=code),
                geometry=dict(type='MultiPolygon', coordinates=polygons))


NEIGHBOURS = [('徳島', '36', 134.55, 34.07), ('愛媛', '38', 133.55, 33.98),
              ('高知', '39', 133.80, 33.87), ('岡山', '33', 133.90, 34.65)]


def boundary():
    # Match the pinned export's one-Feature-per-line layout. A hole and a detached island.
    features = [feature('香川県', '37000', [[box(134, 34.3), box(134.01, 34.31, .01)], [box(134.24, 34.47)]])]
    features += [feature(name + '県', code + '000', [[box(x - .01, y - .01)]])
                 for name, code, x, y in NEIGHBOURS]
    rows = (json.dumps(f, ensure_ascii=False) for f in features)
    return ('{\n"type": "FeatureCollection",\n"features": [\n' + ',\n'.join(rows) + '\n]\n}\n').encode()


def osm_xml():
    rows = [
        (134.04, 34.34, dict(name='高松市', place='city',
                              **{'name:ja': '高松市', 'name:zh': '高松市', 'name:en': 'Takamatsu',
                                 'name:ja-Hira': 'たかまつし', 'name:ja-Latn': 'Takamatsu-shi'})),
        (134.27, 34.50, dict(name='小豆島', place='island',
                              **{'name:ja_rm': 'Shōdoshima', 'name:ja-Hira': 'しょうどしま', 'name:ja-Kana': 'ショウドシマ'})),
        (134.03, 34.33, dict(amenity='shelter', shelter_type='basic_hut')),
        (134.045, 34.345, dict(amenity='shelter', shelter_type='public_transport', name='バス停')),
        (134.03, 34.33, dict(emergency='defibrillator')),
        (134.26, 34.49, dict(amenity='clinic', name='島の医院')),
        (134.015, 34.315, dict(place='locality', name='港')),
        (134.19, 34.46, dict(amenity='fuel')),
        (132.1, 34.34, dict(amenity='fuel')),
    ]
    for name, _, lon, lat in NEIGHBOURS:
        rows.extend([(lon, lat, dict(name=name, place='town')), (lon, lat, dict(name=name, amenity='hospital'))])
    nodes = []
    for i, (x, y, tags) in enumerate(rows, 1):
        content = ''.join(f'<tag k="{k}" v="{v}"/>' for k, v in tags.items())
        nodes.append(f'<node id="{i}" lon="{x}" lat="{y}">{content}</node>')
    return ('<osm version="0.6">' + ''.join(nodes) + '</osm>').encode()


def pinned(pin, path):
    return replace(pin, bytes=path.stat().st_size, sha256=hashlib.sha256(path.read_bytes()).hexdigest())


def snapshot(folder):
    return {p.relative_to(folder): p.read_bytes() for p in folder.rglob('*') if p.is_file()}


class Pilot(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        # Avoid syncing hundreds of transient SQLite journals on removable test drives.
        connect = sqlite3.connect

        def fixture_db(path, **kwargs):
            db = connect(path, **kwargs)
            if isinstance(path, Path) and self.root in path.parents:
                db.execute('PRAGMA journal_mode=MEMORY')
                db.execute('PRAGMA synchronous=OFF')
            return db

        self.enterContext(mock.patch.object(sqlite3, 'connect', fixture_db))
        self.live = self.root / 'build'
        self.old = self.root / 'build.old'
        self.pbf = self.root / 'sample.osm'
        self.pbf.write_bytes(osm_xml())
        self.member = self.root / jp.MEMBER
        self.member.write_bytes(boundary())
        self.archive = self.root / 'N03.zip'
        with zipfile.ZipFile(self.archive, 'w', zipfile.ZIP_DEFLATED) as z:
            z.write(self.member, jp.MEMBER)
        self.enterContext(mock.patch.multiple(jp, PBF=pinned(jp.PBF, self.pbf), ZIP=pinned(jp.ZIP, self.archive),
                                              N03=pinned(jp.N03, self.member), POLYGONS=2))
        # Exercise publication and validation even on machines without the optional OSM reader.
        self.rows = ([('高松市', 'city', 'たかまつし · Takamatsu · Kagawa (OpenStreetMap)', 34.34, 134.04, 1, 'OpenStreetMap')],
                     [('shelter', '', 134.03, 34.33)])
        self.reader = mock.patch.object(jp, 'extract', return_value=self.rows)
        self.reader.start()
        self.addCleanup(self.reader.stop)

    def build(self, boundary=None):
        return jp.build(self.root, self.pbf, boundary or self.archive)

    def test_sloping_coast_and_shared_border(self):
        bounds = jp.Boundaries()
        bounds.add('JP-36', [box(134, 34, .5)])
        bounds.add('JP-37', [[[134, 34], [134.5, 34], [134, 34.5], [134, 34]]])
        self.assertEqual(bounds.owner(134.125, 34.125), 'JP-37')
        self.assertEqual(bounds.owner(134.25, 34.25), 'JP-37')
        self.assertEqual(bounds.owner(134.375, 34.375), 'JP-36')

    def test_components_holes_boundaries_and_neighbours(self):
        for source in (self.archive, self.member):
            b = jp.load_boundary(source)
            self.assertEqual(b.count, 2)
            for point in [(134.04, 34.34), (134.27, 34.50), (134, 34.3), (134.01, 34.315)]:
                self.assertEqual(b.owner(*point), 'JP-37')
            for point in [(134.015, 34.315), (134.19, 34.46), (34.34, 134.04)]:
                self.assertIsNone(b.owner(*point))
            for _, code, x, y in NEIGHBOURS:
                self.assertEqual(b.owner(x, y), 'JP-' + code)
        with mock.patch.object(jp, 'POLYGONS', 3), self.assertRaisesRegex(ValueError, '3 Kagawa polygons'):
            self.build()
        self.member.write_bytes(boundary().replace(b'37000', b'36000'))
        with mock.patch.object(jp, 'N03', pinned(jp.N03, self.member)), self.assertRaisesRegex(ValueError, 'name and code'):
            self.build(self.member)

    @unittest.skipUnless(importlib.util.find_spec('osmium'), 'install osmium for the XML integration test')
    def test_osm_search_clipping_and_unmatched(self):
        self.reader.stop()
        report = self.build()
        stats = report['clipping']
        self.assertEqual((stats['places']['candidates'], stats['poi']['candidates']), (7, 7))
        for layer in stats.values():
            self.assertEqual(layer['neighbours'], {'JP-' + code: 1 for _, code, _, _ in NEIGHBOURS})
            self.assertEqual((layer['kept'], layer['unmatched']), (2, 1))
        self.assertEqual(stats['places']['samples'][0]['name'], '港')
        self.assertEqual(stats['poi']['samples'][0]['kind'], 'fuel')
        geo = self.live / 'data' / jp.GEO
        with closing(sqlite3.connect(geo / 'places.sqlite')) as db:
            def hits(q):
                sql = ('SELECT place.name FROM place JOIN place_fts ON place.id=place_fts.rowid '
                       'WHERE place_fts MATCH ?')
                return [r[0] for r in db.execute(sql, (f'"{q}"*',))]
            for q in ('高松', '高松市', 'たかまつ', 'Takamatsu'):
                self.assertEqual(hits(q), ['高松市'])
            for q in ('小豆島', 'しょうどしま', 'ショウドシマ', 'Shōdoshima', 'Shodoshima'):
                self.assertEqual(hits(q), ['小豆島'])
            for q in ('松市', 'タカマツ', '港', '徳島', '高知', '岡山', '愛媛'):
                self.assertEqual(hits(q), [])
        with closing(sqlite3.connect(geo / 'national.sqlite')) as db:
            self.assertEqual(db.execute('SELECT cls,name FROM poi ORDER BY cls').fetchall(),
                             [('clinic', '島の医院'), ('shelter', '')])
            self.assertEqual(db.execute("SELECT count(*) FROM feat_idx WHERE minx > 134.2").fetchone()[0], 1)

    def test_setup_round_trip_provenance_and_repeatability(self):
        report = self.build()
        original = snapshot(self.live)
        self.assertEqual(self.build(), report)
        self.assertEqual(snapshot(self.live), original)
        unpacked = install.unpack(self.live / jp.ARCHIVE, self.root / 'unpacked', report['entry']['installed_bytes'],
                                  mock.Mock(), lambda *_: None, allowed=install.map_member)
        for rel in jp.MEMBERS:
            self.assertEqual((unpacked / rel).read_bytes(), (self.live / 'data' / rel).read_bytes())
        with closing(sqlite3.connect(unpacked / jp.GEO / 'places.sqlite')) as db:
            for q in ('高松', 'たかまつ', 'Takamatsu'):
                self.assertEqual(db.execute('SELECT name FROM place_fts WHERE place_fts MATCH ?',
                                            (f'"{q}"*',)).fetchall(), [('高松市',)])
        info = install.check_map(unpacked)
        self.assertEqual((info['country'], info['name'], info['title']), ('JP', 'JP-37', 'Kagawa'))
        self.assertIn('© OpenStreetMap contributors (ODbL 1.0)', info['credit'])
        self.assertIn(jp.MLIT_CREDIT, info['credit'])
        self.assertIn('行政区域ポリゴンでOSM地点を抽出', jp.MLIT_CREDIT)
        self.assertEqual(info['credit'], report['credit'])
        for word in ('amenity=shelter', '指定緊急避難場所', '指定避難所', 'eight separate', 'tsunami', 'volcanic',
                     'eligibility', 'separate IDs', 'ご利用上の注意.txt', 'municipality', 'offline copies age'):
            self.assertIn(word, report['evacuation_caution'])
        for name in ('places', 'national', 'map'):
            with closing(sqlite3.connect(unpacked / jp.GEO / (name + '.sqlite'))) as db:
                self.assertEqual(db.execute('PRAGMA integrity_check').fetchall(), [('ok',)])
                table = 'build_meta' if name == 'places' else 'meta'
                meta = dict(db.execute('SELECT * FROM ' + table))
                for key in ('credit', 'evacuation_caution'):
                    self.assertEqual(meta[key], info[key])
        self.assertNotIn('archive', self.build(self.member)['sources'])
        for rel in jp.MAP_FILES:
            self.assertEqual((unpacked / rel).read_bytes(), (self.live / 'data' / rel).read_bytes())

    def test_refuse_wrong_hash_size_or_member(self):
        for key in ('PBF', 'ZIP', 'N03'):
            for change in (dict(sha256='0' * 64), dict(bytes=1)):
                with mock.patch.object(jp, key, replace(getattr(jp, key), **change)), self.assertRaises(ValueError):
                    self.build()
        damaged = self.root / 'bad.zip'
        with zipfile.ZipFile(damaged, 'w') as z:
            z.writestr('folder/' + jp.MEMBER, boundary())
        with mock.patch.object(jp, 'ZIP', pinned(jp.ZIP, damaged)), self.assertRaisesRegex(ValueError, 'pinned'):
            self.build(damaged)
        self.assertFalse(self.live.exists())
        self.build()
        before = snapshot(self.live)
        self.member.write_bytes(boundary().replace(b'37000', b'37001'))
        with self.assertRaisesRegex(ValueError, 'SHA-256'):
            self.build(self.member)
        self.pbf.write_bytes(b'bad')
        with self.assertRaisesRegex(ValueError, 'SHA-256'):
            self.build()
        self.assertEqual(snapshot(self.live), before)

    def test_build_failures_preserve_complete_bundle(self):
        self.build()
        original = snapshot(self.live)
        rename = Path.rename

        def fail_swap(path, dest):
            if path.name == 'build.new':
                self.assertTrue(self.old.is_dir())
                raise OSError('injected')
            return rename(path, dest)

        for failure in (mock.patch.object(jp, 'write_databases', side_effect=OSError('injected')),
                        mock.patch.object(jp, 'map_info', side_effect=[json.loads(original[Path('data/map-set.json')]),
                                                                     OSError('injected')]),
                        mock.patch.object(zipfile.ZipFile, 'writestr', side_effect=OSError('injected')),
                        mock.patch.object(Path, 'rename', fail_swap)):
            with failure, self.assertRaisesRegex(OSError, 'injected'):
                self.build()
            self.assertEqual(snapshot(self.live), original)
            self.assertFalse(self.old.exists())
            self.assertFalse((self.root / 'build.new').exists())

    def test_damaged_stage_never_replaces_preview(self):
        self.build()
        original = snapshot(self.live)
        package = jp.package

        def damage(folder, *args):
            receipt = package(folder, *args)
            (folder / 'data/map-set.json').write_bytes(b'{}')
            return receipt

        with mock.patch.object(jp, 'package', damage), self.assertRaises(install.Refused):
            self.build()
        self.assertEqual(snapshot(self.live), original)

    def test_refuse_personal_files_directories_and_changed_library(self):
        self.build()
        original = snapshot(self.live)
        for rel in ('notes.txt', 'data/derived/geo/personal.sqlite', 'data/library-data/catalog.json'):
            path = self.live / rel
            path.write_bytes(b'private')
            with mock.patch.object(jp, 'load_boundary') as load, self.assertRaises(ValueError):
                self.build()
            load.assert_not_called()
            self.assertEqual(path.read_bytes(), b'private')
            if Path(rel) in original:
                path.write_bytes(original[Path(rel)])
            else:
                path.unlink()
        (self.live / 'personal').mkdir()
        with self.assertRaisesRegex(ValueError, 'Unexpected'):
            self.build()
        self.assertTrue((self.live / 'personal').is_dir())
        self.assertEqual(snapshot(self.live), original)

    def test_refuse_file_added_during_build(self):
        self.build()
        pack = jp.package
        path = self.live / 'data/library-data/notes.txt'

        def add_file(*args):
            receipt = pack(*args)
            path.write_bytes(b'personal')
            return receipt

        with mock.patch.object(jp, 'package', add_file), self.assertRaisesRegex(ValueError, 'Unexpected'):
            self.build()
        self.assertEqual(path.read_bytes(), b'personal')
        self.assertFalse(self.old.exists())

    def test_refuse_link_in_place_of_expected_path(self):
        self.build()
        preview = self.live / 'data/library-data'
        dest = self.root / 'private'
        preview.rename(dest)
        try:
            preview.symlink_to(dest, target_is_directory=True)
        except OSError:
            # exFAT cannot create a link. Exercise the same lstat guard on the expected path.
            preview.mkdir()
            lstat = Path.lstat

            def link_stat(path):
                if path == preview:
                    return mock.Mock(st_mode=stat.S_IFLNK, st_file_attributes=0)
                return lstat(path)

            self.enterContext(mock.patch.object(Path, 'lstat', link_stat))
        with self.assertRaisesRegex(ValueError, 'link'):
            self.build()
        self.assertEqual((dest / 'catalog.json').read_bytes(), b'[]\n')

    def test_keep_preview_modified_during_rename(self):
        self.build()
        rename = Path.rename

        def late_write(path, dest):
            rename(path, dest)
            if dest == self.old:
                (dest / 'data' / jp.PREVIEW).write_bytes(b'personal')

        with mock.patch.object(Path, 'rename', late_write), redirect_stderr(io.StringIO()):
            report = self.build()
        self.assertIn('Modified preview', report['cleanup_error'])
        self.assertEqual((self.old / 'data' / jp.PREVIEW).read_bytes(), b'personal')

    def test_retained_old_is_not_a_failed_build(self):
        self.build()
        original = snapshot(self.live)
        self.rows[1].append(('hospital', 'Hospital', 134.05, 34.32))
        errors = io.StringIO()
        with mock.patch.object(shutil, 'rmtree', side_effect=OSError('日本')), redirect_stderr(errors):
            report = self.build()
        self.assertIn('WARNING', errors.getvalue())
        self.assertTrue(errors.getvalue().isascii())
        self.assertEqual(report['retained_old'], 'build.old')
        self.assertTrue(report['cleanup_error'])
        self.assertEqual(jp.verify(self.live), report)
        self.assertEqual(report['clipping']['poi']['kept'], 2)
        self.assertEqual(snapshot(self.old), original)
        with self.assertRaisesRegex(ValueError, 'Inspect retained'):
            self.build()
        self.assertEqual(snapshot(self.old), original)
        shutil.rmtree(self.old)
        self.assertNotIn('retained_old', self.build())

    def test_sole_old_requires_restore_even_with_leftover_stage(self):
        self.build()
        original = snapshot(self.live)
        self.live.rename(self.old)
        stage = self.root / 'build.new'
        stage.mkdir()
        (stage / 'notes').write_bytes(b'check')
        with self.assertRaisesRegex(ValueError, r'restore build\.old/ to build/'):
            self.build()
        self.assertEqual(snapshot(self.old), original)
        self.assertFalse(self.live.exists())
        self.old.rename(self.live)
        with self.assertRaisesRegex(ValueError, 'build.new'):
            self.build()
        self.assertEqual((stage / 'notes').read_bytes(), b'check')


if __name__ == '__main__':
    unittest.main()
