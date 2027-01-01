"""Offline Hungary pilot tests. Only PBF decoding and the EOV projection need external libraries."""
import hashlib
import io
import json
import sqlite3
import tempfile
import unittest
import zipfile
from contextlib import closing, redirect_stderr
from pathlib import Path
from unittest.mock import Mock, patch

from engine.setup import install
from tools import build_pilot_hu as hu


SPELLINGS = {
    'Budapest': 'Budapest', 'Győr': 'Gyor', 'Pécs': 'Pecs', 'Székesfehérvár': 'Szekesfehervar',
    'Nyíregyháza': 'Nyiregyhaza', 'Békéscsaba': 'Bekescsaba', 'Kecskemét': 'Kecskemet',
    'Siófok': 'Siofok', 'Gödöllő': 'Godollo', 'Fűzfő': 'Fuzfo', 'Bük': 'Buk', 'Újpest': 'Ujpest',
}
OUTSIDE = ('Bratislava', 'Košice', 'Oradea', 'Arad', 'Subotica', 'Osijek', 'Graz', 'Wien', 'Uzhhorod')


def boundaries():
    # Synthetic coordinates. The north-east corner is outside the country but inside its box.
    country = [[16, 45], [23, 45], [23, 47], [21, 49], [16, 49], [16, 45]]
    capital = [[19, 47], [20, 47], [20, 48], [19, 48], [19, 47]]

    def feature(rings, **properties):
        return {'type': 'Feature', 'properties': properties,
                'geometry': {'type': 'MultiPolygon', 'coordinates': [rings]}}

    return json.dumps({
        'type': 'FeatureCollection', 'crs': {'type': 'name', 'properties': {'name': 'urn:ogc:def:crs:EPSG::23700'}},
        'features': [
            feature([country], inspireid='HU.AU.BR.1'),
            feature([country, capital[::-1]], gml_id='HU.AU.CY.County', namn='Pest'),
            feature([capital], gml_id='HU.AU.CY.County', namn='Budapest'),
        ],
    }).encode()


