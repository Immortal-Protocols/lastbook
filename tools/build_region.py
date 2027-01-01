#!/usr/bin/env python3
"""Build one UK region's whole map set into a folder, by running this repository's OpenStreetMap builders in order.

  python3 tools/build_region.py --src WORK/src --out WORK/regions GB-LON GB-SE

WORK/src holds what the builders read (nothing is downloaded here):
  england.gpkg       Geofabrik england-latest-free.gpkg.zip, unzipped (OpenStreetMap, ODbL)
  england.osm.pbf    Geofabrik england-latest.osm.pbf
  dem/               Copernicus GLO-30 cells for the region (see tools/build_terrain.py)
Each region goes to WORK/regions/<CODE>/ laid out like a library: derived/geo/*.sqlite,
derived/geo/addresses/<CODE>.sqlite, library-data/geography/resources/atlas.sqlite and map-set.json. Nothing here touches a
real library; copy those folders into one yourself (one map set at a time). The box for each code is `bbox.padded_0_15` in
docs/regions-uk-proposed.json. Per region: map, empty map.sqlite, addresses, terrain, water, dams, orchards, atlas, building
heights, place finder. Aerial photos are not built (there is no UK source). Needs pyosmium, numpy, Pillow, tifffile and
imagecodecs on the build machine only.

A rebuild replaces a region or changes nothing:
  - Every run builds in WORK/regions/<CODE>.building.<pid>, its own folder, and the finished folder is moved over
    WORK/regions/<CODE> in one rename. A step that fails stops the run, prints its error and leaves the earlier build and its
    map-set.json exactly as they were, because nothing has been moved yet.
  - A run takes WORK/regions/<CODE>.lock for the whole build. A second run for the same region stops before it builds
    anything and says so, rather than deleting the first run's work. It does not wait: a region takes minutes.
  - A run killed between the two renames of that swap leaves the earlier build in WORK/regions/<CODE>.replaced.<pid> and no
    WORK/regions/<CODE>. The next run for that region puts it back before it starts (recover()), so kill -9 costs the build
    that did not finish and nothing else.
  - Files in WORK/regions/<CODE> that this tool does not write are carried across the swap, as before.
"""
import argparse, json, os, shutil, sqlite3, subprocess, sys, time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
CREDIT = ('Map data via Geofabrik (ODbL). Contains modified Copernicus DEM data, © DLR e.V. 2010-2014 and © Airbus Defence and Space '
          'GmbH 2014-2018, provided under COPERNICUS by the European Union and ESA')
SRC_GPKG = 'OpenStreetMap contributors, via Geofabrik england-latest-free.gpkg.zip (ODbL 1.0)'
SRC_PBF = 'OpenStreetMap contributors (ODbL), via Geofabrik england-latest.osm.pbf'
MAP_SET_FILES = ['derived/geo/national-status.json', 'derived/geo/map.sqlite', 'derived/geo/national.sqlite', 'derived/geo/terrain.sqlite',
                 'derived/geo/water.sqlite', 'derived/geo/crops.sqlite', 'library-data/geography/resources/atlas.sqlite',
                 'derived/geo/buildings.sqlite', 'derived/geo/places.sqlite']     # what map-set.json lists, and what a finished build replaces
JOURNALS = ('-wal', '-shm', '-journal')       # never carried across a rebuild: they belong to the database they were written for
NAMES = {'GB-NE': 'North East England', 'GB-NW': 'North West England', 'GB-YH': 'Yorkshire and The Humber', 'GB-EM': 'East Midlands',
         'GB-WM': 'West Midlands', 'GB-EE': 'East of England', 'GB-LON': 'London', 'GB-SE': 'South East England',
         'GB-SW': 'South West England'}


def run(label, args, env=None):
    t0 = time.time()
    r = subprocess.run([sys.executable, '-B', *map(str, args)], cwd=REPO, env=dict(os.environ, **(env or {})), capture_output=True, text=True)
    tail = (r.stdout.strip().splitlines() or [''])[-1]
    print(f'  {label}: {"ok" if r.returncode == 0 else "FAILED"} in {time.time() - t0:.0f}s: {tail}', flush=True)
    if r.returncode:
        print(r.stderr[-1500:], flush=True)
        raise SystemExit(f'{label} failed')


