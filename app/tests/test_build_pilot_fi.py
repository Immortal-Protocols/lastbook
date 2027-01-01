"""Offline Finland pilot checks. The tiny OSM integration fixture uses osmium 4.4.0."""
from contextlib import closing, redirect_stderr
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import sqlite3
import tempfile
import unittest
from unittest import mock

from tools import build_pilot_fi as fi


def box(x, y, w=0.1, h=0.1):
    return [[x, y], [x + w, y], [x + w, y + h], [x, y + h], [x, y]]


def boundaries():
    # One synthetic part per region, plus an island and a hole. All coordinates are lon,lat.
    shapes = {key: [[box(22 + i * .2, 64)]] for i, key in enumerate(fi.CODES)}
    shapes.update({
        '21': [[box(19.8, 60, .4, .3), box(20, 60.1)], [box(20.8, 59.8, .2, .2)]],
        '01': [[box(24.8, 60, .6, .5)]], '02': [[box(22, 60.3, .5, .3)]],
        '06': [[box(23.6, 61.4, .3, .2)]], '13': [[box(25.6, 62.1, .3, .3)]],
        '17': [[box(25.3, 64.9, .3, .3)]], '19': [[box(25, 66, 3, 4.085)]],
    })
    return {'timeStamp': fi.WFS['timeStamp'], 'features': [
        {'properties': {'maakunta': k, 'vuosi': 2026}, 'geometry': {'type': 'MultiPolygon', 'coordinates': v}}
        for k, v in reversed(shapes.items())]}


def sample_osm():
    rows = [
        ('Helsinki', 24.94, 60.17, {'name:sv': 'Helsingfors', 'name:en': 'Helsinki'}),
        ('Mariehamn', 19.94, 60.10, {'name:fi': 'Maarianhamina'}),
        ('Inari', 27.03, 68.91, {'name:sv': 'Enare', 'name:se': 'Anár', 'name:smn': 'Aanaar', 'name:sms': 'Aanar'}),
        ('Turku', 22.27, 60.45, {'name:sv': 'Åbo'}),
        ('Tampere', 23.76, 61.50, {}), ('Oulu', 25.47, 65.01, {}), ('Rovaniemi', 25.73, 66.50, {}),
        ('Jomala', 19.95, 60.15, {}), ('Kökar', 20.91, 59.92, {}), ('Utsjoki', 27.03, 69.91, {}),
        ('Boratbokcá', 27.7364398, 70.0614695, {'name:se': 'Boratbokcá'}),
        ('Jyväskylä', 25.75, 62.24, {}), ('Östersundom', 25.21, 60.26, {}),
        ('Nuorgam', 27.8726909, 70.0814015, {}), ('Hillágurra', 27.9280772, 70.0916484, {'name:se': 'Hillágurra'}),
        ('Haparanda', 24.13, 65.83, {}), ('Kirkenes', 30.05, 69.73, {}), ('Vyborg', 28.75, 60.71, {}),
        ('Tallinn', 24.75, 59.44, {}), ('Hole', 20.05, 60.15, {}), ('Jomala', 19.95, 60.15, {}),
        ('Geavgŋávuolle', 25.7550368, 69.0627629, {'name:se': 'Geavgŋávuolle', 'name:smn': 'Geavgŋávuolle'}),
    ]
    xml = ['<osm version="0.6">']
    for i, (name, x, y, tags) in enumerate(rows, 1):
        extra = ''.join(f'<tag k="{k}" v="{v}"/>' for k, v in tags.items())
        xml.append(f'<node id="{i}" lon="{x}" lat="{y}"><tag k="place" v="town"/>'
                   f'<tag k="name" v="{name}"/>{extra}</node>')
    xml.append('''
      <node id="31" lon="19.92" lat="60.09"><tag k="amenity" v="pharmacy"/></node>
      <node id="32" lon="19.93" lat="60.09"><tag k="amenity" v="shelter"/><tag k="shelter_type" v="lean_to"/></node>
      <node id="33" lon="20.55" lat="60.09"><tag k="amenity" v="clinic"/></node>
      <node id="41" lon="24.90" lat="60.10"/><node id="42" lon="24.92" lat="60.10"/>
      <node id="43" lon="24.90" lat="60.12"/>
      <node id="51" lon="27.01" lat="68.90"/><node id="52" lon="27.02" lat="68.90"/>
      <node id="53" lon="27.01" lat="68.92"/>
      <way id="61"><nd ref="41"/><nd ref="42"/><nd ref="43"/><nd ref="41"/>
        <tag k="amenity" v="hospital"/></way>
      <way id="62"><nd ref="51"/><nd ref="52"/><nd ref="53"/><nd ref="51"/></way>
      <relation id="71"><member type="way" ref="62" role="outer"/><tag k="type" v="multipolygon"/>
        <tag k="amenity" v="clinic"/></relation>
      <relation id="72"><tag k="boundary" v="administrative"/><tag k="name" v="Inari"/>
        <tag k="name:se" v="Anár"/></relation></osm>''')
    return ''.join(xml)


