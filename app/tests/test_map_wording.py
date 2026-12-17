"""Map wording through the same HTTP endpoints as web/map.js, with tiny offline map sets."""
import json
import sqlite3
import tempfile
import threading
import unittest
from contextlib import closing
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from urllib.request import urlopen


NORMANDY = 'Basse-Normandie (Calvados, Manche, Orne)'
OSM = 'OpenStreetMap contributors, via Geofabrik basse-normandie-latest-free.gpkg.zip (ODbL 1.0)'
RPG = 'https://geoservices.ign.fr/rpg'
USDA = 'https://www.nass.usda.gov/Research_and_Science/Cropland/SARS1a.php'


class MapWording(unittest.TestCase):
    def setUp(self):
        import server  # other test modules set their data folder at import time
        self.server = server
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.geo = root / 'derived/geo'
        self.geo.mkdir(parents=True)
        paths = {key: self.geo / getattr(server, key).name for key in
                 ('MAPDB', 'WATERDB', 'CROPDB', 'BLDGDB', 'TERRAINDB', 'PLACEDB',
                  'AERIALDB', 'AERIAL_DETAIL', 'AERIAL_COAST', 'TERRAIN_DETAIL')}
        self.enterContext(patch.multiple(server, HERE=root, LIB=root / 'library-data', _pack={}, **paths))
        for cache in (server.map_contents, server._pins):
            cache.cache_clear()
            self.addCleanup(cache.cache_clear)
        http = self.enterContext(ThreadingHTTPServer(('127.0.0.1', 0), server.Handler))
        thread = threading.Thread(target=http.serve_forever, args=(.01,))
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(http.shutdown)
        self.origin = f'http://127.0.0.1:{http.server_port}'

    def get(self, path):
        with urlopen(self.origin + '/api/map/' + path, timeout=5) as response:
            return json.load(response)

    def layer(self, name, **meta):
        with closing(sqlite3.connect(self.geo / (name + '.sqlite'))) as db, db:
            db.execute('CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT)')
            db.executemany('INSERT INTO meta VALUES (?, ?)', meta.items())
            if name in ('map', 'national'):
                db.execute('CREATE TABLE poi(cls TEXT, name TEXT, lon REAL, lat REAL)')

    def resource(self, layer, kind, name, source, **detail):
        with closing(sqlite3.connect(self.geo / (layer + '.sqlite'))) as db, db:
            db.executescript('''CREATE TABLE resource(id INTEGER PRIMARY KEY, source_id TEXT, kind TEXT,
                              name TEXT, lat REAL, lon REAL, detail TEXT, source TEXT);
                              CREATE VIRTUAL TABLE spatial USING rtree(id,minx,maxx,miny,maxy);
                              INSERT INTO spatial VALUES(1,0,0,49,49);''')
            db.execute("INSERT INTO resource VALUES(1,'block:1',?,?,49,0,?,?)",
                       (kind, name, json.dumps(detail), source))

    def check_apple(self, source, summary):
        # Identical coordinates on purpose. The map and record supply the wording.
        self.resource('crops', 'orchard', 'Apples', source, crop='Apples', crop_acres=24.7,
                      perennial_acres=37.1, year=2025)
        near, = self.get('near?lat=49&lon=0&cls=orchard')
        self.assertEqual((near['source'], near['detail']), (source, summary))
        box = 'west=-0.006&east=0.006&south=48.994&north=49.006&lat=49&lon=0&kinds=orchard'
        member, = self.get('members?' + box)['items']
        pin, = self.get('pins?zoom=17&' + box)['points']
        for item in (member, pin):
            self.assertEqual((item['source'], item['summary']), (source, summary))
            self.assertEqual(item['detail']['year'], 2025)
            self.assertEqual(item['detail']['crop_acres'], 24.7)
        for item in (near, member, pin):
            self.assertEqual(item.get('crop_declaration'), 'IGN/ASP, RPG 2025' if source == RPG else None)
        return member

    def test_us_crop_and_credits_without_region_metadata(self):
        self.layer('map', data_as_of='2026-10-25T21:21:21Z')
        self.layer('crops', built='{"year":2025,"cells":1,"states":1}')
        self.check_apple(USDA, 'Apples · about 25 acres in this block')
        info = self.get('info')
        self.assertEqual(info['units'], 'us')
        self.assertEqual(info['meta'], {'data_as_of': '2026-10-25T21:21:21Z'})
        self.assertIn('USDA Cropland Data Layer 2025', json.dumps(info['datasets']))
        self.assertNotIn('layers', info)

    def test_us_state_pack_keeps_its_dataset_list(self):
        (self.server.HERE / 'pack.json').write_text('{"map":"CA"}')
        (self.server.HERE / 'map-set.json').write_text('{"name":"CA","files":{}}')
        self.layer('map')
        self.layer('national', region='US national')
        self.layer('crops', built='{"year":2025,"cells":1,"states":1}')
        info = self.get('info')
        self.assertEqual(info['units'], 'us')
        self.assertEqual(info['datasets'][0]['label'], 'Main roads, towns and water for the whole US (OpenStreetMap, USGS)')
        self.assertIn('USDA Cropland Data Layer', info['datasets'][-1]['label'])

    def test_normandy_crop_on_the_overlay_pin_and_nearby(self):
        self.layer('national', region=NORMANDY)
        self.layer('crops', attribution='IGN/ASP, RPG 2025')
        member = self.check_apple(RPG, 'Apples · about 10 ha in this block')
        self.assertEqual(member['detail']['crop_ha'], 10)
        self.assertEqual(member['detail']['perennial_ha'], 15.01)

    def test_berlin_with_no_crops_or_date_fallback(self):
        self.layer('map', region='DE-BE', source='OpenStreetMap contributors, via Geofabrik berlin.gpkg (ODbL 1.0)',
                   data_as_of='2026-10-17', help_points='Geoportal Berlin (dl-de/zero-2.0)')
        info = self.get('info')
        self.assertEqual(info['units'], 'metric')
        self.assertEqual(info['meta']['region'], 'DE-BE')
        self.assertEqual(info['meta']['data_as_of'], '2026-10-17')
        self.assertIn('Geoportal Berlin', json.dumps(info['datasets']))
        self.assertNotRegex(json.dumps(info), 'USDA|USGS|Orchards')

    def receipt(self, name, *layers, **fields):
        files = {f'derived/geo/{layer}.sqlite': (self.geo / (layer + '.sqlite')).stat().st_size for layer in layers}
        (self.server.HERE / 'map-set.json').write_text(json.dumps(dict(name=name, files=files, **fields)))

    def test_switch_from_us_pack_to_spain_ignores_leftover_layers(self):
        (self.server.HERE / 'pack.json').write_text('{"map":"CA"}')
        self.layer('national', region='US national', source='US roads', credit='US credit',
                   data_as_of='2026-10-25', help_points='US hospitals', bounds='-125,24,-66,49')
        self.layer('map', region='CA', source='California streets')
        self.layer('crops', source='USDA', attribution='US crops')
        self.resource('crops', 'orchard', 'Apples', USDA, crop='Apples')
        self.layer('water', source='USGS')
        self.receipt('CA', 'national', 'map', 'crops', 'water')
        us = self.get('info')
        self.assertEqual(us['units'], 'us')
        self.assertIn('orchard', us['layers'])
        self.assertIn('USDA Cropland Data Layer', us['datasets'][-1]['label'])

        # Neither an empty file list nor a listed file that identifies a different map is a match.
        for layers in ((), ('national', 'map')):
            with self.subTest(layers=layers):
                self.receipt('ES', *layers, country='ES', title='All of Spain', bounds=[-18, 27, 5, 44])
                info = self.get('info')
                self.assertEqual(info['units'], 'metric')
                self.assertEqual(info['meta']['region'], 'All of Spain')
                self.assertEqual(info['bounds'], [-18, 27, 5, 44])
                self.assertEqual(info['layers'], [])
                self.assertEqual(info['datasets'], [{'label': 'All of Spain', 'status': ''}])
                self.assertNotRegex(json.dumps(info), 'US|California|2026-10-25|-125')

    def test_spain_uses_matching_streets_and_layer_credits(self):
        self.layer('national', credit='OpenStreetMap · Natural Earth', data_as_of='2026-11-01')
        self.layer('map', region='US national', help_points='US hospitals')
        self.layer('water', region='ES', source='Spanish water inventory', attribution='Spain water')
        self.resource('water', 'dam', 'Example', 'Spain water')
        self.layer('crops', region='DE-BE', source='Berlin crops')
        self.layer('terrain', country='US', source='USGS')
        self.layer('buildings', source='Leftover buildings')
        self.receipt('ES', 'national', 'map', 'water', 'crops', 'terrain',
                     country='ES', title='All of Spain', bounds=[-18, 27, 5, 44])
        info = self.get('info')
        self.assertEqual(info['units'], 'metric')
        self.assertEqual(info['meta']['region'], 'All of Spain')
        self.assertEqual(info['bounds'], [-18, 27, 5, 44])
        self.assertEqual(info['meta']['data_as_of'], '2026-11-01')
        self.assertEqual(info['credit'], 'OpenStreetMap · Natural Earth · Spain water')
        self.assertEqual(info['layers'], ['dam'])
        self.assertIn('Spanish water inventory', json.dumps(info['datasets']))
        self.assertNotRegex(json.dumps(info), 'US hospitals|Berlin crops|Leftover buildings|USGS')

    def test_us_receipt_overrides_leftover_regional_streets(self):
        self.layer('national', region=NORMANDY, credit='IGN')
        for name, fields in [('CA', {}), ('us', {}), ('base', {}), ('All', {'country': 'US'})]:
            with self.subTest(name=name):
                self.receipt(name, 'national', **fields)
                self.assertEqual(self.get('info')['units'], 'us')

    def test_us_water_without_state_keeps_its_country_and_miles(self):
        self.layer('national', region='US-CA')
        self.resource('water', 'dam', 'Example', '', height_ft=41)
        place, = self.server.water_places('Example', near=(48.9, 0))
        self.assertEqual(place['detail'], 'United States · 7 mi away')
        self.assertEqual(self.get('info')['units'], 'us')

    def test_regional_water_uses_original_measurements_and_region(self):
        self.layer('national', region=NORMANDY)
        self.resource('water', 'dam', 'Example', 'ROE', height_m=12.5, height_ft=41)
        place, = self.server.water_places('Example', near=(48.9, 0))
        self.assertEqual(place['detail'], NORMANDY + ' · 12.5 m high · 11 km away')
        near, = self.get('near?lat=49&lon=0&cls=dam')
        self.assertEqual(near['detail'], '12.5 m high')

    def test_original_lake_area_wins_over_rounded_acres(self):
        self.layer('national', region=NORMANDY)
        self.resource('water', 'lake', 'Example', 'IGN', area_ha=2.41, area_acres=6)
        near, = self.get('near?lat=49&lon=0&cls=lake')
        self.assertEqual(near['detail'], '2.41 ha')

    def test_normandy_names_the_map_and_each_installed_layer(self):
        (self.server.HERE / 'pack.json').write_text('{"map":"FR-BN"}')
        self.layer('map')  # the empty companion is not the street map
        self.layer('national', region=NORMANDY, source=OSM, data_as_of='2026-11-24T21:00:00Z',
                   bounds='-2.11,48.02,1.13,49.88')
        self.layer('places', source='IGN BD TOPO v3.5, populations from INSEE (Licence Ouverte 2.0)')
        self.layer('water', source='IGN BD TOPO v3.5 (D014); Sandre/OFB ROE; Licence Ouverte 2.0')
        self.layer('buildings', source='IGN BD TOPO v3.5 (Licence Ouverte 2.0): D014')
        self.layer('terrain', source='IGN BD ALTI v2 25 m, Licence Ouverte 2.0', attribution='IGN, BD ALTI 25 m')
        self.layer('crops', source='IGN/ASP Registre parcellaire graphique 2025, Licence Ouverte 2.0',
                   attribution='IGN/ASP, RPG 2025', built='{"year":2025,"cells":1,"states":3}')
        info = self.get('info')
        self.assertEqual(info['units'], 'metric')
        self.assertEqual(info['meta']['region'], NORMANDY)
        self.assertEqual(info['meta']['data_as_of'], '2026-11-24T21:00:00Z')
        self.assertEqual(info['bounds'], [-2.11, 48.02, 1.13, 49.88])
        self.assertIn('IGN/ASP, RPG 2025', info['credit'])
        for source in (OSM, 'INSEE', 'Sandre/OFB ROE', 'BD TOPO v3.5 (Licence', 'BD ALTI', 'Registre parcellaire'):
            self.assertIn(source, json.dumps(info['datasets']))
        self.assertNotRegex(json.dumps(info), 'USDA|USGS|whole US|United States|ZIP|lower 48')
        # A French receipt names the region by code. The street database has its full title.
        self.receipt('FR-BN', 'map', 'national', 'places', 'water', 'buildings', 'terrain', 'crops')
        installed = self.get('info')
        for field in ('meta', 'credit', 'datasets', 'units', 'bounds'):
            self.assertEqual(installed[field], info[field])
