#!/usr/bin/env python3
"""Fetch public official reference archives for the fork's verification run only."""
import argparse
import csv
import hashlib
import io
import json
import re
import shutil
import unicodedata
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

STAC = 'https://alkis.stac.lgln.niedersachsen.de/collections/alkis-strassennamen/items'
ARCGIS = 'https://www.arcgis.com/sharing/rest/'


def get(url):
    if urllib.parse.urlsplit(url).scheme != 'https':
        raise ValueError('Expected HTTPS reference URL')
    response = urllib.request.urlopen(urllib.request.Request(url,headers={'User-Agent':'Lastbook-DE-NI-verification/1.0'}),timeout=120)
    if urllib.parse.urlsplit(response.geturl()).scheme != 'https':
        response.close()
        raise ValueError('Non-HTTPS redirect')
    return response


def json_get(url):
    with get(url) as r:
        return json.load(r)


def download(url, path):
    with get(url) as response, path.open('wb') as out:
        shutil.copyfileobj(response, out, 1 << 20)
        final = response.geturl()
    with path.open('rb') as data:
        checksum = hashlib.file_digest(data,'sha256').hexdigest()
    return {'url': final, 'bytes': path.stat().st_size, 'sha256': checksum}


def read_csv_asset(path):
    if zipfile.is_zipfile(path):
        with zipfile.ZipFile(path) as z:
            csvs = [n for n in z.namelist() if n.lower().endswith('.csv')]
            if len(csvs) != 1:
                raise ValueError('Expected one street CSV, got ' + repr(csvs))
            raw = z.read(csvs[0])
    else:
        raw = path.read_bytes()
    for encoding in ('utf-8-sig','cp1252'):
        try:
            text = raw.decode(encoding)
            break
        except UnicodeDecodeError:
            pass
    else:
        raise ValueError('Unknown official CSV encoding')
    dialect = csv.Sniffer().sniff(text[:16384], delimiters=';,\t')
    reader = csv.DictReader(io.StringIO(text),dialect=dialect)
    rows = list(reader)
    if not rows or not reader.fieldnames:
        raise ValueError('Empty official street CSV')
    return reader.fieldnames, rows, encoding, dialect.delimiter


def field_key(value):
    value = unicodedata.normalize('NFKC',value).casefold().replace('ä','ae').replace('ö','oe').replace('ü','ue')
    return re.sub(r'[^a-z0-9]','',value)


def municipal_key(county, municipality, valid_keys):
    """Resolve the actual LGLN county/municipality fields against known BKG AGS.

    Accept full AGS or district and municipality components, preserving zeros.
    No name-only match or guessed municipality is allowed.
    """
    county, municipality = county.strip(), municipality.strip()
    if not (county.isascii() and municipality.isascii() and county.isdigit() and municipality.isdigit()):
        raise ValueError(f'Invalid county/municipality codes: {county!r}, {municipality!r}')
    matches = set()
    for key in valid_keys:
        if not (key.startswith('03') and len(key)==8):
            continue
        county_matches = county in (key[:5], key[2:5], str(int(key[2:5])))
        municipality_matches = municipality in (key, key[2:], key[-3:], str(int(key[-3:])))
        if county_matches and municipality_matches:
            matches.add(key)
    if len(matches) != 1:
        raise ValueError(f'No unique BKG AGS for LGLN codes {county!r}, {municipality!r}: {sorted(matches)}')
    return matches.pop()


def officially_unassigned(row):
    """Only recognize LGLN's explicitly unassigned pseudo-municipalities.

    A real municipality missing from the boundary data remains a hard error.
    """
    county, municipality = row['lkr_schl'].strip(), row['gem_schl'].strip()
    return (county in {'03399','03499'} and re.fullmatch(county+r'\d{3}',municipality) is not None
            and row['landkreis'].strip() == 'Zugehörigkeit ungeklärt'
            and row['gemeinde'].strip() == 'Zugehörigkeit ungeklärt')


