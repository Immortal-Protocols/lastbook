"""Offline Belgium regressions. Only the XML reader integration test needs pyosmium."""
from contextlib import closing, redirect_stderr
import importlib.util
import io
import json
from pathlib import Path
import sqlite3
import stat
import tempfile
import unittest
from unittest import mock

from tools import build_pilot_be as be


def rectangle(west, south, east, north):
    # Latitudes first, like GAPD.
    return [[south, west], [north, west], [north, east], [south, east], [south, west]]


def feature(key, *parts):
    return {'properties': {'AdReKey': key}, 'geometry': {'type': 'MultiPolygon', 'coordinates': parts}}


BRUSSELS = rectangle(4.24, 50.76, 4.49, 50.92)
BORDERS = {'features': [
    feature('02000', [rectangle(3.2, 50.7, 5.4, 51.4), BRUSSELS],
            [rectangle(4.92, 51.43, 4.95, 51.45), rectangle(4.931, 51.436, 4.9314, 51.437)]),
    feature('04000', [BRUSSELS]),
    feature('03000', [rectangle(4.1, 49.9, 6.05, 50.7)]),
]}


def place(name, lat, lon, kind='city', **aliases):
    tags = {'place': kind, **{'name:' + lang: value for lang, value in aliases.items()}}
    return be.place_row(tags, name, lat, lon, {'city': 1, 'town': 2, 'village': 3, 'hamlet': 4}[kind])


PLACES = [
    place('Bruxelles - Brussel', 50.85, 4.35, nl='Brussel', fr='Bruxelles', de='Brüssel', en='Brussels'),
    place('Gent', 51.05, 3.73, nl='Gent', fr='Gand', de='Gent', en='Ghent'),
    place('Antwerpen', 51.22, 4.40, fr='Anvers', en='Antwerp'),
    place('Liège', 50.64, 5.57, nl='Luik', fr='Liège', de='Lüttich', en='Liège'),
    place('Klein-Luik', 51.1, 4.8, 'hamlet'),
    place('Eupen', 50.63, 6.03, 'town'),
    place('Baarle-Hertog', 51.438, 4.932, 'village'),
    place('Baarle-Nassau', 51.4369086, 4.9311596, 'village'),
    place('Maastricht', 50.85, 5.69), place('Lille', 50.63, 3.06),
    place('Aachen', 50.78, 6.08), place('Luxembourg', 49.61, 6.13),
]
POIS = [('clinic', '', 4.35, 50.85), ('clinic', '', 4.35, 50.85), ('hospital', 'Eupen', 6.03, 50.63),
        ('pharmacy', 'BE', 4.931572, 51.4369086), ('pharmacy', 'NL', 4.9311596, 51.4369086)]