def lock_for(regions, code):
    """Take this region's lock for the whole run, or stop before anything is built.

    Non-blocking on purpose: a region takes minutes, so a second run should say why it stopped rather than look hung. The
    file is left in place (a lock file removed while another process holds it is a race); the lock itself is released when
    the process exits or the descriptor is closed."""
    try:
        import fcntl                             # POSIX: the build machine this tool runs on, as packaging/state_maps.py
    except ImportError:
        raise SystemExit('region builds need a POSIX build machine (fcntl is unavailable here)')
    regions.mkdir(parents=True, exist_ok=True)
    path = regions / f'{code}.lock'
    fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o644)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        os.close(fd)
        raise SystemExit(f'{code} is already being built by another run (it holds {path}); nothing was changed here')
    os.truncate(fd, 0)
    os.write(fd, f'{os.getpid()}\n'.encode())
    return fd


def staging(regions, code):
    """Where this run builds. Its own folder per process, so two runs can never build into or clear the same one."""
    return regions / f'{code}.building.{os.getpid()}'


def complete(path):
    """A verified generation: map-set.json parses, and every file it declares is there at the size it declares.

    A folder can hold a readable map-set.json and still be missing one file - something removed it, or a copy was
    interrupted - so the manifest alone is not enough to call a generation whole."""
    try:
        files = json.loads((path / 'map-set.json').read_text(encoding='utf-8'))['files']
        if not isinstance(files, dict):
            return False
    except (OSError, ValueError, KeyError, TypeError):
        return False
    for name, size in files.items():
        try:
            if not (path / name).is_file() or (path / name).stat().st_size != size:
                return False
        except OSError:
            return False
    return True


def recover(regions, code):
    """Put back a verified build after a run was killed, and clear leftovers only when a verified generation is in place.

    Called with this region's lock held, so no other run can be mid-swap while this looks. A run killed between the two
    renames leaves <code>.replaced.<pid> and no <code>; that folder is restored if, and only if, it verifies. Anything
    this cannot verify is left exactly where it is: deleting the only intact generation is worse than stopping."""
    final = regions / code
    waiting = sorted(regions.glob(f'{code}.replaced.*'))
    verified = [p for p in waiting if complete(p)]
    if final.exists() and complete(final):
        for p in waiting:                     # the live generation verifies, so a finished or killed leftover can go
            shutil.rmtree(p, ignore_errors=True)
    elif waiting:
        if len(verified) > 1:
            raise SystemExit(f'{code}: {len(verified)} waiting builds verify complete '
                             f'({", ".join(p.name for p in verified)}) and nothing says which is current. Nothing was moved '
                             f'or deleted: keep the one you want as {code}, delete the others, then run again')
        if not verified:
            raise SystemExit(f'{code}: no generation verifies: {final.name} is not complete and neither is any waiting '
                             f'build ({", ".join(p.name for p in waiting)}). Nothing was moved or deleted. Check those '
                             f'folders and keep the one that is whole as {code}, then run again')
        good = verified[0]
        if final.exists():
            # Not a complete generation: keep the remains rather than deleting them, then restore the verified build.
            aside = regions / f'{code}.partial.{os.getpid()}'
            shutil.rmtree(aside, ignore_errors=True)
            os.replace(final, aside)
            print(f'{code}: {final.name} is not a complete generation; kept as {aside.name}', flush=True)
        os.replace(good, final)
        print(f'{code}: put back the verified build from {good.name}', flush=True)
        for p in waiting:
            if p != good:
                shutil.rmtree(p, ignore_errors=True)
    for stale in sorted(regions.glob(f'{code}.building.*')):
        shutil.rmtree(stale, ignore_errors=True)


def terrain_tiles(path):
    """Tiles written into a terrain database, or None when the file cannot be read as one."""
    try:
        db = sqlite3.connect(f'file:{path}?mode=ro', uri=True)
        try:
            return db.execute('SELECT count(*) FROM tile').fetchone()[0]
        finally:
            db.close()
    except sqlite3.Error:
        return None


def owned(code):
    """The files this tool writes for a region, so a journal is told apart from a note that merely ends in "-journal"."""
    return set(MAP_SET_FILES) | {f'derived/geo/addresses/{code}.sqlite', 'map-set.json'}


