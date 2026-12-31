#!/usr/bin/env python3
"""Check the real ALKIS-derived address index independently of the OSM map."""
import json
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from tools import de_ni_enrich as e
from engine import address_search


# City-centre rectangles are smoke-test areas, not district boundaries.
AREAS = {'Hannover': (9.65, 52.32, 9.85, 52.45),
         'Göttingen': (9.87, 51.49, 10.02, 51.58)}


def verify_search(geo, report, report_path=None):
    """Select real geographic samples, preserving the actual source city label."""
    output = geo/'addresses'/'DE-NI.sqlite'
    report['runtime_search'] = {}
    with closing(sqlite3.connect(output.resolve().as_uri()+'?mode=ro', uri=True)) as db:
        for city, (west,south,east,north) in AREAS.items():
            where = 'lon BETWEEN ? AND ? AND lat BETWEEN ? AND ?'
            box = (west,east,south,north)
            groups = db.execute('SELECT city,count(*) FROM addr WHERE '+where+' GROUP BY city ORDER BY count(*) DESC,city',box).fetchall()
            record = {'addresses_in_box':sum(n for _,n in groups),
                      'source_city_counts':dict(groups),'samples_passed':0,'samples_tested':0}
            report['runtime_search'][city] = record
            # One address per normalized street; deterministic sample without printing house numbers.
            rows = db.execute('''SELECT num,street,city,lat,lon FROM (
                SELECT num,street,city,lat,lon,norm,
                  row_number() OVER (PARTITION BY norm ORDER BY num,city,lat,lon) AS rn
                FROM addr WHERE '''+where+''' AND street NOT GLOB '*[0-9]*'
                AND city NOT GLOB '*[0-9]*' AND length(city)>1)
                WHERE rn=1 ORDER BY norm LIMIT 12''',box).fetchall()
            record['samples_tested'] = len(rows)
            for num,street,town,lat,lon in rows:
                results=address_search.find_addresses(f'{street} {num}, {town}',geo,near=(lat,lon))
                if any(abs(h['lat']-lat)<1e-6 and abs(h['lon']-lon)<1e-6 for h in results):
                    record['samples_passed'] += 1
            if report_path:
                e.write_json(report_path,report)
            print(city, json.dumps(record,ensure_ascii=False), flush=True)
            if len(rows)<3 or record['samples_passed']!=len(rows):
                raise ValueError(f'Address search smoke test failed for {city}')
    return report['runtime_search']


def main():
    references, geo, report_path = map(Path,sys.argv[1:])
    boundaries=e.Boundaries(references/'vg250.gpkg')
    output=geo/'addresses'/'DE-NI.sqlite'
    report=e.build_addresses(references/'ni_alkis_addresses.csv.zip',output,boundaries.district)
    report['database_sha256']=e.digest(output)
    counts=report['counts']
    if counts['source_rows'] != sum(counts.get(k,0) for k in ('indexed','exact_duplicates','unsupported_or_missing_fields','invalid_or_outside_box')):
        raise ValueError('Unaccounted source addresses')
    # Persist counts even if a subsequent runtime smoke check fails.
    e.write_json(report_path,report)
    print(json.dumps(report,ensure_ascii=False,indent=2),flush=True)
    verify_search(geo,report,report_path)
    e.write_json(report_path,report)
    print(json.dumps(report,ensure_ascii=False,indent=2))


if __name__=='__main__':
    main()