def pin(data):
    return {'bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest()}


def snapshot(folder):
    return {p.relative_to(folder): p.read_bytes() for p in folder.rglob('*') if p.is_file()}


class HungaryPilot(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.live = self.root / 'build'
        self.old = self.root / 'build.old'
        self.pbf = self.root / 'test.osm.pbf'
        self.pbf.write_bytes(b'fixture')
        self.member = self.root / hu.MEMBER['name']
        self.member.write_bytes(boundaries())
        self.archive = self.root / 'AU.zip'
        with zipfile.ZipFile(self.archive, 'w') as archive:
            archive.write(self.member, self.member.name)
        for source, path in ((hu.PBF, self.pbf), (hu.ARCHIVE, self.archive), (hu.MEMBER, self.member)):
            self.enterContext(patch.dict(source, pin(path.read_bytes())))
        self.enterContext(patch.object(hu, 'COUNTIES', {'HU-PE': 'Pest', 'HU-BU': 'Budapest'}))
        self.enterContext(patch.object(hu, 'projector', return_value=lambda x, y: (x, y)))

        def place(name, lon, lat):
            return (name, 'city', 'Hungary (OpenStreetMap)', lat, lon, 1, 'OpenStreetMap')

        self.places = [place('Budapest', 19.5, 47.5)]
        self.places.extend(place(name, 17 + i / 10, 46) for i, name in enumerate(SPELLINGS) if name != 'Budapest')
        self.places.extend(place(name, 22.5, 48 + i / 20) for i, name in enumerate(OUTSIDE))
        self.places.append(self.places[0])
        self.pois = [('clinic', 'A', 19.2, 47.5), ('pharmacy', '', 18, 46), ('fuel', 'Outside', 24, 47)]
        self.pois.append(self.pois[1])
        self.extract = self.enterContext(patch.object(hu, 'extract', return_value=(self.places, self.pois)))

    def build(self):
        return hu.build(self.root, self.pbf, self.archive)

    def test_pest_hole_and_shared_edges(self):
        shapes = hu.polygons(hu.read_boundaries(self.archive))
        self.assertFalse(shapes['HU-PE'].contains(19.5, 47.5))
        self.assertTrue(shapes['HU-BU'].contains(19.5, 47.5))
        self.assertEqual(hu.county(shapes, 16, 45), 'HU-PE')
        self.assertIsNone(hu.county(shapes, 22.5, 48))
        with patch.object(hu, 'COUNTIES', {'HU-BU': 'Budapest', 'HU-PE': 'Pest'}):
            self.assertEqual(hu.county(shapes, 19, 47.5), 'HU-BU')

    def test_setup_round_trip_clipping_and_hungarian_search(self):
        self.build()
        entry = json.loads((self.live / 'catalog-entry.json').read_text(encoding='utf-8'))
        archive = self.live / 'Lastbook-Map-HU.zip'
        self.assertEqual(entry['files'][0]['sha256'], pin(archive.read_bytes())['sha256'])
        self.assertEqual(entry['files'][0]['size'], archive.stat().st_size)
        data = install.unpack(archive, self.root / 'unpacked', entry['installed_bytes'],
                              Mock(), lambda *_: None, allowed=install.map_member)
        receipt = install.check_map(data)
        self.assertEqual((receipt['name'], receipt['country'], receipt['data_as_of']), ('HU', 'HU', '2026-12-27'))
        self.assertIn('© OpenStreetMap contributors (ODbL 1.0)', receipt['credit'])
        self.assertIn('Lechner Knowledge Center (CC BY 4.0)', receipt['credit'])
        self.assertEqual(receipt['counts']['places'],
                         dict(offered=len(self.places), duplicates=1, excluded=len(OUTSIDE), stored=len(SPELLINGS)))
        self.assertEqual(receipt['counts']['pois'], dict(offered=4, duplicates=1, excluded=1, stored=2))
        self.assertEqual(receipt['counties'], {'HU-BU': {'places': 1, 'pois': 1},
                                               'HU-PE': {'places': len(SPELLINGS) - 1, 'pois': 1}})
        self.assertEqual(sum(p.stat().st_size for p in data.rglob('*') if p.is_file()), entry['installed_bytes'])
        for rel in receipt['files']:
            self.assertEqual(pin((data / rel).read_bytes())['sha256'], receipt['sha256'][rel])
        geo = data / 'derived/geo'
        for name in ('map', 'places', 'national'):
            with closing(sqlite3.connect(geo / f'{name}.sqlite')) as db:
                self.assertEqual(db.execute('PRAGMA integrity_check').fetchall(), [('ok',)])
                meta = dict(db.execute('SELECT key,value FROM meta'))
                self.assertEqual(meta['credit'], receipt['credit'])
                self.assertEqual(meta['boundary_sha256'], hu.ARCHIVE['sha256'])
                self.assertEqual(meta['boundary_member_sha256'], hu.MEMBER['sha256'])
        with closing(sqlite3.connect(geo / 'national.sqlite')) as db:
            self.assertEqual(db.execute('SELECT cls FROM poi ORDER BY cls').fetchall(), [('clinic',), ('pharmacy',)])
            self.assertEqual(db.execute('SELECT count(*) FROM feat JOIN feat_idx USING(id)').fetchone()[0],
                             len(SPELLINGS))
        with closing(sqlite3.connect(geo / 'places.sqlite')) as db:
            self.assertCountEqual([row[0] for row in db.execute('SELECT name FROM place')], SPELLINGS)
            for name, folded in SPELLINGS.items():
                for term in (name, folded):
                    with self.subTest(term=term):
                        rows = db.execute('SELECT p.name FROM place_fts f JOIN place p ON p.id=f.rowid '
                                          'WHERE place_fts MATCH ?', (f'"{term}"*',)).fetchall()
                        self.assertIn((name,), rows)

    def test_verified_member_and_repeat_build(self):
        hu.build(self.root, self.pbf, self.member)
        before = snapshot(self.live)
        hu.build(self.root, self.pbf, self.member)
        self.assertEqual(snapshot(self.live), before)
        self.assertFalse(self.old.exists())

    def test_wrong_hash_and_truncation(self):
        self.build()
        before = snapshot(self.live)
        for path in (self.pbf, self.archive, self.member):
            original = path.read_bytes()
            for damaged in (original[:-1], original[:-1] + bytes([original[-1] ^ 1])):
                with self.subTest(source=path.name, size=len(damaged)):
                    path.write_bytes(damaged)
                    with self.assertRaises(ValueError):
                        hu.build(self.root, self.pbf, self.member if path == self.member else self.archive)
                    self.assertEqual(snapshot(self.live), before)
            path.write_bytes(original)

    def test_member_pin_checked_even_in_verified_archive(self):
        with patch.dict(hu.MEMBER, sha256='0' * 64), self.assertRaises(ValueError):
            self.build()
        self.assertFalse(self.live.exists())

    def test_existing_stage_survives_even_if_it_appears_during_extraction(self):
        stage = self.root / 'build.new'
        note = stage / 'notes.txt'

        def unexpected_stage(*args):
            stage.mkdir()
            note.write_bytes(b'personal')
            return self.places, self.pois

        self.extract.side_effect = unexpected_stage
        with self.assertRaises(FileExistsError):
            self.build()
        with self.assertRaisesRegex(ValueError, 'build.new'):
            self.build()
        self.assertEqual(note.read_bytes(), b'personal')
        self.assertFalse(self.live.exists())

    def test_database_and_packaging_failures_keep_live_bundle(self):
        self.build()
        before = snapshot(self.live)
        for step in ('build_databases', 'pack_map'):
            with self.subTest(step=step), patch.object(hu, step, side_effect=OSError(step)):
                with self.assertRaisesRegex(OSError, step):
                    self.build()
                self.assertEqual(snapshot(self.live), before)

    def test_inconsistent_zip_payload_blocks_publication(self):
        self.build()
        before = snapshot(self.live)
        pack = hu.pack_map

        def damaged_zip(*args, **kwargs):
            result = pack(*args, **kwargs)
            path = self.root / 'build.new/Lastbook-Map-HU.zip'
            with zipfile.ZipFile(path) as archive:
                contents = {name: archive.read(name) for name in archive.namelist()}
            contents['derived/geo/socal-cells.json'] = b'{}'
            with zipfile.ZipFile(path, 'w') as archive:
                for name, body in contents.items():
                    archive.writestr(name, body)
            hu.write_json(path.parent / hu.ENTRY, hu.catalog_entry(path.parent))
            return result

        with patch.object(hu, 'pack_map', damaged_zip), self.assertRaisesRegex(ValueError, 'ZIP member'):
            self.build()
        self.assertEqual(snapshot(self.live), before)

    def test_failed_publication_restores_old_bundle(self):
        self.build()
        before = snapshot(self.live)
        self.pois.append(('clinic', 'New', 18, 46.5))
        rename = Path.rename

        def fail_final(source, target):
            if source == self.root / 'build.new' and target == self.live:
                self.assertEqual(snapshot(self.old), before)
                raise OSError('final rename')
            return rename(source, target)

        with patch.object(Path, 'rename', fail_final), self.assertRaisesRegex(OSError, 'final rename'):
            self.build()
        self.assertEqual(snapshot(self.live), before)
        self.assertFalse(self.old.exists())

    def test_unexpected_file_directory_or_changed_preview_blocks_before_extraction(self):
        self.build()
        self.extract.reset_mock()
        for rel in ('data/notes.txt', 'data/library-data/catalog.json', 'data/library-data/summary.json'):
            with self.subTest(rel=rel):
                path = self.live / rel
                original = path.read_bytes() if path.exists() else None
                changed = b'personal' if original is None else b'0' * len(original)
                path.write_bytes(changed)
                with self.assertRaises(ValueError):
                    self.build()
                self.extract.assert_not_called()
                self.assertEqual(path.read_bytes(), changed)
                if original is None:
                    path.unlink()
                else:
                    path.write_bytes(original)
        (self.live / 'empty').mkdir()
        with self.assertRaises(ValueError):
            self.build()
        self.extract.assert_not_called()
        self.assertTrue((self.live / 'empty').is_dir())

    def test_file_added_during_extraction_survives(self):
        self.build()
        note = self.live / 'data/derived/geo/notes.txt'

        def add_note(*args):
            note.write_bytes(b'personal')
            return self.places, self.pois

        self.extract.side_effect = add_note
        with self.assertRaises(ValueError):
            self.build()
        self.assertEqual(note.read_bytes(), b'personal')

    def test_link_in_place_of_unchanged_preview_file_before_and_during_build(self):
        self.build()
        catalog = self.live / 'data/library-data/catalog.json'
        target = self.root / 'mine.json'
        original = catalog.read_bytes()
        target.write_bytes(original)

        def link_catalog(*args):
            catalog.unlink()
            try:
                catalog.symlink_to(target)
            except OSError:  # Windows without permission to create symbolic links
                catalog.write_bytes(original)
                is_link = hu.is_link
                self.enterContext(patch.object(hu, 'is_link', lambda p: p == catalog or is_link(p)))
            return self.places, self.pois

        self.extract.side_effect = link_catalog
        with self.assertRaises(ValueError):
            self.build()
        self.assertTrue(hu.is_link(catalog))
        self.extract.reset_mock()
        with self.assertRaises(ValueError):
            self.build()
        self.extract.assert_not_called()
        self.assertEqual(target.read_bytes(), original)

    def test_cleanup_warning_keeps_new_and_blocks_next_build(self):
        self.build()
        before = snapshot(self.live)
        self.pois.append(('fuel', 'New', 18, 46.5))
        warning = io.StringIO()
        with patch.object(hu.shutil, 'rmtree', side_effect=OSError('Győr')), redirect_stderr(warning):
            result = self.build()
        self.assertTrue(result['retained_old'])
        self.assertTrue(result['cleanup_error'])
        self.assertTrue(warning.getvalue().isascii())
        self.assertIn('build.old', warning.getvalue())
        self.assertEqual(snapshot(self.old), before)
        current = snapshot(self.live)
        self.assertNotEqual(current, before)
        self.assertEqual(install.check_map(self.live / 'data')['counts']['pois']['stored'], 3)
        with self.assertRaisesRegex(ValueError, 'build.old'):
            self.build()
        self.assertEqual(snapshot(self.live), current)
        self.assertEqual(snapshot(self.old), before)

    def test_only_backup_requires_restoration(self):
        self.build()
        before = snapshot(self.live)
        self.live.rename(self.old)
        with self.assertRaisesRegex(ValueError, 'restore build.old to build'):
            self.build()
        self.assertFalse(self.live.exists())
        self.assertEqual(snapshot(self.old), before)