class Pilot(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        self.src = self.work / 'inputs'
        self.src.mkdir()
        self.live, self.old = self.work / 'build', self.work / 'build.old'
        self.pin(be.GAPD, 'regions.geojson', json.dumps(BORDERS))
        self.pin(be.OSM, 'test.osm', 'fixture')
        self.enterContext(mock.patch.dict(be.RINGS, {'BE-VLG': {'polygons': 2, 'holes': 2},
                                                     'BE-WAL': {'polygons': 1, 'holes': 0}}))
        self.rows = (PLACES.copy(), POIS.copy())

    def pin(self, pin, name, data):
        path = self.src / name
        path.write_text(data, encoding='utf-8')
        self.enterContext(mock.patch.dict(pin, file=name, bytes=path.stat().st_size, sha256=be.sha256(path)))

    def build(self):
        with mock.patch.object(be, 'read_osm', return_value=self.rows):
            return be.build(self.work, self.src)

    def snapshot(self, root=None):
        root = root or self.live
        return {p.relative_to(root): p.read_bytes() for p in root.rglob('*') if p.is_file()}

    def test_axes_holes_and_both_sides_of_baarle(self):
        borders = be.Boundaries(self.src / 'regions.geojson')
        self.assertEqual(borders.counts['BE-VLG'], {'polygons': 2, 'holes': 2})
        self.assertEqual(borders.region(4.35, 50.85), 'BE-BRU')
        self.assertIsNone(borders.region(50.85, 4.35))
        self.assertEqual(borders.region(4.931572, 51.4369086), 'BE-VLG')
        self.assertIsNone(borders.region(4.9311596, 51.4369086))
        self.assertIsNone(borders.region(4.96, 51.44))
        self.assertEqual(borders.region(6.03, 50.63), 'BE-WAL')

    def test_search_receipt_and_repeatability(self):
        receipt = self.build()
        first = self.snapshot()
        self.assertEqual(receipt, be.check(self.live))
        self.assertEqual(self.build(), receipt)
        self.assertEqual(self.snapshot(), first)
        self.assertEqual(receipt['places']['regions'], {'BE-BRU': 1, 'BE-VLG': 4, 'BE-WAL': 2})
        self.assertEqual(receipt['places']['unmatched'], 5)
        self.assertEqual(receipt['pois'], {'rows': 3, 'candidates': 5, 'duplicates': 1, 'unmatched': 1,
                                           'regions': {'BE-BRU': 1, 'BE-VLG': 1, 'BE-WAL': 1}})
        self.assertEqual(receipt['metadata']['source'], '© OpenStreetMap contributors (ODbL 1.0)')
        self.assertEqual(receipt['metadata']['boundary'], 'FPS Finance – GAPD (CC BY 4.0)')
        self.assertEqual(receipt['metadata']['code'], 'BE')
        for name in be.DATABASES:
            with closing(sqlite3.connect(self.live / be.GEO / name)) as db:
                self.assertEqual(db.execute('PRAGMA integrity_check').fetchall(), [('ok',)])
                self.assertEqual(dict(db.execute('SELECT key,value FROM meta')), receipt['metadata'])
                self.assertEqual(receipt['files'][name]['sha256'], be.sha256(self.live / be.GEO / name))
        with closing(sqlite3.connect(self.live / be.GEO / 'places.sqlite')) as db:
            for queries, expected in [
                    (['Brussel', 'Bruxelles', 'Brussels'], 'Bruxelles - Brussel'),
                    (['Gent', 'Gand', 'Ghent'], 'Gent'), (['Antwerpen', 'Anvers'], 'Antwerpen'),
                    (['Luik', 'Liège', 'Liege', 'Lüttich', 'Luttich'], 'Liège'),
                    (['Eupen'], 'Eupen'), (['Baarle-Hertog'], 'Baarle-Hertog')]:
                for q in queries:
                    match = ' AND '.join(f'"{w}"*' for w in q.split('-'))
                    row = db.execute('SELECT p.name FROM place_fts f JOIN place p ON p.id=f.rowid '
                                     'WHERE place_fts MATCH ? ORDER BY p.rank, bm25(place_fts)', (match,)).fetchone()
                    self.assertEqual(row, (expected,), q)
            self.assertEqual(db.execute("SELECT detail FROM place WHERE name='Liège'").fetchone(),
                             ('Luik · Lüttich · OpenStreetMap',))
            self.assertEqual({r[0] for r in db.execute('SELECT name FROM place')}, {r[0] for r in PLACES[:7]})
        with closing(sqlite3.connect(self.live / be.GEO / 'national.sqlite')) as db:
            self.assertEqual(db.execute("SELECT name FROM poi WHERE cls='pharmacy'").fetchall(), [('BE',)])
            self.assertEqual(db.execute('SELECT count(*) FROM feat_idx JOIN feat USING(id)').fetchone(), (0,))

    @unittest.skipUnless(importlib.util.find_spec('osmium'), 'PBF reader needs pyosmium')
    def test_real_reader_from_xml_through_clipped_sqlite(self):
        self.pin(be.OSM, 'tiny.osm', '''<osm version="0.6">
          <node id="1" lat="50.64" lon="5.57"><tag k="place" v="city"/><tag k="name" v="Liège"/>
            <tag k="name:fr" v="Liège"/><tag k="name:nl" v="Luik"/><tag k="name:de" v="Lüttich"/></node>
          <node id="2" lat="51.05" lon="3.73"><tag k="place" v="city"/><tag k="name:nl" v="Gent"/></node>
          <node id="3" lat="51.4369" lon="4.9312"><tag k="amenity" v="pharmacy"/></node>
          <node id="4" lat="50.85" lon="4.35"><tag k="amenity" v="hospital"/><tag k="disused" v="yes"/></node>
          <node id="5" lat="50.85" lon="4.35"/><node id="6" lat="50.86" lon="4.35"/>
          <node id="7" lat="50.86" lon="4.36"/>
          <way id="8"><nd ref="5"/><nd ref="6"/><nd ref="7"/><nd ref="5"/><tag k="amenity" v="clinic"/></way>
        </osm>''')
        result = be.build(self.work, self.src)
        self.assertEqual(result['pois']['unmatched'], 1)
        self.assertEqual(result['pois']['rows'], 1)
        self.assertEqual(result['places']['rows'], 2)
        with closing(sqlite3.connect(self.live / be.GEO / 'places.sqlite')) as db:
            self.assertEqual(db.execute("SELECT name FROM place_fts WHERE place_fts MATCH 'Luik AND Luttich'").fetchall(),
                             [('Liège',)])

    def test_best_checks_projected_point_before_conversion_and_preserves_box(self):
        borders = be.Boundaries(self.src / 'regions.geojson')
        row = {'status': 'current', 'EPSG:3812_x': '650000', 'EPSG:3812_y': '660000',
               'EPSG:4326_lon': '4.35', 'EPSG:4326_lat': '50.85'}
        for box in ('0003', 'RDC'):
            self.assertEqual(be.check_best(dict(row, box_number=box), borders), (None, box))
        for status in ('proposed', 'retired', 'rejected', ''):
            self.assertEqual(be.check_best(dict(row, status=status), borders), ('non_current', None))
        zero = {**row, 'EPSG:3812_x': '0.0', 'EPSG:3812_y': '0'}
        self.assertEqual(be.check_best(zero, borders), ('zero_pair', None))
        zero.update({'EPSG:4326_lon': '-3.77998', 'EPSG:4326_lat': '44.50415'})
        self.assertEqual(be.check_best(zero, borders), ('zero_pair', None))
        for key, value in [('EPSG:3812_y', None), ('EPSG:4326_lat', 'nan'), ('EPSG:4326_lon', '')]:
            self.assertEqual(be.check_best({**row, key: value}, borders), ('invalid', None))
        for lon, lat in [(4.9312, 51.4369), (-3.77998, 44.50415)]:
            self.assertEqual(be.check_best({**row, 'EPSG:4326_lon': lon, 'EPSG:4326_lat': lat}, borders),
                             ('outside', None))

    def test_ngi_inventory_only(self):
        self.assertIs(be.ngi_hospital(5513, 2), True)
        for status in (1, 4, 5, 6, None):
            self.assertIs(be.ngi_hospital(5513, status), False)
        self.assertIs(be.ngi_hospital(5511, 2), False)

    def test_damaged_and_same_size_wrong_inputs(self):
        self.build()
        before = self.snapshot()
        for pin in (be.OSM, be.GAPD):
            path = self.src / pin['file']
            good = path.read_bytes()
            for bad in (good[:-1], b'!' + good[1:]):
                path.write_bytes(bad)
                with self.assertRaisesRegex(ValueError, 'SHA-256'):
                    self.build()
                self.assertEqual(self.snapshot(), before)
            path.write_bytes(good)

    def test_build_metadata_and_final_swap_failures_preserve_live_bytes(self):
        self.build()
        before = self.snapshot()
        self.rows[1].append(('clinic', 'New', 4.35, 50.85))
        rename = Path.rename

        def fail_swap(path, dest):
            if path.name == 'build.new':
                self.assertEqual(self.snapshot(self.old), before)
                raise OSError('swap')
            return rename(path, dest)

        for step, failure in [
                ('database', mock.patch.object(be, 'write_databases', side_effect=OSError('database'))),
                ('receipt', mock.patch.object(Path, 'write_text', side_effect=OSError('receipt'))),
                ('swap', mock.patch.object(Path, 'rename', fail_swap))]:
            with self.subTest(step=step), failure, self.assertRaisesRegex(OSError, step):
                self.build()
            self.assertEqual(self.snapshot(), before)
            self.assertFalse(self.old.exists())
            self.assertFalse((self.work / 'build.new').exists())

    def test_personal_file_before_and_during_rebuild(self):
        self.build()
        note = self.live / be.GEO / 'privé.txt'
        before = self.snapshot()
        note.write_bytes(b'private')
        with self.assertRaisesRegex(ValueError, 'Unexpected'), mock.patch.object(be, 'read_osm') as read:
            be.build(self.work, self.src)
        read.assert_not_called()
        self.assertEqual(note.read_bytes(), b'private')
        note.unlink()

        def during_build(path):
            note.write_bytes(b'keep me')
            return self.rows

        with mock.patch.object(be, 'read_osm', during_build), self.assertRaisesRegex(ValueError, 'Unexpected'):
            be.build(self.work, self.src)
        self.assertEqual(self.snapshot(), {**before, note.relative_to(self.live): b'keep me'})

    def test_extra_directory_preview_library_and_modified_database(self):
        self.build()
        library = self.live / 'library-data'
        library.mkdir()
        with self.assertRaisesRegex(ValueError, 'Unexpected'):
            self.build()
        catalog = library / 'catalog.json'
        catalog.write_bytes(b'personal library')
        with self.assertRaisesRegex(ValueError, 'Unexpected'):
            self.build()
        self.assertEqual(catalog.read_bytes(), b'personal library')
        library.rename(self.work / 'saved')
        db = self.live / be.GEO / 'places.sqlite'
        db.write_bytes(b'other database')
        with self.assertRaisesRegex(ValueError, 'Modified'):
            self.build()
        self.assertEqual(db.read_bytes(), b'other database')

    def test_link_in_place_of_expected_directory(self):
        self.build()
        geo = self.live / be.GEO
        target = self.work / 'external'
        before = self.snapshot()
        geo.rename(target)
        try:
            geo.symlink_to(target, target_is_directory=True)
        except OSError:
            # exFAT and Windows without symlink privileges: simulate lstat on a directory link.
            target.rename(geo)
            lstat = Path.lstat

            def linked(path):
                return mock.Mock(st_mode=stat.S_IFLNK, st_file_attributes=0) if path == geo else lstat(path)

            self.enterContext(mock.patch.object(Path, 'lstat', linked))
            target = geo
        with self.assertRaisesRegex(ValueError, 'link'):
            self.build()
        self.assertEqual((target / 'places.sqlite').read_bytes(), before[be.GEO / 'places.sqlite'])

    def test_modified_receipt_and_interrupted_staging_are_preserved(self):
        receipt = self.build()
        path = self.live / 'build.json'
        original = path.read_bytes()
        receipt['places']['unmatched'] = None
        path.write_text(json.dumps(receipt), encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'receipt'):
            self.build()
        self.assertEqual(json.loads(path.read_bytes()), receipt)
        path.write_bytes(original)
        stage = self.work / 'build.new'
        stage.mkdir()
        (stage / 'notes').write_bytes(b'check first')
        with self.assertRaises(FileExistsError):
            self.build()
        self.assertEqual((stage / 'notes').read_bytes(), b'check first')

    def test_mid_build_reparse_point_on_expected_file(self):
        self.build()
        before = self.snapshot()
        lstat = Path.lstat

        def reparse(path):
            if path == self.live / 'build.json':
                return mock.Mock(st_mode=stat.S_IFREG, st_file_attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT)
            return lstat(path)

        def during_build(path):
            self.enterContext(mock.patch.object(Path, 'lstat', reparse))
            return self.rows

        with mock.patch.object(be, 'read_osm', during_build), self.assertRaisesRegex(ValueError, 'link'):
            be.build(self.work, self.src)
        self.assertEqual(self.snapshot(), before)

    def test_late_file_survives_rename_and_rollback(self):
        self.build()
        rename = Path.rename

        def late_file(path, dest):
            if path == self.live:
                (path / 'notes').write_bytes(b'preserve')
            return rename(path, dest)

        with mock.patch.object(Path, 'rename', late_file), self.assertRaisesRegex(ValueError, 'Unexpected'):
            self.build()
        self.assertEqual((self.live / 'notes').read_bytes(), b'preserve')
        self.assertFalse(self.old.exists())

    def test_cleanup_warning_retains_backup_and_blocks_rebuild(self):
        self.build()
        before = self.snapshot()
        self.rows[1].append(('clinic', 'New', 4.35, 50.85))
        stderr = io.StringIO()
        with mock.patch.object(be.shutil, 'rmtree', side_effect=OSError('occupé')), redirect_stderr(stderr):
            report = self.build()
        self.assertTrue(report['retained_old'])
        self.assertIn('occup', report['cleanup_error'])
        self.assertIn('WARNING', stderr.getvalue())
        self.assertTrue(stderr.getvalue().isascii())
        self.assertEqual(self.snapshot(self.old), before)
        self.assertEqual(be.check(self.live)['pois']['rows'], 4)
        after = self.snapshot()
        with self.assertRaisesRegex(ValueError, 'Inspect.*build.old'):
            self.build()
        self.assertEqual(self.snapshot(), after)
        self.assertEqual(self.snapshot(self.old), before)

    def test_sole_old_build_instructs_restore(self):
        self.build()
        before = self.snapshot()
        self.live.rename(self.old)
        with self.assertRaisesRegex(ValueError, r'Inspect and restore build\.old/ to build/'):
            self.build()
        self.assertFalse(self.live.exists())
        self.assertEqual(self.snapshot(self.old), before)


if __name__ == '__main__':
    unittest.main()
