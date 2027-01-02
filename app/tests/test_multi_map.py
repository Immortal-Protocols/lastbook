"""Several maps in one library (docs/MAPS.md): adding one, choosing which is shown, and the library's own, which never moves.

Offline. Each map is a real one with a town, a hospital and a mine, in databases made with the tools' own schema."""
import http.client
import json
import shutil
import sqlite3
import threading
import unittest
import zipfile
from contextlib import closing
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

import server
from app.tests import shorttemp
from engine.setup import api, install
from tools import build_map, build_region_es

GEO = Path('derived', 'geo')
ATLAS = Path('library-data', 'geography', 'resources', 'atlas.sqlite')


def make_map(folder, name, town, lon, lat):
    """A whole map laid out in `folder` as setup installs one, and as an added one is kept."""
    (folder / GEO).mkdir(parents=True, exist_ok=True)
    (folder / ATLAS).parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(folder / GEO / 'national.sqlite')) as db, db:
        db.executescript(build_map.MAP_SCHEMA)
        db.execute('INSERT INTO feat VALUES (1, ?, ?, ?, 6, ?)', ('place', 'city', town, build_map.pack([[lon, lat]])))
        db.execute('INSERT INTO feat_idx VALUES (1, ?, ?, ?, ?, 6, 30)', (lon, lon, lat, lat))
        db.execute("INSERT INTO poi VALUES (1, 'hospital', ?, ?, ?)", (f'{town} hospital', lon, lat))
        build_region_es.build_places(db, folder / GEO / 'places.sqlite', name)
    with closing(sqlite3.connect(folder / ATLAS)) as db, db:
        db.executescript('CREATE TABLE resource(id INTEGER PRIMARY KEY, source_id TEXT, kind TEXT, name TEXT, lat REAL, lon REAL, detail TEXT, source TEXT);'
                         'CREATE VIRTUAL TABLE spatial USING rtree(id, minx, maxx, miny, maxy);')
        db.execute("INSERT INTO resource VALUES (1, '1', 'mineral', ?, ?, ?, '{}', 'made up')", (f'{town} mine', lat, lon))
        db.execute('INSERT INTO spatial VALUES (1, ?, ?, ?, ?)', (lon, lon, lat, lat))
    build_region_es.finish_databases(folder / GEO, {}, 1)
    files = {p.relative_to(folder).as_posix(): p.stat().st_size for p in (*(folder / GEO).iterdir(), folder / ATLAS)}
    (folder / 'map-set.json').write_text(json.dumps({'name': name, 'files': files}), encoding='utf-8')


def contents(folder):
    return {p.relative_to(folder).as_posix(): p.read_bytes() for p in folder.rglob('*') if p.is_file()}


class SeveralMaps(unittest.TestCase):
    def setUp(self):
        self.tmp = shorttemp.mkdtemp('lastbook-maps-')
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.lib = self.library('LastbookData', 'CA', 'Owntown', -120.5, 40.5)
        self.before = contents(self.lib)

    def library(self, folder, *own):
        lib = self.tmp / folder
        make_map(lib, *own)
        (lib / 'library-data' / 'catalog.json').write_text('{}', encoding='utf-8')
        return lib

    def zip(self, name='RJ', town='Addedtown', lon=-43.2, lat=-22.9):
        src = self.tmp / 'src'
        shutil.rmtree(src, ignore_errors=True)
        make_map(src, name, town, lon, lat)
        path = self.tmp / 'map.zip'
        with zipfile.ZipFile(path, 'w', zipfile.ZIP_DEFLATED) as z:
            for rel, data in contents(src).items():
                z.writestr(rel, data)
        return path

    def add(self, *of):
        """Adds a map and gives its folder's name."""
        install.add_map(self.lib, self.zip(*of))
        return install.shown_map(self.lib)

    def assertUnchanged(self):
        self.assertEqual(contents(self.lib), self.before)
        self.assertEqual((install.added_maps(self.lib), install.shown_map(self.lib)), ({}, None))