class Geometry(unittest.TestCase):
    def test_crosswalk_and_each_part(self):
        codes = {'01': 18, '02': 19, '04': 17, '05': 6, '06': 11, '07': 16, '08': 9, '09': 2, '10': 4,
                 '11': 15, '12': 13, '13': 8, '14': 3, '15': 12, '16': 7, '17': 14, '18': 5, '19': 10, '21': 1}
        data = boundaries()
        regions = fi.Regions(data)
        for f in data['features']:
            code = codes[f['properties']['maakunta']]
            for part in f['geometry']['coordinates']:
                x, y = part[0][0]
                self.assertEqual(regions.locate(x + .01, y + .01), f'FI-{code:02}')
        self.assertEqual(regions.parts['FI-01'], 2)
        data['features'].pop()
        with self.assertRaisesRegex(ValueError, '19'):
            fi.Regions(data)

    def test_holes_edges_and_overlapping_boxes(self):
        data = boundaries()
        data['features'][0]['geometry'] = {'type': 'Polygon', 'coordinates': [box(20.2, 60, .3, .3)]}
        locate = fi.Regions(data).locate
        self.assertIsNone(locate(20.05, 60.15))
        self.assertIsNone(locate(20.55, 60.12))
        self.assertEqual(locate(20.2, 60.1), 'FI-01')
        self.assertEqual(locate(20.3, 60.1), 'FI-19')
        self.assertIsNone(locate(60.1, 20.2))


