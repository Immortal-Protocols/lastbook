"""Replay mapped assembly points into a fresh copy of the Germany preview."""

import argparse
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import tempfile

from apply_coastline import NATIONAL, copy_pack, read_json, write_json
from build_region_pilot import BUILDER_SHA256, file_sha256, load_builder, resource_classes, verify_sha256
from replay_subset import write_replay_subset


CLASS = 'assembly_point'
KIND = 'assembly point'
PLACES = 'derived/geo/places.sqlite'


def collect(geometry, pbf, receipt, scratch):
    boundary_id = receipt.get('boundary', {}).get('relation')
    subset = scratch / 'assembly.osm.pbf'
    filters = geometry.osmium.filter.TagFilter(
        ('emergency', CLASS), ('boundary', 'administrative'),
    )
    write_replay_subset(pbf, subset, lambda tags: tags.get('emergency') == CLASS,
                        boundary_id, prefilter=filters)

    class AssemblyRegion(geometry.Region):
        def add(self, *args, **kwargs):
            pass

        def way(self, way):
            pass

        def node(self, node):
            if geometry.poi_class(node.tags) == CLASS:
                super().node(node)

        def area(self, area):
            if geometry.poi_class(area.tags) == CLASS or (
                    not area.from_way() and area.orig_id() == boundary_id):
                super().area(area)

    region = AssemblyRegion(receipt['bbox'], receipt['label_names'], boundary_id)
    region.apply_file(str(subset), locations=True, idx='flex_mem')
    if boundary_id and not region.boundary_rings:
        raise ValueError(f'Could not assemble map boundary {boundary_id}')
    boundary = geometry.Boundary(region.boundary_rings) if boundary_id else None
    points = [(cls, label, lon, lat) for cls, label, _, lon, lat
              in geometry.unique_pois(region.pois)]
    if not points or any(cls != CLASS for cls, *_ in points):
        raise ValueError('Replay must produce assembly points only')
    geometry.write_places(scratch, region, receipt['name'], boundary)
    with closing(sqlite3.connect((scratch / 'places.sqlite').as_uri() + '?mode=ro', uri=True)) as db:
        places = db.execute(
            'SELECT name,kind,detail,lat,lon,rank,source FROM place WHERE kind=? ORDER BY id',
            (KIND,),
        ).fetchall()
    if len(places) != sum(bool(label) for _, label, _, _ in points):
        raise ValueError('Every named assembly point should have one place row')
    return points, places, len(region.pois)


def insert(target, points, places):
    with closing(sqlite3.connect(target / NATIONAL)) as db, db:
        if db.execute('SELECT 1 FROM poi WHERE cls=? LIMIT 1', (CLASS,)).fetchone():
            raise ValueError('Map already contains assembly points')
        db.executemany('INSERT INTO poi(cls,name,lon,lat) VALUES (?,?,?,?)', points)
        if db.execute('PRAGMA quick_check(poi)').fetchall() != [('ok',)]:
            raise ValueError('Assembly pin table failed SQLite checks')
    with closing(sqlite3.connect(target / PLACES)) as db, db:
        if db.execute('SELECT 1 FROM place WHERE kind=? LIMIT 1', (KIND,)).fetchone():
            raise ValueError('Map already contains assembly place rows')
        for row in places:
            cursor = db.execute(
                'INSERT INTO place(name,kind,detail,lat,lon,rank,source) VALUES (?,?,?,?,?,?,?)',
                row,
            )
            db.execute('INSERT INTO place_fts(rowid,name,detail) VALUES (?,?,?)',
                       (cursor.lastrowid, row[0], row[2]))
        db.execute("INSERT INTO place_fts(place_fts,rank) VALUES('integrity-check',1)")


def run(map_dir, pbf, builder, out):
    receipt_path = map_dir.with_name(map_dir.name + '.build.json')
    receipt = read_json(receipt_path)
    if receipt['geometry_builder']['sha256'] != BUILDER_SHA256 or receipt['help_points'].get(CLASS):
        raise ValueError('Expected a pinned #80 map without an assembly-point class')
    verify_sha256(pbf, file_sha256(pbf), receipt['source']['sha256'])
    geometry = load_builder(builder, BUILDER_SHA256)
    manifest = read_json(map_dir / 'map-set.json')
    name = geometry.region_id(manifest['name'])
    if name != receipt['id']:
        raise ValueError('Map name and receipt ID disagree')
    if os.path.lexists(out) or out.resolve().is_relative_to(map_dir.resolve()):
        raise ValueError('--out must be fresh and outside the source map folder')
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.lastbook-assembly-', dir=out.parent) as temp:
        scratch = Path(temp)
        points, places, candidates = collect(geometry, pbf, receipt, scratch)
        staged = scratch / 'output'
        target = staged / name
        copy_pack(map_dir, target, manifest, receipt, geometry)
        insert(target, points, places)
        outside = sum(row[2].rsplit(' · ', 1)[-1] == 'OpenStreetMap' for row in places)
        receipt['assembly_points'] = {
            'candidate_callbacks': candidates,
            'stored': len(points),
            'place_rows': len(places),
            'place_rows_outside': outside,
            'source_receipt_sha256': file_sha256(receipt_path),
            'classifier_sha256': file_sha256(Path(resource_classes.__file__)),
        }
        receipt['help_points'][CLASS] = len(points)
        receipt['help_points_total'] += len(points)
        receipt['place_finder_rows'] += len(places)
        if 'boundary' in receipt:
            receipt['boundary']['place_finder_rows_inside'] += len(places) - outside
            receipt['boundary']['place_finder_rows_outside'] += outside
        for payload in (NATIONAL, PLACES):
            path = target / payload
            manifest['files'][payload] = size = path.stat().st_size
            receipt['files'][payload] = {'bytes': size, 'sha256': file_sha256(path)}
        manifest['bytes'] = sum(manifest['files'].values())
        write_json(target / 'map-set.json', manifest)
        write_json(staged / f'{name}.build.json', receipt)
        if os.path.lexists(out):
            raise FileExistsError(f'{out} appeared during replay')
        staged.rename(out)
    return receipt['assembly_points']


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('map_dir', type=Path)
    parser.add_argument('pbf', type=Path, help='same dated extract as the base map')
    parser.add_argument('--builder', type=Path, required=True, help='pinned Lastbook #80 builder')
    parser.add_argument('--out', type=Path, required=True, help='fresh output container')
    args = parser.parse_args()
    try:
        print(json.dumps(run(args.map_dir.resolve(), args.pbf, args.builder, args.out), indent=2))
    except (OSError, ValueError, KeyError, sqlite3.Error) as error:
        parser.exit(1, f'{parser.prog}: {error}\n')


if __name__ == '__main__':
    main()
