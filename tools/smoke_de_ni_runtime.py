#!/usr/bin/env python3
"""Read the actual built map through the unchanged Lastbook runtime functions."""
import json
import math
import os
import sqlite3
import sys
from contextlib import closing
from pathlib import Path


def main():
    root=Path(sys.argv[1]).resolve()
    lib=root/'library-data'
    lib.mkdir(exist_ok=True)
    (lib/'catalog.json').write_text('[]\n',encoding='utf-8')
    os.environ['LASTBOOK_DATA']=str(root)
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
    import server
    from tools.verify_de_ni_addresses import verify_search
    geo=root/'derived'/'geo'
    assert server.HERE.resolve()==root, 'Wrong runtime data directory'
    checked={}
    for city,lon,lat in [('Hannover',9.7386,52.3759),('Göttingen',9.9356,51.5345)]:
        z=16
        x=int((lon+180)/360*(2**z))
        y=int((1-math.asinh(math.tan(math.radians(lat)))/math.pi)/2*(2**z))
        tile=json.loads(server.map_tile(z,x,y))
        assert tile.get('layers',{}).get('road'), f'No road tile in {city}'
        results=server.places(city,near=(lat,lon))
        assert any(r['name'].casefold()==city.casefold() for r in results), f'No place result for {city}'
        checked[city]={'tile_roads':len(tile['layers']['road']),'place_search':True}
    dbpath=geo/'addresses'/'DE-NI.sqlite'
    if not dbpath.exists():
        raise ValueError('Address index is missing')
    checked['address_search'] = verify_search(geo,{})
    # No actual house address is printed in the verification report.
    print(json.dumps(checked,ensure_ascii=False,indent=2))


if __name__=='__main__':
    main()