def uncarriable(path):
    """Entries in an existing region that a whole-folder swap cannot carry across: a symlink, or a directory with nothing in
    it. A symlink would be copied as whatever it points at, and an empty directory would simply not appear in the new
    build, so both are refused rather than silently lost."""
    out = []
    for p in sorted(path.rglob('*')):
        if p.is_symlink():
            out.append(p.relative_to(path))
        elif p.is_dir() and not any(p.iterdir()):
            out.append(p.relative_to(path))
    return out


def carry(source, target, code):
    """Copy files this tool does not write from an existing build into the new one, before anything is promoted.

    Copied, not moved, so the earlier build stays whole until the swap: an interruption here leaves every preserved file
    where it was. Done before promotion on purpose. Moving them afterwards leaves a window in which a file exists only in
    the backup, and the next run's recover() would delete that backup once the new folder is in place.

    An old database's journal is not carried, because it belongs to the file it was written for. That exclusion is keyed
    on the databases this tool replaces, so a person's own file called ``field-journal`` is kept."""
    mine = owned(code)
    for path in sorted(source.rglob('*')):
        rel = path.relative_to(source)
        if path.is_dir() or (target / rel).exists():
            continue                          # a directory, or a file the new build wrote
        for tail in JOURNALS:
            if str(rel).endswith(tail) and str(rel)[: -len(tail)] in mine:
                break                         # the journal of a database this run replaced
        else:
            (target / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, target / rel)


def publish(work, final, code):
    """Move a finished build over the region's folder as one step: the whole folder is replaced, or nothing changes.

    Files the region's folder holds that this tool does not write are copied into the new build first, so the swap is
    the last thing that happens and no preserved file is ever left only in the backup. The earlier build is renamed
    aside and moved back if the second rename fails, so a failure cannot leave a region holding some new files and an
    old map-set.json."""
    if final.exists():
        carry(final, work, code)
    previous = final.parent / f'{final.name}.replaced.{os.getpid()}'
    if final.exists():
        os.replace(final, previous)
    try:
        os.replace(work, final)
    except OSError:
        if previous.exists() and not final.exists():
            os.replace(previous, final)
        raise
    shutil.rmtree(previous, ignore_errors=True)      # safe: every preserved file is in the new build already