def prepare_streets(folder):
    document = json_get(STAC)
    features = document.get('features', [])
    if not features or any(link.get('rel')=='next' for link in document.get('links',[])):
        raise ValueError('Unexpected paginated or empty STAC street collection; inspect before choosing an asset')
    assets = []
    for item in features:
        for name, asset in item.get('assets',{}).items():
            href = asset.get('href','')
            if urllib.parse.urlsplit(href).path.lower().endswith(('.csv','.zip')):
                assets.append((item.get('id'), name, href))
    print('Official street STAC assets:', assets)
    if len(assets) != 1:
        raise ValueError('Expected one official statewide CSV/ZIP asset')
    item, asset, url = assets[0]
    meta = download(url,folder/'official-streets.raw')
    meta.update({'stac_item':item, 'asset':asset, 'licence':'CC BY 4.0','attribution':'LGLN (2026)'})
    (folder/'street-source.json').write_text(json.dumps(meta,indent=2,ensure_ascii=False),encoding='utf-8')
    fields, rows, encoding, delimiter = read_csv_asset(folder/'official-streets.raw')
    print('Official CSV header:', fields, 'encoding:',encoding,'delimiter:',repr(delimiter))
    required = {'landkreis','lkr_schl','gemeinde','gem_schl','lagebez','lagebez_schl'}
    if not required <= set(fields):
        raise ValueError(f'Official CSV schema changed: {fields}')
    # Use the already downloaded BKG register as independent validation.
    from de_ni_enrich import Boundaries
    boundaries = Boundaries(folder/'vg250.gpkg')
    cache, unresolved, resolved, unassigned = {}, {}, [], []
    for row in rows:
        if officially_unassigned(row):
            unassigned.append({field: row[field] for field in sorted(required)})
            continue
        key = (row['lkr_schl'].strip(),row['gem_schl'].strip())
        if key not in cache:
            try:
                cache[key] = municipal_key(*key,boundaries.keys)
            except ValueError as exc:
                cache[key] = None
                unresolved[key] = {'county':row['landkreis'],'municipality':row['gemeinde'],'reason':str(exc),'rows':0}
        if cache[key] is None:
            unresolved[key]['rows'] += 1
        elif row['lagebez'].strip():
            resolved.append((cache[key],row['lagebez'].strip()))
        else:
            raise ValueError(f'Empty LGLN street name for {key}')
    meta.update({'source_rows':len(rows),'resolved_rows':len(resolved),
                 'officially_unassigned_rows':unassigned,
                 'unresolved_municipalities':[dict(v,codes=list(k)) for k,v in sorted(unresolved.items())]})
    (folder/'street-source.json').write_text(json.dumps(meta,indent=2,ensure_ascii=False),encoding='utf-8')
    print('Official street resolution:',len(resolved),'of',len(rows),'rows;',len(unassigned),'officially unassigned rows;',len(unresolved),'unresolved municipality keys')
    if unresolved:
        print('Unresolved municipal keys:',list(unresolved.items())[:20])
        raise ValueError('Unresolved LGLN municipality codes; no incomplete comparison published')
    if len(resolved)+len(unassigned)!=len(rows):
        raise ValueError('Street source accounting mismatch')
    with (folder/'official-streets.csv').open('w',encoding='utf-8',newline='') as out:
        writer=csv.writer(out,delimiter=';')
        writer.writerow(['AGS','street'])
        writer.writerows(resolved)
    print('Prepared official street records:',len(resolved))


def prepare_geonam(folder):
    # The official LGLN product page links to this ArcGIS Hub document by title.
    query = urllib.parse.urlencode({'q':'title:"Ortsverzeichnis Niedersachsen"','f':'json','num':100})
    result = json_get(ARCGIS+'search?'+query)
    matches = [r for r in result.get('results',[]) if r.get('title','').strip().casefold()=='ortsverzeichnis niedersachsen'
               and 'lgln' in r.get('owner','').casefold()]
    print('Official GeoNam candidates:',[(r['id'],r.get('title'),r.get('owner'),r.get('type')) for r in matches])
    if len(matches)!=1:
        raise ValueError('Cannot identify the official LGLN GeoNam item unambiguously')
    item=matches[0]
    details=json_get(ARCGIS+'content/items/'+item['id']+'?f=json')
    target=details.get('url') or item.get('url')
    if details.get('type')!='Document Link' or not target:
        raise ValueError('Expected official ArcGIS document link with a URL')
    print('Official GeoNam document URL:',target)
    meta=download(target,folder/'Ortsverzeichnis.zip')
    with zipfile.ZipFile(folder/'Ortsverzeichnis.zip') as archive:
        if archive.namelist().count('GeoNam.txt')!=1 or archive.testzip() is not None:
            raise ValueError('Unexpected GeoNam archive')
    meta.update({'item':item['id'],'owner':item['owner'],'licence':'CC BY 4.0','attribution':'LGLN (2026)'})
    (folder/'geonam-source.json').write_text(json.dumps(meta,indent=2,ensure_ascii=False),encoding='utf-8')
    print('GeoNam source verified:',meta)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('kind',choices=('streets','geonam'))
    parser.add_argument('folder',type=Path)
    args=parser.parse_args()
    args.folder.mkdir(parents=True,exist_ok=True)
    {'streets':prepare_streets,'geonam':prepare_geonam}[args.kind](args.folder)


if __name__=='__main__':
    main()
