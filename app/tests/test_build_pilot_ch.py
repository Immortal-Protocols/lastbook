"""Offline tests for the Swiss pilot. The fixture uses no downloaded data."""
from contextlib import closing, nullcontext, redirect_stderr
import importlib.util
import io
import json
from pathlib import Path
import shutil
import sqlite3
import stat
import tempfile
import unittest
from unittest import mock
import zipfile

from tools import build_pilot_ch as pilot


class Sources(unittest.TestCase):
    def test_bad_cache_is_not_used_or_replaced(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch('urllib.request.urlopen') as network:
            root = Path(tmp)
            path = root / 'sources' / pilot.PBF
            path.parent.mkdir()
            path.write_bytes(b'wrong')
            with mock.patch.dict(pilot.SOURCES[pilot.PBF], bytes=5):
                with self.assertRaisesRegex(ValueError, 'SHA-256'):
                    pilot.fetch(root)
                with self.assertRaisesRegex(ValueError, 'SHA-256'):
                    pilot.build(root)
            network.assert_not_called()
            self.assertEqual(path.read_bytes(), b'wrong')
            self.assertFalse((root / 'build.new').exists())

    def test_paired_name_already_indexes_both_halves(self):
        tags = {'name:de': 'Biel', 'name:fr': 'Bienne', 'name:en': 'Biel/Bienne'}
        self.assertEqual(list(pilot.aliases(tags, 'Biel/Bienne')), [])


def fixture(root):
    """A small LV95 polygon, two holes, an adjacent neighbour and a municipality."""
    import shapely
    import pyproj

    def polygon(west, south, east, north):
        return shapely.box(2600000 + west, 1200000 + south, 2600000 + east, 1200000 + north)

    def blob(geom):
        header = b'GP\x00\x05\x08\x08\x00\x00' + bytes(48)
        return header + shapely.MultiPolygon([geom]).wkb

    de, it = polygon(100, 100, 200, 200), polygon(300, 300, 400, 400)
    ch = polygon(0, 0, 1000, 1000).difference(de).difference(it)
    gpkg = root / pilot.GPKG
    with closing(sqlite3.connect(gpkg)) as db, db:
        db.executescript('''CREATE TABLE tlm_landesgebiet(icc,geom);
            CREATE TABLE tlm_kantonsgebiet(icc,kantonsnummer,name);
            CREATE TABLE tlm_hoheitsgebiet(id INTEGER PRIMARY KEY,icc,kantonsnummer,name,geom,objektart);
            CREATE VIRTUAL TABLE rtree_tlm_hoheitsgebiet_geom USING rtree(id,minx,maxx,miny,maxy);
            INSERT INTO rtree_tlm_hoheitsgebiet_geom VALUES(1,2600450,2600550,1200450,1200550);
            INSERT INTO tlm_kantonsgebiet VALUES('CH',26,'Jura'),('CH',2,'Bern');''')
        db.executemany('INSERT INTO tlm_landesgebiet VALUES(?,?)',
                       [(code, blob(g)) for code, g in [('CH', ch), ('DE', de), ('IT', it),
                                                        ('LI', polygon(1000, 0, 1200, 1200))]])
        db.execute("INSERT INTO tlm_hoheitsgebiet VALUES(1,'CH',26,'Moutier',?,'Gemeindegebiet')",
                   (blob(polygon(450, 450, 550, 550)),))
    with zipfile.ZipFile(root / pilot.ZIP, 'w') as archive:
        archive.write(gpkg, pilot.GPKG)

    project = pyproj.Transformer.from_crs(2056, 4326, always_xy=True)
    xml = ['<osm version="0.6">']

    def node(x, name='', **tags):
        lon, lat = project.transform(2600000 + x, 1200000 + x)
        if name:
            tags['name'] = name
        data = ''.join(f'<tag k="{k}" v="{v}"/>' for k, v in tags.items())
        xml.append(f'<node id="{len(xml)}" lon="{lon}" lat="{lat}">{data}</node>')

    node(150, 'Büsingen', place='village')
    node(151, amenity='clinic')
    node(350, 'Campione', place='village')
    node(351, amenity='dentist')
    node(1100, 'Vaduz', place='town')
    node(1300, 'Outside', place='town')
    node(1301, amenity='fuel')
    node(500, 'Moutier', place='town')
    node(600, 'Chur', place='town', **{'name:de': 'Chur', 'name:fr': 'Coire', 'name:it': 'Coira',
                                       'name:rm': 'Cuira'})
    node(700, 'Zürich', place='city', wikidata='Q1', **{'name:it': 'Zurigo', 'name:fr': 'Zurich'})
    node(701, 'Zürich', place='city', wikidata='Q1', **{'name:rm': 'Turitg', 'name:en': 'Zurich'})
    node(740, 'Genève', place='city', **{'name:de': 'Genf', 'name:it': 'Ginevra', 'name:en': 'Geneva'})
    node(750, 'Biel/Bienne', place='city')
    for i in range(21):
        node(460 + i, 'Biel', place='locality')
    node(760, 'Sion', place='town', **{'name:de': 'Sitten'})
    node(765, place='village', **{'name:rm': 'Svizra'})
    node(770, 'Äöüéèêàç', place='village')
    node(800, amenity='drinking_water', drinking_water='no')
    node(900, emergency='defibrillator')
    osm = root / 'sample.osm'
    osm.write_text(''.join(xml) + '</osm>', encoding='utf-8')
    z = root / pilot.ZIP
    return {osm.name: dict(pilot.SOURCES[pilot.PBF], bytes=osm.stat().st_size, sha256=pilot.digest(osm)),
            pilot.ZIP: dict(pilot.SOURCES[pilot.ZIP], bytes=z.stat().st_size, sha256=pilot.digest(z),
                            member_bytes=gpkg.stat().st_size, member_sha256=pilot.digest(gpkg))}


@unittest.skipUnless(all(importlib.util.find_spec(m) for m in ('osmium', 'shapely', 'pyproj')),
                     'Swiss build tools required (see docs/PILOT-CH-PLACES.md)')
class Pilot(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.base = Path(tmp.name)
        source = cls.base / 'sources'
        source.mkdir()
        pins = fixture(source)
        cls.enterClassContext(mock.patch.dict(pilot.SOURCES, pins, clear=True))
        cls.enterClassContext(mock.patch.object(pilot, 'PBF', 'sample.osm'))
        cls.enterClassContext(mock.patch('urllib.request.urlopen', side_effect=AssertionError('network')))
        cls.masks = pilot.read_mask(source / pilot.GPKG)
        cls.result = pilot.build(cls.base)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=self.base)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.live = self.root / 'build'
        shutil.copytree(self.base / 'build', self.live)
        # Reuse the already checked fixture for independent swap tests.
        source = self.base / 'sources'
        self.enterContext(mock.patch.object(pilot, 'boundary_file', return_value=nullcontext(source / pilot.GPKG)))
        writer = pilot.write_databases

        def write(stage, path, *args):
            return writer(stage, source / path.name, *args)

        self.enterContext(mock.patch.object(pilot, 'write_databases', write))

    def snapshot(self):
        return {p.name: p.read_bytes() for p in self.live.iterdir() if p.is_file()}

    def test_mask_metadata_and_multilingual_search(self):
        self.assertEqual(pilot.check_bundle(self.live, self.masks), self.result)
        self.assertEqual(self.result['places_before_merge'], 30)
        self.assertEqual(self.result['files']['places.sqlite']['rows'], 29)
        self.assertEqual(self.result['moutier'], 'CH-JU')
        for name in pilot.TABLES:
            self.assertEqual(self.result['files'][name]['sha256'], pilot.digest(self.live / name))
            with closing(sqlite3.connect(self.live / name)) as db:
                self.assertEqual(db.execute('PRAGMA integrity_check').fetchall(), [('ok',)])
                meta = dict(db.execute('SELECT * FROM build_meta'))
                self.assertEqual(meta['moutier'], 'CH-JU (Jura, 26)')
                sources = json.loads(meta['sources'])
                self.assertEqual(sources[pilot.ZIP]['credit'], '©swisstopo')
                self.assertEqual(sources[pilot.PBF]['credit'], '© OpenStreetMap contributors')
        with closing(sqlite3.connect(self.live / 'national.sqlite')) as db:
            self.assertEqual(db.execute('SELECT cls FROM poi').fetchall(), [('water_point',)])
        with closing(sqlite3.connect(self.live / 'places.sqlite')) as db:
            for name, queries in [('Chur', 'Chur Coire Coira Cuira'), ('Zürich', 'Zürich Zurich Zurigo Turitg'),
                                  ('Genève', 'Geneve Genf Ginevra Geneva'), ('Biel/Bienne', 'Biel Bienne'),
                                  ('Äöüéèêàç', 'aoueeeac'), ('Moutier', 'Moutier'), ('Svizra', 'Svizra')]:
                for query in queries.split():
                    hits = db.execute('SELECT name FROM place_fts WHERE place_fts MATCH ? AND name=?',
                                      (f'"{query}"*', name))
                    self.assertEqual(hits.fetchall(), [(name,)], query)
            self.assertEqual(db.execute("SELECT count(*) FROM place WHERE name='Zürich'").fetchone()[0], 1)

    def test_exact_biel_namesakes_do_not_fill_the_first_page(self):
        with closing(sqlite3.connect(self.live / 'places.sqlite')) as db:
            hits = db.execute("""SELECT p.name FROM place_fts f JOIN place p ON p.id=f.rowid
                WHERE place_fts MATCH '"Biel"*' ORDER BY p.name='Biel' DESC,p.rank LIMIT 20""").fetchall()
            self.assertEqual(hits, [('Biel/Bienne',)] + [('Biel (Moutier)',)] * 19)
            self.assertEqual(db.execute("SELECT count(*) FROM place WHERE name='Biel (Moutier)'").fetchone()[0], 21)

    def test_reject_bern(self):
        path = shutil.copyfile(self.base / 'sources' / pilot.GPKG, self.root / pilot.GPKG)
        with closing(sqlite3.connect(path)) as db, db:
            db.execute('UPDATE tlm_hoheitsgebiet SET kantonsnummer=2')
        with self.assertRaisesRegex(ValueError, 'Moutier'):
            pilot.read_mask(path)

    def test_reject_stale_external_content_index(self):
        with closing(sqlite3.connect(self.live / 'places.sqlite')) as db, db:
            db.execute("UPDATE place SET name='Changed' WHERE name='Chur'")
        with self.assertRaises(sqlite3.DatabaseError):
            pilot.check_bundle(self.live, self.masks)

    def test_reject_edited_receipt(self):
        path = self.live / 'receipt.json'
        path.write_bytes(path.read_bytes().replace(b'CH-JU', b'CH-BE'))
        with self.assertRaisesRegex(ValueError, 'Receipt'):
            pilot.build(self.root)

    def test_reject_changed_database_hash(self):
        path = self.live / 'national.sqlite'
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("UPDATE poi SET name='Personal note'")
        before = self.snapshot()
        with self.assertRaisesRegex(ValueError, 'hashes'):
            pilot.build(self.root)
        self.assertEqual(before, self.snapshot())

    def test_db_failure_keeps_previous_build(self):
        before = self.snapshot()

        def partial(stage, *args):
            (stage / 'places.sqlite').write_bytes(b'partial')
            raise sqlite3.OperationalError('full')

        with mock.patch.object(pilot, 'write_databases', partial):
            with self.assertRaises(sqlite3.OperationalError):
                pilot.build(self.root)
        self.assertEqual(before, self.snapshot())
        self.assertFalse((self.root / 'build.new').exists())

    def test_existing_stage_is_never_cleared(self):
        stage = self.root / 'build.new'
        stage.mkdir()
        notes = stage / 'notes.txt'
        notes.write_bytes(b'keep')
        with self.assertRaisesRegex(ValueError, 'build.new'):
            pilot.build(self.root)
        self.assertEqual(notes.read_bytes(), b'keep')

    def test_invalid_staged_database_is_never_published(self):
        before = self.snapshot()
        writer = pilot.write_databases

        def corrupt(stage, *args):
            result = writer(stage, *args)
            with closing(sqlite3.connect(stage / 'national.sqlite')) as db, db:
                db.execute('DELETE FROM build_meta')
            return result

        with mock.patch.object(pilot, 'write_databases', corrupt), self.assertRaisesRegex(ValueError, 'metadata'):
            pilot.build(self.root)
        self.assertEqual(before, self.snapshot())
        self.assertFalse((self.root / 'build.new').exists())

    def test_swap_failure_restores_both_files_and_receipt(self):
        before = self.snapshot()
        rename = Path.rename

        def fail(stage, dest):
            if stage.name == 'build.new':
                self.assertTrue((self.root / 'build.old').is_dir())
                raise OSError('swap')
            return rename(stage, dest)

        with mock.patch.object(Path, 'rename', fail), self.assertRaisesRegex(OSError, 'swap'):
            pilot.build(self.root)
        self.assertEqual(self.snapshot(), before)
        self.assertFalse((self.root / 'build.old').exists())

    def test_refuse_personal_files_and_directories_before_extract(self):
        with mock.patch.object(pilot, 'extract') as extract:
            for path in (self.live / 'notes.txt', self.live / 'library-data'):
                if path.suffix:
                    path.write_bytes(b'private')
                else:
                    path.mkdir()
                with self.assertRaisesRegex(ValueError, 'Unexpected'):
                    pilot.build(self.root)
                self.assertTrue(path.exists())
                if path.is_file():
                    path.unlink()
            extract.assert_not_called()

    def test_reparse_point_is_refused_even_on_a_volume_without_link_support(self):
        lstat = Path.lstat

        def junction(path):
            if path == self.live:
                return mock.Mock(st_mode=stat.S_IFDIR, st_file_attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT)
            return lstat(path)

        with mock.patch.object(Path, 'lstat', junction), self.assertRaisesRegex(ValueError, 'Unexpected'):
            pilot.build(self.root)

    def test_mid_build_file_is_preserved(self):
        writer = pilot.write_databases
        notes = self.live / 'notes.txt'

        def add_notes(*args):
            result = writer(*args)
            notes.write_bytes(b'keep')
            return result

        with mock.patch.object(pilot, 'write_databases', add_notes), self.assertRaisesRegex(ValueError, 'Unexpected'):
            pilot.build(self.root)
        self.assertEqual(notes.read_bytes(), b'keep')

    def test_cleanup_warning_does_not_roll_back(self):
        old = self.root / 'build.old'
        remove = pilot.remove_bundle
        before = self.snapshot()
        stderr = io.StringIO()

        def fail(path, *args, **kwargs):
            if Path(path) == old:
                raise PermissionError('occupé')
            return remove(path, *args, **kwargs)

        def updated(tags, name):
            yield from original(tags, name)
            if name == 'Moutier':
                yield 'Münster'

        original = pilot.aliases
        with (redirect_stderr(stderr), mock.patch.object(pilot, 'remove_bundle', fail),
              mock.patch.object(pilot, 'aliases', updated)):
            result = pilot.build(self.root)
        self.assertEqual(result['retained_old'], str(old))
        self.assertEqual(result['cleanup_error'], 'occupé')
        self.assertIn('warning', stderr.getvalue())
        self.assertTrue(stderr.getvalue().isascii())
        self.assertNotEqual(before, self.snapshot())
        self.assertEqual(pilot.check_bundle(self.live, self.masks)['files'], result['files'])
        self.assertEqual(pilot.check_bundle(old, self.masks), self.result)
        with self.assertRaisesRegex(ValueError, 'build.old'):
            pilot.build(self.root)
