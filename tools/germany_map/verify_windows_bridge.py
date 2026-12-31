"""Exercise Lastbook's real Windows desktop request bridge with outbound connections blocked."""

import argparse
from importlib.util import module_from_spec, spec_from_file_location
import json
import math
import os
from pathlib import Path
import socket
import sys
from threading import Event
from urllib.parse import urlencode


def block_connections(*args, **kwargs):
    raise AssertionError('Attempted an outbound connection during the offline check')


def request(bridge, route, **params):
    if params:
        route += '?' + urlencode(params)
    done = Event()
    result = []

    def receive(response):
        result.append(response)
        done.set()

    bridge.fetch('GET', bridge.origin + route, {}, None, receive, False)
    if not done.wait(30):
        raise TimeoutError(route)
    response = result[0]
    try:
        if response.status != 200:
            raise RuntimeError(f'{route}: HTTP {response.status}')
        return json.loads(response.body)
    finally:
        response.release()


def tile_coordinates(lat, lon, zoom):
    n = 2 ** zoom
    return (int((lon + 180) / 360 * n),
            int((1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * n))


def metres_to_point(row, lat, lon):
    north = math.radians(row['lat'] - lat)
    east = math.radians(row['lon'] - lon) * math.cos(math.radians(lat))
    return 6_371_008.8 * math.hypot(north, east)


def check_point(bridge, point):
    lat, lon, kind = point['lat'], point['lon'], point['class']
    radius = point['radius_m']
    north = math.degrees(radius / 6_371_008.8)
    east = north / math.cos(math.radians(lat))
    area = {'west': lon - east, 'south': lat - north,
            'east': lon + east, 'north': lat + north, 'kinds': kind}
    member_rows = request(bridge, '/api/map/members', **area, lat=lat, lon=lon)['items']
    pin_rows = request(bridge, '/api/map/pins', **area, zoom=18)['points']
    near_rows = request(bridge, '/api/map/near', lat=lat, lon=lon, cls=kind, limit=5)
    expected = point.get('count', int(point.get('present', True)))
    for route, rows in [('members', member_rows), ('pins', pin_rows), ('near', near_rows)]:
        matching = [row for row in rows if row['cls'] == kind and metres_to_point(row, lat, lon) <= radius
                    and ('name' not in point or row['name'] == point['name'])]
        if len(matching) != expected:
            raise ValueError(f"{point['id']} on {route}: expected {expected}, observed {len(matching)}")
    print(f"PASS pins, members and near  {point['id']}")


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('upstream', type=Path, help='Lastbook source root')
    ap.add_argument('data', type=Path, help='standalone local map preview')
    ap.add_argument('expectations', type=Path, help='map fixture JSON')
    ap.add_argument('--near', required=True, nargs=2, type=float, metavar=('LAT', 'LON'))
    ap.add_argument('--require-regional-info', action='store_true', help='verify the proposed standalone-map metadata behavior')
    ap.add_argument('--map-only', action='store_true', help='verify a bare map set without copying or creating an app catalog')
    ap.add_argument('--server-overlay', type=Path, help='optional candidate server.py')
    args = ap.parse_args()
    upstream = args.upstream.resolve()
    data = args.data.resolve()
    fixtures = json.loads(args.expectations.read_text(encoding='utf-8'))
    catalog = data / 'library-data' / 'catalog.json'
    if args.map_only:
        if catalog.exists() or not (data / 'map-set.json').is_file():
            ap.error('--map-only requires a bare map-set folder')
    elif not catalog.is_file() or json.loads(catalog.read_text(encoding='utf-8')) != []:
        ap.error('use an isolated preview with an empty catalog or pass --map-only')
    os.environ['LASTBOOK_DATA'] = str(data)
    os.environ['SURVIVAL_DISABLE_INDEX_WATCH'] = '1'
    socket.socket.connect = block_connections
    socket.socket.connect_ex = block_connections
    socket.create_connection = block_connections
    sys.path[:0] = [str(upstream), str(upstream / 'app')]
    if args.server_overlay:
        spec = spec_from_file_location('server', args.server_overlay.resolve())
        sys.modules['server'] = module_from_spec(spec)
        spec.loader.exec_module(sys.modules['server'])
    import bridge as windows_bridge
    import server

    client = windows_bridge.Bridge(server, 'buffer', windows_bridge.ORIGIN_WINDOWS)
    map_info = request(client, '/api/map/info')
    if map_info['meta'].get('region') != fixtures['name'] or map_info['national']['state'] != 'complete':
        raise ValueError('The desktop bridge did not open the expected completed map')
    print(f"PASS desktop bridge opened {fixtures['name']} version {map_info['version']}")
    if args.require_regional_info:
        if not map_info.get('regional') or not map_info.get('bounds') or not map_info.get('layers'):
            raise ValueError('Standalone map info did not advertise its coverage and layers')
        if any('USGS GNIS' in dataset['label'] for dataset in map_info['datasets']):
            raise ValueError('Standalone regional map info still labels search data as USGS GNIS')
        print('PASS standalone map info advertises regional coverage, layers and sources')
    elif 'layers' not in map_info or map_info.get('bounds') is None:
        print('NOTE standalone map info did not advertise layers and bounds')

    for zoom in (10, 13, 16):
        x, y = tile_coordinates(*args.near, zoom)
        layers = request(client, f'/api/map/tile/{zoom}/{x}/{y}')['layers']
        if not layers.get('road'):
            raise ValueError(f'No road geometry in tile {zoom}/{x}/{y}')
        print(f'PASS map tile {zoom}/{x}/{y}  {", ".join(sorted(layers))}')
    for place in fixtures.get('places', []):
        rows = request(client, '/api/places', q=place['query'])
        named = [row for row in rows if row['name'] == place['name']]
        if not named:
            raise ValueError(f"Place search did not find {place['name']}")
        if args.require_regional_info and not any(row['onMap'] for row in named):
            raise ValueError(f"Place search did not mark {place['name']} as covered by the map")
        print(f"PASS place search  {place['id']}  (onMap={any(row['onMap'] for row in named)})")
    for point in fixtures.get('points', []):
        check_point(client, point)


if __name__ == '__main__':
    main()
