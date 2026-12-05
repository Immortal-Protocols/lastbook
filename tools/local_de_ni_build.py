#!/usr/bin/env python3
"""Build a fresh DE-NI candidate from a local Geofabrik ZIP; never modify installed maps."""
import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SNAPSHOT = '91dcedb746be555161fa3ff63457aac66c75d0afe5c004a8fdc95299563eac21'
BKG = ('https://daten.gdz.bkg.bund.de/produkte/vg/vg250_ebenen_0101/2026/vg250_01-01.utm32s.gpkg.ebenen.zip',
       '6b096eb4862b4eafda9294e425fb5a6d0e7773eb5815a4d4edc78b639ec2728f')
ADDRESS = ('https://data.openaddresses.io/cache/uploads/jeffdefacto/2026-08-04-e51tq/ni_alkis_addresses.csv.zip',
           'ff6aa0babcbe4ed9d5db06137160c44d81e2203f6991bbd37f5cf63f14993e82')


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def checked_zip(path, expected=None):
    actual = digest(path)
    if expected and actual != expected:
        raise ValueError(f'SHA-256 mismatch for {path.name}: {actual}')
    with zipfile.ZipFile(path) as archive:
        bad = archive.testzip()
        if bad:
            raise ValueError(f'ZIP CRC failure: {bad}')
    return actual


def run(args, log, *, check=True):
    env = dict(os.environ, PYTHONIOENCODING='utf-8')
    with log.open('w', encoding='utf-8') as stream:
        with subprocess.Popen([str(x) for x in args], cwd=ROOT, env=env,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              text=True, encoding='utf-8', errors='replace') as child:
            for line in child.stdout:
                stream.write(line)
                stream.flush()
                print(line, end='', flush=True)
            result = child.wait()
    if check and result:
        raise RuntimeError(f'Command failed ({result}); see {log}')
    return result


def reference(path, source, log):
    url, expected = source
    if path.exists():
        checked_zip(path, expected)
        return
    curl = shutil.which('curl')
    if not curl:
        raise RuntimeError(f'curl missing. Download {url} manually to {path}')
    partial = path.with_suffix(path.suffix+'.part')
    run([curl, '--fail','--location','--retry','4','--retry-all-errors',
         '--connect-timeout','30','--max-time','1800','--proto','=https',
         '--proto-redir','=https','--output',partial,url], log)
    checked_zip(partial, expected)
    partial.rename(path)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive', type=Path, help='local Niedersachsen Geofabrik GeoPackage ZIP')
    parser.add_argument('--work', type=Path, default=Path.cwd()/'DE-NI-work')
    args = parser.parse_args()
    archive, work = args.archive.resolve(), args.work.resolve()
    if not re.fullmatch(r'niedersachsen-(?:latest|[0-9]{6})-free\.gpkg\.zip', archive.name):
        parser.error('Use the original Geofabrik ZIP filename')
    output, refs, logs = work/'candidate', work/'references', work/'verification'
    if output.exists():
        raise FileExistsError(f'{output} exists; choose a fresh work directory')
    refs.mkdir(parents=True,exist_ok=True)
    logs.mkdir(parents=True,exist_ok=True)
    if shutil.disk_usage(work).free < 15 * 1024**3:
        raise RuntimeError('At least 15 GiB free disk space is required for this local build')
    actual = checked_zip(archive, SNAPSHOT if '261130' in archive.name else None)
    (logs/'local-source.json').write_text(json.dumps({'name':archive.name,'sha256':actual,
        'bytes':archive.stat().st_size,'matches_previous_snapshot':actual==SNAPSHOT},indent=2)+'\n',encoding='utf-8')
    py = [sys.executable,'-B']
    run(py+['-m','unittest','-v','tools.test_build_region_de_ni','tools.test_de_ni_enrich','tools.test_fetch_de_ni_references'],logs/'regional-tests.log')
    reference(refs/'vg250.zip', BKG, logs/'boundary-download.log')
    reference(refs/'ni_alkis_addresses.csv.zip', ADDRESS, logs/'address-download.log')
    with zipfile.ZipFile(refs/'vg250.zip') as z:
        members=[n for n in z.namelist() if n.lower().endswith('.gpkg')]
        if len(members)!=1:
            raise ValueError('Unexpected BKG archive layout')
        with z.open(members[0]) as src,(refs/'vg250.gpkg').open('wb') as dst:
            shutil.copyfileobj(src,dst)
    run(py+['tools/fetch_de_ni_references.py','streets',refs],logs/'official-streets-fetch.log')
    run(py+['tools/fetch_de_ni_references.py','geonam',refs],logs/'geonam-fetch.log')
    # Fresh output paths; source archives in references can be retained across attempts.
    address_geo=work/'address-check'
    if address_geo.exists():
        raise FileExistsError(f'{address_geo} exists; choose a fresh work directory')
    run(py+['tools/verify_de_ni_addresses.py',refs,address_geo,logs/'address-report.json'],logs/'address-build.log')
    run(py+['tools/de_ni_geonam.py',refs/'Ortsverzeichnis.zip',refs/'geonam-check.sqlite','--acquisition-year','2026'],logs/'geonam-import.log')
    run(py+['tools/build_region_de_ni.py',archive,'--out',output],logs/'real-build.log')
    run(py+['tools/de_ni_enrich.py',output,'--prebuilt-addresses',address_geo/'addresses'/'DE-NI.sqlite',
            '--address-report',logs/'address-report.json','--boundaries',refs/'vg250.gpkg',
            '--streets',refs/'official-streets.csv','--ags-column','AGS','--street-column','street',
            '--geonam',refs/'Ortsverzeichnis.zip'],logs/'enrichment.log')
    for name in ('build.json','map-set.json','enrichment.json','DATA-LICENCES.txt'):
        shutil.copyfile(output/name,logs/name)
    run(py+['tools/smoke_de_ni_runtime.py',output],logs/'runtime.log')
    contributing=(ROOT/'CONTRIBUTING.md').read_text(encoding='utf-8')
    section=contributing.split('\n## Test\n',1)[1].split('\n## ',1)[0]
    block=re.search(r'```\w*\n(.*?)```',section,re.S)
    modules=re.findall(r'\bapp\.tests\.test_\w+',block.group(1)) if block else []
    if not modules:
        raise ValueError('No CONTRIBUTING.md test modules found')
    result=run(py+['-m','unittest',*modules],logs/'upstream-tests.log',check=False)
    (logs/'result.json').write_text(json.dumps({'map_candidate':str(output),'upstream_exit_code':result,
        'regional_tests':'passed','runtime_smoke':'passed','official_comparison':'completed',
        'note':'Candidate is not a Setup pack and does not establish 100% real-world coverage.'},indent=2)+'\n',encoding='utf-8')
    print(f'Candidate: {output}\nReports: {logs}\nUpstream tests exit: {result}')
    return result


if __name__=='__main__':
    sys.exit(main())