def build(code, src, regions, as_of_iso, as_of_text, workers):
    gpkg, pbf, dem = src / 'england.gpkg', src / 'england.osm.pbf', src / 'dem'
    boxes = {r['code']: r['bbox']['padded_0_15'] for r in json.loads((REPO / 'docs/regions-uk-proposed.json').read_text(encoding='utf-8'))['regions']}
    bbox = ','.join(str(v) for v in boxes[code])      # --bbox=... keeps a negative west value from reading as a flag
    final = regions / code
    if final.exists():
        bad = uncarriable(final)
        if bad:
            raise SystemExit(f'{code}: the region holds {len(bad)} entr{"y" if len(bad) == 1 else "ies"} a folder swap '
                             f'cannot carry across ({", ".join(str(b) for b in bad[:5])}), so nothing was changed. Move or '
                             f'delete them, then run again')
    out = staging(regions, code)                  # its own folder, and moved over `final` only when every step has worked
    shutil.rmtree(out, ignore_errors=True)
    geo = out / 'derived/geo'
    (geo / 'addresses').mkdir(parents=True, exist_ok=True)
    (out / 'library-data/geography/resources').mkdir(parents=True, exist_ok=True)
    print(f'{code} {bbox}', flush=True)
    t0 = time.time()
    try:
        run('map', ['tools/build_map.py', gpkg, geo / 'national.sqlite', f'--bbox={bbox}', '--source', SRC_GPKG, '--as-of', as_of_iso])
        # street tiles need an (empty) map.sqlite beside national.sqlite, and the app reads national-status.json
        db = sqlite3.connect(geo / 'map.sqlite')
        db.executescript('''CREATE TABLE IF NOT EXISTS feat(id INTEGER PRIMARY KEY, layer TEXT, cls TEXT, name TEXT, minz INTEGER, geom BLOB);
      CREATE VIRTUAL TABLE IF NOT EXISTS feat_idx USING rtree(id, minx, maxx, miny, maxy, minz, maxz);
      CREATE TABLE IF NOT EXISTS poi(id INTEGER PRIMARY KEY, cls TEXT, name TEXT, lon REAL, lat REAL);
      CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT);''')
        db.commit(); db.close()
        (geo / 'national-status.json').write_text('{"state":"complete"}', encoding='utf-8')
        run('addresses', ['tools/build_addresses_osm.py', pbf, geo / f'addresses/{code}.sqlite', f'--bbox={bbox}', '--source', SRC_PBF])
        run('terrain', ['tools/build_terrain.py', f'--bbox={bbox}', '--workers', workers],
            {'LASTBOOK_TERRAIN_SRC': str(dem), 'LASTBOOK_TERRAIN_OUT': str(geo / 'terrain.sqlite'),
             'LASTBOOK_TERRAIN_SOURCE': 'Copernicus DEM GLO-30 (DSM), 2021 release'})
        # The terrain builder exits 0 when it finds no cell for the box, which would ship a region with no relief,
        # contours, spot heights or 3D and nothing to say so. A measured build did exactly that: the DEM folders are
        # named by the cell's TOP latitude (n52w1 holds 51-52 N), which is not how Copernicus names its own files.
        tiles = terrain_tiles(geo / 'terrain.sqlite')
        if not tiles:
            why = 'database is missing or unreadable' if tiles is None else 'wrote no tiles'
            raise SystemExit(f'{code}: terrain {why}, so relief, contours, spot heights and the 3D view would be missing '
                             f'from this region. Check the DEM cells in {dem}: each folder is named by its top latitude and '
                             f'left longitude (n52w1 holds 51-52 N, 1-0 W), which is one degree higher than the Copernicus '
                             f'file it usually holds')
        env = {'LASTBOOK_GEO': str(geo), 'LASTBOOK_UNITS': 'metric'}
        run('water', ['tools/build_water.py', 'osm'], env)
        run('dams', ['tools/build_water.py', 'dams-osm', pbf, bbox], env)
        run('crops', ['tools/build_crops_osm.py', gpkg, geo / 'crops.sqlite', f'--bbox={bbox}', '--source', SRC_GPKG])
        run('atlas', ['tools/build_atlas_osm.py', pbf, out / 'library-data/geography/resources/atlas.sqlite', f'--bbox={bbox}', '--source', SRC_PBF])
        run('heights', ['tools/build_osm_heights.py', pbf],
            {'BUILDINGS_OUT': str(geo / 'buildings.sqlite'), 'LASTBOOK_BBOX': bbox, 'LASTBOOK_BUILDINGS_SOURCE': SRC_PBF})
        run('places', ['tools/build_places_osm.py', geo / 'national.sqlite', geo / f'addresses/{code}.sqlite', geo / 'places.sqlite',
                       '--area', NAMES[code]])
        size = {f: (out / f).stat().st_size for f in MAP_SET_FILES}
        (out / 'map-set.json').write_text(json.dumps({'name': code, 'files': size, 'bytes': sum(size.values()), 'seconds': round(time.time() - t0),
                                                     'units': 'metric', 'country': 'GB', 'credit': CREDIT, 'as_of': as_of_text}, indent=1),
                                          encoding='utf-8')
        publish(out, final, code)
    except BaseException:
        shutil.rmtree(out, ignore_errors=True)    # this run's own folder only; the earlier build was never touched
        raise
    print(f'{code} done in {time.time() - t0:.0f}s, {sum(size.values()) / 1e9:.2f} GB', flush=True)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('codes', nargs='+', help=f'region codes: {", ".join(sorted(NAMES))}')
    ap.add_argument('--src', required=True, type=Path, help='folder with england.gpkg, england.osm.pbf and dem/')
    ap.add_argument('--out', required=True, type=Path, help='folder that gets one subfolder per region')
    ap.add_argument('--as-of', required=True, help='when the OpenStreetMap extract was cut, as 2026-11-17T02:05:48Z (the file header has it)')
    ap.add_argument('--workers', default='8', help='terrain worker processes')
    a = ap.parse_args()
    for c in a.codes:
        if c not in NAMES:
            sys.exit(f'unknown region code {c}; one of {", ".join(sorted(NAMES))}')
    text = time.strftime('%d %b %Y', time.strptime(a.as_of[:10], '%Y-%m-%d')).lstrip('0')
    for c in a.codes:
        fd = lock_for(a.out, c)
        try:
            recover(a.out, c)
            build(c, a.src, a.out, a.as_of, text, a.workers)
        finally:
            os.close(fd)                          # releases the lock


if __name__ == '__main__':
    main()
