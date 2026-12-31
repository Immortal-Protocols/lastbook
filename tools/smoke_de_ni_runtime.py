#!/usr/bin/env python3
"""Exercise Lastbook's map runtime in a disposable copy, never in the supplied library."""
import argparse
import hashlib
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MAP_FILES = ('derived/geo/map.sqlite', 'derived/geo/national.sqlite',
             'derived/geo/places.sqlite', 'derived/geo/addresses/DE-NI.sqlite')


def sha256(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def revision():
    def git(*args):
        return subprocess.check_output(['git', *args], cwd=ROOT, text=True,
                                       encoding='utf-8').strip()
    return {'commit': git('rev-parse', 'HEAD'),
            'tracked_changes': bool(git('status', '--porcelain', '--untracked-files=no'))}


def runtime_checks(root):
    # This function is invoked in a fresh child process with LASTBOOK_DATA set
    # before any runtime imports; the disposable directory contains no user data.
    import server
    from tools.verify_de_ni_addresses import verify_search

    geo = root/'derived'/'geo'
    if server.HERE.resolve() != root:
        raise ValueError('Wrong runtime data directory')
    checked = {}
    for city,lon,lat in [('Hannover',9.7386,52.3759),('Göttingen',9.9356,51.5345)]:
        z = 16
        x = int((lon+180)/360*(2**z))
        y = int((1-math.asinh(math.tan(math.radians(lat)))/math.pi)/2*(2**z))
        tile = json.loads(server.map_tile(z,x,y))
        if not tile.get('layers',{}).get('road'):
            raise ValueError(f'No road tile in {city}')
        results = server.places(city,near=(lat,lon))
        if not any(r['name'].casefold()==city.casefold() for r in results):
            raise ValueError(f'No place result for {city}')
        checked[city] = {'tile_roads':len(tile['layers']['road']),'place_search':True}
    checked['address_search'] = verify_search(geo,{})
    return checked


def smoke(root):
    """Only read the candidate. Child runtime sees copies in an unrelated directory."""
    root = root.resolve()
    manifest = json.loads((root/'build.json').read_text(encoding='utf-8'))
    code = revision()
    inputs = {}
    with tempfile.TemporaryDirectory(prefix='lastbook-de-ni-smoke-') as name:
        isolated = Path(name).resolve()
        for rel in MAP_FILES:
            source = root/rel
            # A staged map must be closed/checkpointed before copying.
            if any(Path(str(source)+suffix).exists() for suffix in ('-wal','-shm','-journal')):
                raise ValueError(f'Close the candidate database before testing: {rel}')
            target = isolated/rel
            target.parent.mkdir(parents=True,exist_ok=True)
            shutil.copyfile(source,target)
            actual = {'bytes':target.stat().st_size,'sha256':sha256(target)}
            if actual != manifest['outputs'].get(rel):
                raise ValueError(f'Candidate database does not match build manifest: {rel}')
            inputs[rel] = actual
        # The only catalogue created belongs to the temporary copy.
        lib = isolated/'library-data'
        lib.mkdir()
        (lib/'catalog.json').write_text('[]\n',encoding='utf-8')
        env = dict(os.environ, LASTBOOK_DATA=str(isolated), PYTHONIOENCODING='utf-8')
        child = (
            'import contextlib,json,sys; from pathlib import Path; '
            'from tools.smoke_de_ni_runtime import runtime_checks\n'
            'with contextlib.redirect_stdout(sys.stderr):\n'
            '    result=runtime_checks(Path(sys.argv[1]))\n'
            'print(json.dumps(result,ensure_ascii=False))'
        )
        result = subprocess.run([sys.executable,'-B','-c',child,str(isolated)],
                                cwd=ROOT,env=env,stdout=subprocess.PIPE,
                                text=True,encoding='utf-8',check=True)
        checks = json.loads(result.stdout)
    # Verify original databases still match the exact inputs tested.
    for rel, expected in inputs.items():
        if sha256(root/rel) != expected['sha256']:
            raise ValueError(f'Original database changed during smoke: {rel}')
    enrichment = manifest.get('enrichment',{})
    street = enrichment.get('official_street_comparison',{})
    sources = {
        'geofabrik_archive':manifest.get('source',{}).get('sha256'),
        'bkg_geopackage':enrichment.get('boundaries_sha256'),
        'alkis_address_archive':enrichment.get('addresses',{}).get('sha256'),
        'alkis_street_archive':street.get('source_accounting',{}).get('sha256'),
        'normalized_street_csv':street.get('sha256'),
        'geonam_archive':enrichment.get('geonam',{}).get('archive_sha256'),
    }
    return {'revision':code,'verified_database_inputs':inputs,
            'source_hashes_from_build_manifest':sources,
            'build_manifest_sha256':sha256(root/'build.json'),
            'library_isolation':'disposable copy; original library never opened',
            'checks':checks}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('candidate',type=Path)
    args = parser.parse_args()
    print(json.dumps(smoke(args.candidate),ensure_ascii=False,indent=2))


if __name__=='__main__':
    main()