class Fixture(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.osm = self.root / 'small.osm'
        self.osm.write_text(sample_osm(), encoding='utf-8')
        self.boundary = self.root / 'boundary.json'
        self.boundary.write_text(json.dumps(boundaries(), separators=(',', ':')), encoding='utf-8')
        self.live = self.root / 'build'
        self.old = self.root / 'build.old'
        for path, pin in ((self.osm, fi.PBF), (self.boundary, fi.WFS)):
            self.enterContext(mock.patch.dict(pin, bytes=path.stat().st_size, sha256=fi.digest(path)))

    def build(self):
        return fi.build(self.osm, self.boundary, self.root)

    def snapshot(self):
        return {p.relative_to(self.live): p.read_bytes() for p in self.live.rglob('*') if p.is_file()}


class Inputs(Fixture):
    def test_pins_reject_same_length_damage_and_truncation(self):
        for path in (self.osm, self.boundary):
            raw = path.read_bytes()
            for broken in (raw[:-1], b'!' + raw[1:]):
                path.write_bytes(broken)
                with self.assertRaisesRegex(ValueError, 'SHA-256'):
                    self.build()
            path.write_bytes(raw)
        self.assertFalse(self.live.exists())
        self.assertFalse((self.root / 'build.new').exists())

    def test_timestamp_exception_is_opt_in_and_byte_exact_elsewhere(self):
        raw = self.boundary.read_bytes().replace(fi.WFS['timeStamp'].encode(), b'2026-12-29T00:00:00Z')
        self.boundary.write_bytes(raw)
        with self.assertRaisesRegex(ValueError, 'SHA-256'):
            self.build()
        _, sources = fi.verify_inputs(self.osm, self.boundary, True)
        self.assertEqual(sources['boundaries']['sha256'], fi.digest(self.boundary))
        self.assertEqual(sources['boundaries']['pinned_sha256'], fi.WFS['sha256'])
        for bad in (raw.replace(b'19.8', b'19.7'), raw + b' ', b'[]', b'{"timeStamp":null}'):
            self.boundary.write_bytes(bad)
            with self.assertRaises(ValueError):
                fi.verify_inputs(self.osm, self.boundary, True)

    def test_sole_old_build_must_be_restored(self):
        self.old.mkdir()
        (self.old / 'only-copy').write_bytes(b'keep')
        with self.assertRaisesRegex(ValueError, r'Inspect and restore build\.old/ to build/'):
            self.build()
        self.assertEqual((self.old / 'only-copy').read_bytes(), b'keep')
        self.assertFalse(self.live.exists())


@unittest.skipUnless(importlib.util.find_spec('osmium'), 'install osmium for the offline OSM fixture')
class Pilot(Fixture):
    def test_search_inventory_counts_and_repeat(self):
        result = self.build()
        receipt = json.loads((self.live / 'receipt.json').read_bytes())
        self.assertEqual(receipt['rows'], {'place': 15, 'poi': 3})
        self.assertEqual(receipt['origins']['poi'], {'n': 1, 'w': 1, 'r': 1})
        self.assertEqual(receipt['duplicates']['place'], 1)
        self.assertEqual(receipt['regions']['FI-01'], dict(place=3, poi=1, parts=2))
        self.assertEqual(receipt['regions']['FI-10'], dict(place=6, poi=1, parts=1))
        self.assertEqual(receipt['outside_bbox']['place'], 1)
        self.assertEqual(receipt['outside_polygons'], dict(place=5, poi=1))
        rejected = [json.loads(line)['name'] for line in (self.live / 'outside.jsonl').read_bytes().splitlines()]
        self.assertCountEqual(rejected, ['Hillágurra', 'Hole', 'Haparanda', 'Vyborg', 'Kirkenes', ''])
        self.assertEqual(receipt['probes']['r72']['name:se'], 'Anár')
        self.assertEqual(set(receipt['language_tags']), set(fi.LANGUAGES))
        for ref, key, value in (('n1', 'sv', 'Helsingfors'), ('n2', 'fi', 'Maarianhamina'), ('n4', 'sv', 'Åbo'),
                                ('n3', 'sv', 'Enare'), ('n3', 'se', 'Anár'), ('n3', 'smn', 'Aanaar'), ('n3', 'sms', 'Aanar')):
            self.assertEqual(receipt['probes'][ref]['name:' + key], value)
        for name in fi.DATABASES:
            with closing(sqlite3.connect(self.live / fi.GEO / name)) as db:
                self.assertEqual(db.execute('PRAGMA integrity_check').fetchall(), [('ok',)])
                meta = dict(db.execute('SELECT key,value FROM build_meta'))
                self.assertEqual(meta, receipt['metadata'])
                self.assertEqual(meta['osm_credit'], '© OpenStreetMap contributors (ODbL 1.0)')
                self.assertEqual(meta['boundary_credit'], 'Source: Statistics Finland (underlying municipal divisions: '
                                 'National Land Survey of Finland, CC BY 4.0)')
                if name == 'national.sqlite':
                    self.assertEqual(db.execute('SELECT count(*) FROM feat_idx JOIN feat USING(id)').fetchone(), (0,))
                    self.assertEqual(sorted(r[0] for r in db.execute('SELECT cls FROM poi')), ['clinic', 'hospital', 'pharmacy'])
                    continue

                def hits(q):
                    return [r[0] for r in db.execute('SELECT name FROM place_fts WHERE place_fts MATCH ?', (f'"{q}"*',))]

                for q in ('Helsinki Turku Tampere Oulu Rovaniemi Inari Mariehamn Kökar Jomala Utsjoki '
                          'Nuorgam Boratbokcá Geavgŋávuolle').split():
                    self.assertIn(q, hits(q))
                for q, target in [('Kokar', 'Kökar'), ('Boratbokca', 'Boratbokcá'), ('Jyvaskyla', 'Jyväskylä'),
                                  ('Ostersundom', 'Östersundom')]:
                    self.assertEqual(hits(q), [target])
                for q in ('Helsingfors Maarianhamina Åbo Enare Anár Aanaar Aanar Hillágurra Hillagurra Geavgnavuolle '
                          'Haparanda Kirkenes Vyborg Tallinn').split():
                    self.assertEqual(hits(q), [], q)
        before = self.snapshot()
        self.assertEqual(self.build(), result)
        self.assertEqual(self.snapshot(), before)
        self.assertFalse(self.old.exists())


class Rebuild(Fixture):
    """Exercise the actual directory transaction without osmium or repeated SQLite creation."""

    def setUp(self):
        super().setUp()

        def write(stage, pbf, regions, report):
            (stage / fi.GEO).mkdir(parents=True)
            for name in fi.FILES:
                (stage / name).write_bytes(pbf.read_bytes())

        self.enterContext(mock.patch.object(fi, 'build_databases', write))
        self.enterContext(mock.patch.object(fi, 'validate_databases', return_value=None))

    def test_failed_database_validation_and_swap_preserve_live_bytes(self):
        self.build()
        before = self.snapshot()
        rename = Path.rename

        def fail_swap(path, target):
            if path.name == 'build.new':
                raise OSError('swap')
            return rename(path, target)

        for failure in (mock.patch.object(fi, 'build_databases', side_effect=OSError('database')),
                        mock.patch.object(fi, 'validate_databases', side_effect=ValueError('bad metadata')),
                        mock.patch.object(Path, 'rename', fail_swap)):
            with failure, self.assertRaisesRegex((OSError, ValueError), 'database|metadata|swap'):
                self.build()
            self.assertEqual(self.snapshot(), before)
            self.assertFalse(self.old.exists())
            self.assertFalse((self.root / 'build.new').exists())

    def test_foreign_content_before_and_during_rebuild(self):
        self.build()
        before = self.snapshot()
        personal = self.live / fi.GEO / 'notes.txt'
        personal.write_bytes(b'private')
        with mock.patch.object(fi, 'build_databases') as writer, self.assertRaisesRegex(ValueError, 'Unexpected'):
            self.build()
        writer.assert_not_called()
        self.assertEqual(personal.read_bytes(), b'private')
        personal.unlink()
        validate = fi.validate_databases

        def add_during(*args):
            validate(*args)
            personal.write_bytes(b'new notes')

        with mock.patch.object(fi, 'validate_databases', add_during), self.assertRaisesRegex(ValueError, 'Unexpected'):
            self.build()
        self.assertEqual(personal.read_bytes(), b'new notes')
        self.assertEqual(self.snapshot(), {**before, fi.GEO / 'notes.txt': b'new notes'})

    def test_unexpected_directory_and_modifications(self):
        self.build()
        extra = self.live / 'library-data'
        extra.mkdir()
        with self.assertRaisesRegex(ValueError, 'Unexpected'):
            self.build()
        extra.rmdir()
        for path in (self.live / 'receipt.json', self.live / fi.GEO / 'national.sqlite'):
            raw = path.read_bytes()
            path.write_bytes(raw + b' ')
            with self.assertRaisesRegex(ValueError, 'Modified'):
                self.build()
            self.assertEqual(path.read_bytes(), raw + b' ')
            path.write_bytes(raw)

    def test_foreign_staging_content_is_retained_and_blocks_reuse(self):
        self.build()
        before = self.snapshot()
        private = self.root / 'build.new' / 'personal.txt'
        with mock.patch.object(fi, 'validate_databases', lambda *_: private.write_bytes(b'keep')):
            with self.assertRaisesRegex(ValueError, 'Unexpected'):
                self.build()
        with self.assertRaisesRegex(ValueError, 'Inspect existing'):
            self.build()
        self.assertEqual(private.read_bytes(), b'keep')
        self.assertEqual(self.snapshot(), before)

    def test_link_at_an_expected_directory_before_rebuild(self):
        self.build()
        geo = self.live / fi.GEO
        target = self.root / 'private'
        geo.rename(target)
        try:
            geo.symlink_to(target, target_is_directory=True)
        except OSError:
            # Some Windows volumes cannot create links. Exercise the same walk and refusal.
            target.rename(geo)
            self.enterContext(mock.patch.object(Path, 'is_symlink', lambda p: p == geo))
        with self.assertRaisesRegex(ValueError, 'Unexpected'):
            self.build()
        self.assertEqual((geo / 'places.sqlite').read_bytes(), self.osm.read_bytes())

    def test_file_link_appearing_mid_build(self):
        self.build()
        before = self.snapshot()

        def redirect(*args):
            link = self.live / fi.GEO / 'places.sqlite'
            self.enterContext(mock.patch.object(Path, 'is_symlink', lambda p: p == link))

        with mock.patch.object(fi, 'validate_databases', redirect), self.assertRaisesRegex(ValueError, 'Unexpected'):
            self.build()
        self.assertEqual(self.snapshot(), before)

    def test_retained_old_is_a_warning_and_stops_the_next_rebuild(self):
        self.build()
        before = self.snapshot()
        self.osm.write_bytes(self.osm.read_bytes().replace(b'Tampere', b'Example'))
        fi.PBF['sha256'] = fi.digest(self.osm)
        err = io.StringIO()
        with mock.patch.object(shutil, 'rmtree', side_effect=OSError('busy Åland')), redirect_stderr(err):
            status = self.build()
        self.assertTrue(status['retained_old'])
        self.assertIn('busy', status['cleanup_error'])
        self.assertIn('new build is live', err.getvalue())
        self.assertTrue(err.getvalue().isascii())
        self.assertNotEqual(before, self.snapshot())
        self.assertEqual(before, {p: (self.old / p).read_bytes() for p in before})
        self.assertEqual(fi.inspect_build(self.live)['sources']['osm']['sha256'], fi.PBF['sha256'])
        with self.assertRaisesRegex(ValueError, 'Inspect retained'):
            self.build()