class Library(SeveralMaps):
    def test_choosing_the_librarys_own_map_when_it_is_already_shown_changes_nothing(self):
        install.show_map(self.lib, None)
        self.assertUnchanged()

    def test_a_first_choice_that_cannot_be_saved_leaves_the_library_as_it_was(self):
        with mock.patch.object(install, '_write_json', side_effect=PermissionError(13, 'denied')), self.assertRaises(install.Refused) as e:
            self.add()
        self.assertEqual(e.exception.code, 'folder')
        self.assertUnchanged()

    def test_a_later_choice_that_cannot_be_saved_keeps_the_map_shown(self):
        rio = self.add()
        paris = self.add('FR', 'Paris', 2.35, 48.85)
        with mock.patch.object(install, '_write_json', side_effect=PermissionError(13, 'denied')), self.assertRaises(install.Refused):
            install.show_map(self.lib, rio)
        self.assertEqual(install.shown_map(self.lib), paris)

    def test_adding_shows_the_new_map_and_leaves_the_librarys_own_in_place(self):
        folder = self.add()
        self.assertEqual(install.added_maps(self.lib), {folder: 'RJ'})
        after = contents(self.lib)
        self.assertEqual({rel: after[rel] for rel in self.before}, self.before)
        self.assertEqual(contents(self.lib / install.MAPS / folder), contents(self.tmp / 'src'))
        self.assertEqual(sorted(p.name for p in (self.lib / install.MAPS).iterdir()), [folder])     # nothing left of the unpacking
        install.show_map(self.lib, None)
        self.assertIsNone(install.shown_map(self.lib))
        self.assertFalse((self.lib / install.SHOWN).exists())
        install.show_map(self.lib, folder)
        self.assertEqual(install.shown_map(self.lib), folder)

    def test_adding_the_same_map_again_replaces_only_its_earlier_copy(self):
        paris = self.add('FR', 'Paris', 2.35, 48.85)
        own = self.add('CA', 'Newtown', -121, 41)     # as the library's own is named
        rio = self.add()
        again = self.add('RJ', 'Newer', -43.2, -22.9)
        self.assertEqual(install.added_maps(self.lib), {paris: 'FR', own: 'CA', again: 'RJ'})
        self.assertFalse((self.lib / install.MAPS / rio).exists())
        self.assertEqual(contents(self.lib / install.MAPS / again), contents(self.tmp / 'src'))
        after = contents(self.lib)
        self.assertEqual({rel: after[rel] for rel in self.before}, self.before)

    def test_an_earlier_copy_still_open_on_windows_is_not_listed_and_goes_at_the_next_add(self):
        earlier = self.add()
        real = shutil.rmtree
        with mock.patch.object(install.shutil, 'rmtree', lambda p, **k: None if Path(p).name == earlier else real(p, **k)):
            again = self.add()
        self.assertEqual(list(install.added_maps(self.lib)), [again])
        self.assertTrue((self.lib / install.MAPS / earlier).is_dir())
        mine = self.lib / install.MAPS / 'mine'
        mine.mkdir()     # not one add_map made
        self.add('FR', 'Paris', 2.35, 48.85)
        self.assertFalse((self.lib / install.MAPS / earlier).exists())
        self.assertTrue(mine.is_dir())

    def test_a_choice_that_makes_no_sense_means_the_librarys_own_map(self):
        folder = self.add()
        make_map(self.tmp / 'outside', 'XX', 'Outside', 0, 0)
        for active in ('gone', '', '.', '..', '../../..', str(self.tmp / 'outside'), f'{folder}/.', None, 5, [folder]):
            with self.subTest(active=active):
                (self.lib / install.SHOWN).write_text(json.dumps({'active': active}), encoding='utf-8')
                self.assertIsNone(install.shown_map(self.lib))
                if active is not None:     # None asks for the library's own
                    with self.assertRaises(install.Refused) as e:
                        install.show_map(self.lib, active)
                    self.assertEqual(e.exception.code, 'missing')
        for text in ('', '{', '[]', '{}', '"RJ"'):
            with self.subTest(text=text):
                (self.lib / install.SHOWN).write_text(text, encoding='utf-8')
                self.assertIsNone(install.shown_map(self.lib))

    def test_only_a_map_that_is_listed_can_be_shown(self):
        folder = self.add()
        maps = self.lib / install.MAPS
        make_map(maps / '_mine', 'XX', 'Mine', 0, 0)     # whole, in a folder whose name is not one add_map gives
        for damage in ('', '{', '[]', '{}', '{"name": "RJ"}', None):
            shutil.copytree(maps / folder, maps / 'broken')
            (maps / 'broken' / 'map-set.json').unlink()
            if damage is not None:
                (maps / 'broken' / 'map-set.json').write_text(damage, encoding='utf-8')
            self.assertEqual(install.added_maps(self.lib), {folder: 'RJ'}, damage)
            for other in ('_mine', 'broken'):
                with self.subTest(other, damage=damage):
                    with self.assertRaises(install.Refused) as e:
                        install.show_map(self.lib, other)
                    self.assertEqual((e.exception.code, install.shown_map(self.lib)), ('missing', folder))
                    (self.lib / install.SHOWN).write_text(json.dumps({'active': other}), encoding='utf-8')
                    self.assertIsNone(install.shown_map(self.lib))
                    install.show_map(self.lib, folder)
            shutil.rmtree(maps / 'broken')

    def test_a_maps_own_name_cannot_choose_where_it_goes(self):
        for name in ('../../evil', '..', '.adding', '-', '_rio', '__', '._-x', 'São Paulo / 1:50', 'x' * 300, 'con\\..\\x', 'CON.x'):
            with self.subTest(name=name):
                folder = self.add(name)
                self.assertRegex(folder, install.MAP_FOLDER.pattern + r'\Z')
                self.assertNotIn('.', folder)     # Windows keeps CON.x and the like for itself
                self.assertEqual(install.added_maps(self.lib)[folder], name)
        self.assertEqual({rel for rel in contents(self.lib) if not rel.startswith('derived/geo/maps')}, set(self.before))

    def test_a_file_that_is_not_a_whole_map_changes_nothing(self):
        good = self.zip().read_bytes()
        middle = bytearray(good)
        middle[60:400] = bytes(340)
        def files(*pairs):
            path = self.tmp / 'made.zip'
            with zipfile.ZipFile(path, 'w') as z:
                for pair in pairs:
                    z.writestr(*pair)
            return path.read_bytes()
        listed = json.dumps({'name': 'X', 'files': {'derived/geo/national.sqlite': 9}})
        for what, data in {'text': b'not a zip', 'empty': b'', 'cut short': good[:len(good) // 2], 'damaged inside': bytes(middle),
                           'no list': files(('derived/geo/national.sqlite', b'x')), 'a listed file is missing': files(('map-set.json', listed)),
                           'outside': files(('../evil.sqlite', b'x'), ('map-set.json', listed)),
                           'other files': files(('library-data/catalog.json', b'{}'), ('map-set.json', listed))}.items():
            with self.subTest(what):
                path = self.tmp / 'bad.zip'
                path.write_bytes(data)
                with self.assertRaises(install.Refused):
                    install.add_map(self.lib, path)
                self.assertUnchanged()

    def test_a_full_disk_changes_nothing(self):
        path = self.zip()
        with mock.patch.object(install, '_rename', side_effect=OSError(28, 'No space left on device')), self.assertRaises(OSError):
            install.add_map(self.lib, path)
        self.assertUnchanged()

    def test_an_upgrade_takes_the_added_maps_along_and_keeps_the_one_shown(self):
        folder = self.add()
        added = contents(self.lib / install.MAPS)
        new = self.library('new', 'CA', 'Owntown', -120.5, 40.5)
        install.switch(new, self.lib)
        self.assertEqual(contents(self.lib / install.MAPS), added)
        self.assertEqual(install.shown_map(self.lib), folder)

    def test_an_upgrade_with_another_map_of_its_own_shows_that_one_first(self):
        folder = self.add()
        install.switch(self.library('new', 'us', 'Everywhere', -98, 39), self.lib)
        self.assertEqual(install.added_maps(self.lib), {folder: 'RJ'})
        self.assertIsNone(install.shown_map(self.lib))

    def test_a_refused_upgrade_puts_the_added_maps_back(self):
        self.add()
        before = contents(self.lib)
        new = self.library('new', 'CA', 'Owntown', -120.5, 40.5)
        with mock.patch.object(install, '_rename', side_effect=PermissionError(13, 'in use')), self.assertRaises(install.Refused):
            install.switch(new, self.lib)
        self.assertEqual(contents(self.lib), before)


class Local(server.Handler):
    """The app's own handler, quiet, and able to stand for another device on the network."""
    address = '127.0.0.1'

    def setup(self):
        super().setup()
        self.client_address = (self.address, 1)

    def log_message(self, *a):
        pass


class Served(SeveralMaps):
    def setUp(self):
        super().setUp()
        for p in (mock.patch.object(server, 'HERE', self.lib), mock.patch.object(server, 'LIB', self.lib / 'library-data'),
                  mock.patch.object(server, 'home_area', return_value=None),
                  mock.patch.object(api, 'SETUP', api.Setup('manage', self.tmp / 'settings', self.tmp, current=self.lib))):
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(self.close_databases)
        http_server = ThreadingHTTPServer(('127.0.0.1', 0), Local)
        self.port = http_server.server_port
        worker = threading.Thread(target=http_server.serve_forever, daemon=True)
        worker.start()
        self.addCleanup(lambda: (http_server.shutdown(), worker.join(), http_server.server_close()))

    @staticmethod
    def close_databases():
        """This thread's connections: Windows does not delete a file that is open."""
        for db in server._tls.__dict__.pop('dbs', {}).values():
            db.close()

    def ask(self, path, body=None):
        """(status, answer) from a connection, and so a server thread, of its own."""
        with closing(http.client.HTTPConnection('127.0.0.1', self.port, timeout=10)) as c:
            if body is None:
                c.request('GET', path)
            else:
                c.request('POST', path, json.dumps(body), {'Content-Type': 'application/json'})
            r = c.getresponse()
            return r.status, json.loads(r.read())

    def add_over_http(self, *of):
        status, answer = self.ask('/api/setup/maps', {'file': str(self.zip(*of))})
        self.assertEqual(status, 200, answer)
        return answer['shown']

    TILES = {'Owntown': '8/42/96', 'Addedtown': '8/97/144'}     # the zoom 8 tile each town is in

    def seen(self, version=''):
        """The towns each part of the map knows: tiles, pins, the resource layer, and the search."""
        query = f'?v={version}' if version else ''
        world = 'west=-179&south=-60&east=179&north=80&zoom=4'
        return {'tiles': [t for t, tile in self.TILES.items() if t in json.dumps(self.ask(f'/api/map/tile/{tile}{query}')[1])],
                'pins': [t for t in self.TILES if f'{t} hospital' in json.dumps(self.ask(f'/api/map/pins?{world}&kinds=hospital')[1])],
                'mines': [t for t in self.TILES if f'{t} mine' in json.dumps(self.ask(f'/api/map/resources?{world}&kinds=mineral')[1])],
                'search': [t for t in self.TILES if any(p['name'] == t for p in self.ask(f'/api/places?q={t}')[1])]}

    def test_an_ordinary_librarys_map_is_found(self):
        self.assertEqual(self.seen(), dict.fromkeys(('tiles', 'pins', 'mines', 'search'), ['Owntown']))
        self.assertEqual(self.ask('/api/setup/maps'), (200, {'shown': None, 'added': []}))

    def test_every_part_of_the_map_follows_the_one_shown(self):
        own = self.ask('/api/map/info')[1]
        folder = self.add_over_http()
        self.assertEqual(self.ask('/api/setup/maps')[1], {'shown': folder, 'added': [{'folder': folder, 'name': 'RJ'}]})
        self.assertEqual(self.seen(), dict.fromkeys(('tiles', 'pins', 'mines', 'search'), ['Addedtown']))
        info = self.ask('/api/map/info')[1]
        self.assertNotEqual(info['version'], own['version'])
        self.assertAlmostEqual(info['bounds'][0], -43.2, delta=0.5)
        self.assertEqual(set(info['layers']), {'hospital', 'mineral'})
        self.assertEqual(self.ask('/api/setup/maps', {'show': None}), (200, {'shown': None, 'added': [{'folder': folder, 'name': 'RJ'}]}))
        self.assertEqual(self.seen(), dict.fromkeys(('tiles', 'pins', 'mines', 'search'), ['Owntown']))
        self.assertEqual(self.ask('/api/map/info')[1], own)

    def test_a_tile_belongs_to_the_map_its_address_names(self):
        """A browser keeps a tile by its address for a day, so one asked for just as the map changes must not be the other map's."""
        own = self.ask('/api/map/info')[1]['version']
        self.add_over_http()
        added = self.ask('/api/map/info')[1]['version']
        self.assertEqual(self.seen(own)['tiles'], ['Owntown'])
        self.assertEqual(self.seen(added)['tiles'], ['Addedtown'])
        self.ask('/api/setup/maps', {'show': None})
        self.assertEqual(self.seen(own)['tiles'], ['Owntown'])
        self.assertEqual(self.seen(added)['tiles'], ['Addedtown'])
        self.add_over_http()     # a newer copy takes the earlier one's place
        self.assertEqual(self.seen(added)['tiles'], ['Addedtown'])

    def test_a_shown_map_that_is_damaged_gives_way_to_the_librarys_own(self):
        folder = self.add_over_http()
        added = self.ask('/api/map/info')[1]['version']
        (self.lib / install.MAPS / folder / 'map-set.json').write_text('{', encoding='utf-8')
        self.assertEqual(self.ask('/api/setup/maps')[1], {'shown': None, 'added': []})
        self.assertEqual(self.seen(), dict.fromkeys(('tiles', 'pins', 'mines', 'search'), ['Owntown']))
        self.assertEqual(self.seen(added)['tiles'], ['Owntown'])
        self.assertEqual(self.ask('/api/setup/maps', {'show': folder})[1]['code'], 'missing')

    def test_the_maps_change_one_at_a_time(self):
        rio = self.add()
        paris = str(self.zip('FR', 'Paris', 2.35, 48.85))
        entered, release, real, first = threading.Event(), threading.Event(), install.unpack, []
        def held(*a, **k):
            entered.set()
            release.wait(10)
            return real(*a, **k)
        with mock.patch.object(install, 'unpack', held):
            adding = threading.Thread(target=lambda: first.append(self.ask('/api/setup/maps', {'file': paris})))
            adding.start()
            self.assertTrue(entered.wait(10))
            before = contents(self.lib)
            for change in ({'file': paris}, {'show': None}, {'show': rio}):
                with self.subTest(change=change):
                    status, answer = self.ask('/api/setup/maps', change)
                    self.assertEqual((status, answer['code']), (409, 'busy'))
            self.assertEqual(contents(self.lib), before)
            self.assertEqual(self.ask('/api/setup/maps')[1], {'shown': rio, 'added': [{'folder': rio, 'name': 'RJ'}]})     # still answered
            release.set()
            adding.join(10)
        self.assertEqual((first[0][0], sorted(install.added_maps(self.lib).values())), (200, ['FR', 'RJ']))
        self.assertEqual(self.ask('/api/setup/maps', {'show': rio})[1]['shown'], rio)

    def test_a_request_keeps_the_map_it_began_with(self):
        folder = self.add()
        @server.one_map
        def request(_):
            before = server.map_dir()
            install.show_map(self.lib, None)
            return before, server.map_dir()
        self.assertEqual(request(None), (self.lib / install.MAPS / folder,) * 2)
        self.assertEqual(server.map_dir(), self.lib)

    def test_street_addresses_are_the_librarys_whichever_map_is_shown(self):
        self.add()
        for q in ('Hauptstr.+5,+10117+Berlin', '12+Main+St'):
            with self.subTest(q), mock.patch.object(server.address_search, 'find_addresses', return_value=[]) as find, \
                    mock.patch.object(server.address_search, 'is_german_postcode_query', return_value=False) as postcode:
                self.ask(f'/api/places?q={q}')
                self.assertEqual({c.args[1] for c in (*find.call_args_list, *postcode.call_args_list)}, {self.lib / GEO})

    def test_what_cannot_be_done_says_why_and_changes_nothing(self):
        text = self.tmp / 'notes.zip'
        text.write_text('not a map', encoding='utf-8')
        for body, status, code in (({}, 400, 'bad_request'), ({'show': 5}, 400, 'bad_request'), ({'file': None}, 400, 'bad_request'),
                                   ({'show': 'gone'}, 400, 'missing'), ({'file': str(self.tmp / 'gone.zip')}, 400, 'missing'),
                                   ({'file': str(self.tmp)}, 400, 'missing'), ({'file': ''}, 400, 'missing'), ({'file': str(text)}, 400, 'unpack')):
            with self.subTest(body=body):
                got, answer = self.ask('/api/setup/maps', body)
                self.assertEqual((got, answer['code']), (status, code))
                self.assertTrue(answer['error'])
        with mock.patch.object(install, 'unpack', side_effect=OSError(28, 'No space left on device')):
            status, answer = self.ask('/api/setup/maps', {'file': str(self.zip())})
        self.assertEqual((status, answer['code']), (507, 'no_space'))
        self.assertUnchanged()

    def test_a_path_can_be_pasted_as_windows_copies_it(self):
        self.assertEqual(self.ask('/api/setup/maps', {'file': f' "{self.zip()}" '})[0], 200)

    def test_only_this_computer_may_list_or_change_the_maps(self):
        self.add()
        shown = install.shown_map(self.lib)
        with mock.patch.object(Local, 'address', '192.168.1.20'), mock.patch.object(Local, 'lan_ok', return_value=True):     # a phone let in with the key
            self.assertEqual(self.ask('/api/setup/maps')[0], 403)
            self.assertEqual(self.ask('/api/setup/maps', {'show': None})[0], 403)
        self.assertEqual(install.shown_map(self.lib), shown)


if __name__ == '__main__':
    unittest.main()
