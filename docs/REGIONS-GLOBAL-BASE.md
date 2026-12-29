# A shared base for detailed maps outside the US

**This shared spec is planning-only, and all per-country and per-source checks are provisional.**
Before building any country map, acquire inputs explicitly, verify each source’s release and licence,
retain exact dated snapshots (URL, cutoff/edition, byte count, SHA-256 and required notices), and run
every actual build and search offline. No code reads
[regions-global-overrides-proposed.json](regions-global-overrides-proposed.json). Nothing here ships or
changes the app, engine, builders or publication list.

For [#31](https://github.com/Immortal-Protocols/lastbook/issues/31#issuecomment-8169019607), use one
answer to the questions in [MAPS.md](MAPS.md) wherever the inputs and the way of building a map are the same.
Start with one country polygon, an offline place finder and help points. Measure the result before splitting
a large map. A different extract or search test fits in a row. A new national register needs its own
source and licence review.

Of **136** countries screened outside the existing plans, **96** had at least one extra check, **20** had
none identified and **20** have local sources worth investigating separately. The first two groups make up
the **116** rows in `country_overrides`. The last group keeps its checks in `separated_local_candidates`.
For example, Malaysia still needs a clip even if its postcode directory is never used.

## Shared global base, layer by layer

The **28 December 2026** screen compared catalogues, extract outlines and tile lists; all per-country
and per-source results remain provisional. The JSON gives the URLs and SHA-256 values of the main index
responses. Those date the screening evidence only. Before building, acquire each input explicitly and
retain the exact dated snapshot with its URL, edition or data cutoff, download date, byte count,
SHA-256, terms, credit and changes. Keep every build and search offline, make the notices readable
offline and keep them with copies.

### Roads, buildings, 2D water, help points and places

Use OpenStreetMap via [Geofabrik’s v1 index](https://download.geofabrik.de/index-v1.json). The
[companion index](https://download.geofabrik.de/index-v1-nogeom.json) agreed on all 554 entries.
[Extracts rotate daily](https://download.geofabrik.de/technical.html). Resolve the row’s `extract` in the
index and keep the dated PBF and its cutoff. A `-latest.osm.pbf` URL can give different bytes tomorrow
and older snapshots disappear.

Use roads, building outlines, waterways and water areas where mapped. Check actual tags and missing
features in town and in the countryside. [The regional place builder](../tools/build_places_region.py)
already writes `places.sqlite` and the `poi` table in `national.sqlite`. Count places and points of
interest by class after clipping. Test a known pharmacy and a known drinking-water point. A tap marked
`drinking_water=no` must stay out of drinking-water results. Report gaps in dams, heights, street
addresses and emergency facilities separately.

Show **[© OpenStreetMap contributors](https://www.openstreetmap.org/copyright)** on the map.
Name and link the [Open Database Licence 1.0](https://opendatacommons.org/licenses/odbl/1-0/) with the
data, retain notices and offer a publicly used derivative database or the qualifying changes under the
ODbL (§§4.2–4.6). See the [OSMF attribution guidance](https://osmfoundation.org/wiki/Licence/Attribution_Guidelines).

### Terrain (`terrain.sqlite`)

Use [Copernicus DEM GLO-30](https://dataspace.copernicus.eu/explore-data/data-collections/copernicus-contributing-missions/collections-description/COP-DEM),
a surface model at about 30 m. In forest a contour can follow the canopy. Prefer one **2023_1** DGED
release throughout the region, with WGS 84 positions and heights in metres relative to EGM2008
(EPSG:3855).

The [AWS 2021 mirror](https://registry.opendata.aws/copernicus-dem/) lists
[26,450 GLO-30 cells](https://copernicus-dem-30m.s3.amazonaws.com/tileList.txt) and
[26,475 GLO-90 cells](https://copernicus-dem-90m.s3.amazonaws.com/tileList.txt). **25 distinct 1° land cells**
in the second list are missing from the first. The JSON names each cell by its southwest corner.
A cell at a border counts once for each country it touches, so the rows cannot be added.

| Country | Missing / intersecting GLO-90 cells |
|---|---:|
| `AM` | 10/10 |
| `AZ` | 22/23 |
| `GE` | 4/18 |
| `IR` | 8/198 |
| `RU` | 3/3496 |
| `TR` | 4/117 |

`TR` already has a plan. The other five are the `AWS30` rows in this screen. The December 2023 release
opened `AM AZ MD`. Moldova had no such index difference. At
[OpenTopography](https://portal.opentopography.org/datasetMetadata?otCollectionID=OT.032021.4326.1), all 25 requests
for the start of a COP30 file returned HTTP 206 and a TIFF header. **No elevation pixels were verified
by that test.**

1. Read the full rasters. Verify the grid, units, vertical datum and NoData mask. Keep COP30 separate
   from the ellipsoidal COP30_E. Compare heights on both sides of each join and check outlying islands.
   Even the combined AWS footprints merit a second look in `FJ FM KI` (`DEM-review`).
2. **Missing land must never become sea level.** Test against the land mask before downsampling or
   encoding. [The current encoder](../tools/build_terrain.py) skips entirely missing tiles and turns
   NaN into zero in mixed tiles. Check both cases and keep real zero and negative elevations.
3. If 30 m data still fails, verify GLO-90’s own terms, notices and datum and label the affected area
   as 90 m, or withhold the terrain. Do not silently fill the gap.

[WorldDEM-30 licence, Article 6](https://documentation.dataspace.copernicus.eu/APIs/SentinelHub/Data/DEM/resources/license/License-COPDEM-30.pdf)
requires the following credit for adapted data such as the terrain tiles.

> produced using Copernicus WorldDEM-30 © DLR e.V. 2010-2014 and © Airbus Defence and Space GmbH 2014-2018 provided under COPERNICUS by the European Union and ESA; all rights reserved

For an unchanged copy the credit is shorter.

> © DLR e.V. 2010-2014 and © Airbus Defence and Space GmbH 2014-2018 provided under COPERNICUS by the European Union and ESA; all rights reserved.

In either case include the liability notice.

> The organisations in charge of the Copernicus programme by law or by delegation do not incur any liability for any use of the Copernicus WorldDEM-30

Pass these duties on to anyone redistributing the data. Imply no endorsement.

### Administrative boundaries

Choose and check one polygon source for each level used. ADM0 is the country outline, ADM1 the first
subdivision. Record the year represented as well as the release date. A catalogue hit says nothing
about the shape of an island or a hole in the polygon.

- **[OCHA COD-AB via HDX](https://data.humdata.org/api/3/action/package_search?q=name:cod-ab-*&rows=1000).**
  The 28 December catalogue returned `cod-ab-<ISO3>` package-search matches for 135 of 136 (`VA` was the
  exception). Treat these as **catalogue matches requiring a per-resource and original-provider licence
  check**, not a single reusable layer licence. [HDX’s CC BY-IGO label](https://centre.humdata.org/ufaqs/data-licenses/)
  refers to [CC BY 3.0 IGO](https://creativecommons.org/licenses/by/3.0/igo/), which requires clear
  credit (OCHA, the named providers, title, edition, resource URL, licence link, retained notices and
  changes) and **no suggestion of endorsement**. Verify the actual resource and original provider’s
  terms before reuse; there is no single provider credit or blanket clearance for all 135.
- **[geoBoundaries gbOpen](https://www.geoboundaries.org/api/current/gbOpen/ALL/ALL/).**
  The same day’s snapshot listed ADM0 for all 136, ADM1 for 135 and ADM2 for 117. `VA` had ADM0 only.
  Include “geoBoundaries — https://www.geoboundaries.org/” in the credits, plus each source’s required notices.
  [Check the layer record](https://www.geoboundaries.org/api) for CC BY 4.0 or ODbL compatibility.
  At ADM0, 63 inputs list ODbL. The source fields also include CC BY-SA 2.0 for `AO GE GN MM NE`
  and 3.0 for `GA`. Resolve those terms before reuse. Below ADM0, `LS OM SB TV` have direct-permission
  entries (`layer-terms`). Leave out any layer whose onward rights remain unclear.

Across **all 249** assigned ISO entries, ten lacked both a standalone gbOpen ADM0 and an exact COD-AB
package in this check. For `BV CC CX GS HK HM IO MO NF TF`, check an official mask or a documented split
from a parent. Hold the cut if neither works.

### General land cover

[ESA WorldCover 2021 v200](https://esa-worldcover.org/en/data-access) gives 11 classes at 10 m.
Use the [map](https://doi.org/10.5281/zenodo.7254221) for broad land cover. Cropland cannot tell someone
which crop grows there. Keep species search unavailable. The 2,651 map objects matched the
[3° grid](https://esa-worldcover.s3.eu-central-1.amazonaws.com/v200/2021/esa_worldcover_grid.geojson). All 136
outlines met a tile, but `FJ FM GQ KI MU PW SC` had partial footprints (`WC-review`). Check each island’s
pixels. The screening overlap was only 84.3% for `KI` and 86.8% for `FM`.

Under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/), link the source and licence,
record changes and carry the publisher’s map credit.

> © ESA WorldCover project 2021 / Contains modified Copernicus Sentinel data (2021) processed by ESA WorldCover consortium

### Optional extra buildings

First measure omissions and duplicates against OSM. Retain the source ID for each added footprint.
A footprint alone supplies neither an entrance nor an address. Keep Microsoft’s direct dataset release
and Overture’s compiled Buildings theme clearly separate; do not mix their terms or credits, and
verify the individual inputs, licences and required credits (on a retained dated snapshot) for whichever
source is selected before building.

- **[Microsoft Global ML Building Footprints](https://github.com/microsoft/GlobalMLBuildingFootprints)
  (direct release, 12 November 2026):** removes buildings smaller than 10 m². Microsoft’s direct
  dataset documentation specifies [CDLA Permissive 2.0](https://cdla.dev/permissive-2-0/), whose §2.1
  requires the agreement text with redistributed data, including modifications. Suggested credit, with
  no fixed wording required, is “Microsoft Global ML Building Footprints, 2026-11-12”.
- **[Overture Maps compiled Buildings theme](https://docs.overturemaps.org/blog/2026/12/16/release-notes/)
  (`2026-12-16.0`):** a separate compiled distribution that combines OSM, Microsoft and other sources.
  Its [Buildings attribution page](https://docs.overturemaps.org/attribution/#buildings) lists ODbL 1.0
  for the compiled theme and for Microsoft’s input as redistributed there. Start with
  “© OpenStreetMap contributors, Overture Maps Foundation” and verify each individual upstream input,
  licence and required credit for the chosen release and region before use. Neither supplement was
  tested in a country build here.

## Clipping, territories and IDs

Of the 136, **113** had a dedicated extract in the index, 112 by ISO tag and
[Comoros](https://download.geofabrik.de/africa/comores/comores.geojson) by name. The **23** below
need a polygon cut from a shared file (13) or a larger region (10). The table includes `IL` and `MY`
from the separate local list. The links show the supplier’s cuts.

| Geofabrik extract | Countries in this screen | What to check |
|---|---|---|
| [`gcc-states`](https://download.geofabrik.de/asia/gcc-states/gcc-states.geojson) | `BH KW OM QA SA` | SA was missing from the ISO tags. Check its extent. AE has a plan. |
| [`haiti-and-domrep`](https://download.geofabrik.de/central-america/haiti-and-domrep/haiti-and-domrep.geojson) | `DO HT` | Cut with both masks and test each side of the border. |
| [`israel-and-palestine`](https://download.geofabrik.de/asia/israel-and-palestine/israel-and-palestine.geojson) | `IL PS` | Agree on the boundary policy before cutting either map. |
| [`malaysia-singapore-brunei`](https://download.geofabrik.de/asia/malaysia-singapore-brunei/malaysia-singapore-brunei.geojson) | `BN MY` | Check disconnected parts and islands. SG is outside this screen. |
| [`senegal-and-gambia`](https://download.geofabrik.de/africa/senegal-and-gambia/senegal-and-gambia.geojson) | `GM SN` | Check both banks and the long shared edge. |
| [`central-america`](https://download.geofabrik.de/central-america/central-america.geojson) | `AG BB DM GD KN LC TT VC` | Test each island against its own mask. |
| [`italy`](https://download.geofabrik.de/europe/italy/italy.geojson) | `SM VA` | Use detailed masks and exclude neighbouring Italian addresses. |

1. A padded box can select inputs. Decide membership with the reviewed polygon, including holes,
   enclaves, small islands and both sides of the date line. Check dedicated extracts too. Geofabrik
   keeps crossing ways and multipolygons. The [Swiss trial](REGIONS-CH.md) found points outside the
   country even inside the padded box. The outline overlap was 9.539% for Monaco (`extent-review`)
   and 94.631% for Andorra, which had no flag. Check a finer mask before choosing a larger extract.
   For `PF`, reject a match to Clipperton.
2. Assemble complete ways and relations before clipping. Clip lines and areas, preserve border
   connections and check polygons for broken rings. Assign points on a shared edge once by a documented
   rule. Deduplicate overlapping downloads by source, object type and ID. Test positives on islands
   and negatives in holes and across the border. Report excluded rows and inspect the map at joins.
   The [Dutch trial](REGIONS-NL.md) shows why adjoining padded boxes repeat addresses.
3. **Version the boundary policy.** Record the source, revision, effective date, included and excluded
   areas, local names and decision for each edge with the build. Review both sides together. The
   28 December list is `AM AZ BA BZ CN CY GE GT IL KP MA MD PS RS RU SD SO SS VE` (19).
   Check neighbouring jurisdictions too, including the `MA` extract’s overlap with `EH`.
   These are review flags for consistent cuts. They express no view on sovereignty.

### When two letters mean two places

**Never infer the country from a bare two-letter code.** Carry a country and, where needed, a full
subdivision such as `CA-ON` through search, paths, archives, caches and manifests. Resolve existing
US keys in their US context (`CA` → `US-CA`) and preserve the explicit
[`eu-xx` mappings](../packaging/europe-countries.json) (`eu-de` → country `DE`).
Test that installing, finding and removing one cannot overwrite another’s index.
[Manifest validation](../engine/setup/manifest.py) and [installer carry-over](../engine/setup/install.py)
still expect two capital letters for address indexes. Changing those rules is a separate decision.

The table comes from parsing `STATE_CODES` with `STATE_NAMES` in
[address_search.py](../engine/address_search.py) and `NAMES` in [state_maps.py](../packaging/state_maps.py)
at `54e22a3`. Both have the same 52 pairs, including DC and PR. Intersecting each independently with
the 249 assigned [ISO 3166-1 alpha-2 entries](https://raw.githubusercontent.com/pycountry/pycountry/main/src/pycountry/databases/iso3166-1.json)
gave **27** matches, 22 in the primary list and 16 among the 136. `PR` denotes the same place in both.
There is also a full-name collision. **Georgia** is country `GE` or state `US-GA`. Country `GA` is Gabon.

| Code | ISO place | US name in both files |
|---|---|---|
| `AL` | Albania | Alabama |
| `AR` | Argentina | Arkansas |
| `AZ` | Azerbaijan | Arizona |
| `CA` | Canada | California |
| `CO` | Colombia | Colorado |
| `DE` | Germany | Delaware |
| `GA` | Gabon | Georgia |
| `ID` | Indonesia | Idaho |
| `IL` | Israel | Illinois |
| `IN` | India | Indiana |
| `KY` | Cayman Islands | Kentucky |
| `LA` | Laos | Louisiana |
| `MA` | Morocco | Massachusetts |
| `MD` | Moldova | Maryland |
| `ME` | Montenegro | Maine |
| `MN` | Mongolia | Minnesota |
| `MO` | Macao | Missouri |
| `MS` | Montserrat | Mississippi |
| `MT` | Malta | Montana |
| `NC` | New Caledonia | North Carolina |
| `NE` | Niger | Nebraska |
| `PA` | Panama | Pennsylvania |
| `PR` | Puerto Rico | Puerto Rico |
| `SC` | Seychelles | South Carolina |
| `SD` | Sudan | South Dakota |
| `TN` | Tunisia | Tennessee |
| `VA` | Holy See (Vatican City) | Virginia |

## Search and address checks before accepting a map

Of the 136, **54** need non-Latin search tests, including **29** with right-to-left (RTL) tests.
The JSON lists both sets and the scripts to try. These come from official and de facto language entries in
[CLDR territory data](https://raw.githubusercontent.com/unicode-org/cldr-json/main/cldr-json/cldr-core/supplemental/territoryInfo.json),
[likely subtags](https://raw.githubusercontent.com/unicode-org/cldr-json/main/cldr-json/cldr-core/supplemental/likelySubtags.json)
and extra local examples. They identify tests to run. The actual street labels still need sampling.

For each flagged script, try a known place, a prefix, a local spelling, a supplied alias and a nearby
wrong answer in the built map with the network off.

- Keep Unicode display text. Use the same versioned normalization at build and query time. Composed and
  decomposed accents should find the same ID. A supplied romanization may find it too. Keep distinct
  names distinct. The US address normalizer drops characters outside `a-z`, digits and spaces. The
  separate German rules and the place finder’s `unicode61` index do not settle these tests.
  For example, give a test place in `GE` the name `თბილისი` and alias `Tbilisi`. Both queries should
  return that one place, even with `US-GA` installed.
- Check unspaced Han, Hangul, Khmer and Lao queries, Cyrillic and Latin aliases, both Mongolian scripts,
  Greek, Armenian, Georgian, Ethiopic, Devanagari, Tibetan, Myanmar, Tamil and Tifinagh where present.
  Reject empty normalized queries and test for missing glyphs and duplicate results.
- Mix Arabic, Persian, Hebrew or Thaana with a Latin unit, native digits, punctuation and a postcode.
  Check shaping, reading order, highlight, copy and paste on both the result list and map. Digit
  variants such as `شارع ١٢` and `شارع 12` should match the same record. Neither should match street 21.

There are also **29 address cases** in the JSON, a different set from the RTL tests. These are parser
checks, independent of whether an address file is available.

| Case | What must survive a round trip |
|---|---|
| [Ghana](https://www.ghanapostgps.com/) | Keep the hyphenated grid address intact. Do not promise offline decoding without a permitted source. |
| [Qatar](https://portal.moi.gov.qa/wps/wcm/connect/1cb9249d-b302-4095-9760-f80ba423b898/National_Address_%2BIndividuals.pdf?MOD=AJPERES) | Store zone, street, building and optional unit separately. Changing the zone must distinguish otherwise identical numbers. |
| [Saudi Arabia](https://splonline.com.sa/en/national-address-1/) | Keep the short address as four letters and four digits, including zeros. |
| [Nicaragua](https://www.upu.int/UPU/media/upu/PostalEntitiesFiles/addressingUnit/nicEn.pdf) | Preserve the landmark, direction and fractional block offsets. Offer a place match if the premises cannot be located. |
| [Madagascar](https://www.upu.int/UPU/media/upu/PostalEntitiesFiles/addressingUnit/MDGEn.pdf) and [numbered streets](https://documents1.worldbank.org/curated/en/573071468142795481/pdf/329230Street0Addressing01not0external1.pdf#page=73) | Keep lot suffixes and dotted street IDs like `5.14` separate from house numbers. Check historical examples locally. |
| [Postcodes](https://www.upu.int/UPU/media/upu/documents/PostCode/General-Addressing-Issues.pdf) | Accept missing codes. Store text, retaining letters, spaces and leading zeros without truncation. Test [FM, MH and PW routing](https://pe.usps.com/cpim/ftp/manuals/dmm300/608.pdf#page=4) independently of US state selection. |

[OpenAddresses](https://github.com/openaddresses/openaddresses/tree/6a208ce515a6f372fb466a9376c08dba7be10d5a/sources)
had 48 definitions in 17 of the 136. Seven overlap the local list. For
`BY CN EG JM KW KZ MC QA SA TT` (`OA-unresolved`), check the publisher and redistribution terms first.
A recipe or a successful count query alone grants no permission to bundle addresses.

## Local sources to consider separately

Reserve a `REGIONS-<CC>.md` proposal for a layer worth adopting or a constraint that changes the build.
These **20** local candidates sit outside the shared override table. The licence leads below are from
the screen. Before importing anything, read the matching release terms, test the actual download and
measure what it adds. Service counts can include duplicates. A city’s records cover only that city.

| Code | Source | Why it needs separate work |
|---|---|---|
| `LU` | [BD-Adresses](https://data.public.lu/fr/datasets/adresses-georeferencees-bd-adresses/) | CC0. The audit parsed 179,871 CSV rows. Several addresses can share a centroid. Test entrances and omissions. |
| `RS` | [RGZ address register](https://data.gov.rs/sr/datasets/adresni-registar/) | Weekly house numbers and streets. Export failed. Check both scripts, extent and the Serbian terms for credit, URL, date and changes. |
| `LI` | [ATG building addresses](https://service.geo.llv.li/download/) | Official SHP and CSV. Confirm OGD BY credit and onward conditions on the download. |
| `BS` | [GBPA, Freeport](https://github.com/GBPA/gis-datafiles) | 61,722 rows parsed from the CC BY 4.0 archive. It covers one city. Check the separate ArcGIS service afresh. |
| `CY` | [DLS addresses](https://www.data.gov.cy/en/dataset/543) | CC BY 4.0. The service counted 80,934 points. The publisher reports 4% geographic coverage. Check buildings and terrain separately. |
| `IL` | [Tel Aviv–Yafo municipal addresses](https://gisn.tel-aviv.gov.il/arcgis/rest/services/WM/IView2MapHebWM/MapServer/1) | Hebrew and English streets with entrances. Schema read, count blocked. Check municipal credit and scope. |
| `NG` | [GRID3 settlement names](https://www.arcgis.com/sharing/rest/content/items/73d8522d1c4d4c75be6c10fa790c685c/info/metadata/metadata.xml?format=default&output=html) | 2021 points, CC BY 4.0. Distinguish names from settlement extents and the separate REA database under ODbL. |
| `CD` | [GRID3 settlement names v10](https://www.arcgis.com/sharing/rest/content/items/40854ce3cb21438fb456e2874e835e3e/info/metadata/metadata.xml) | CC BY 4.0 with separate ODC-By 1.0 obligations for IPIS inputs. Preserve their provenance. |
| `ZM` | [GRID3 operational settlements](https://www.arcgis.com/sharing/rest/content/items/a0293a6e84c143298227518eb3418d23?f=json) | CC BY 4.0 beta with 2010 census inputs. Check which names and positions are still current. |
| `SL` | [GRID3 settlement names v1](https://www.arcgis.com/sharing/rest/content/items/ff8b35a55804402b86f9040f352b0a60?f=json) | CC BY 4.0. Match aliases and check point accuracy against the places already in OSM. |
| `MT` | [Street directory](https://portal.data.gov.mt/dataset/streets-dataset/resource/0fa48b58-287e-46c2-808b-0c59e2c53f4b) | CC BY 4.0. Keep zero-padded street IDs. The list has no coordinates. Check the separate building service before joining. |
| `MH` | [USGS Majuro topobathymetry](https://www.usgs.gov/data/one-meter-topobathymetric-digital-elevation-model-majuro-atoll-republic-marshall-islands-1944) | CC0, 1 m for one atoll. Reconcile datums and surveys from 1944–2016. |
| `VE` | [Provita roads and rail](https://geoportal.provita.org.ve/) | 2021 vectors. Verify which features fall under Provita’s CC BY 4.0 terms and review the boundary separately. |
| `MY` | [Federal postcode directory](https://data.gov.my/data-catalogue/poskod) | CC BY 4.0. Codes, cities and states without coordinates. Keep leading zeros and check gazetteer rights separately. |
| `RU` | [GAR/FIAS](https://www.nalog.gov.ru/opendata/7707329152-fias/) | Weekly address XML. Coordinates unverified. Review reuse, reprocessing, compliance and geographic scope first. |
| `HN` | [UNAH village polygons](https://territoriosenriesgo.unah.edu.hn/layers/geonode_data%3Ageonode%3Alimite_aldeas_hn) | Geocodes and names. Publisher says public domain and illustrative. Check precision and postcode variants. |
| `NP` | [Open Knowledge Nepal boundaries](https://localboundries.oknp.org/download/) | Community CC BY 4.0 polygons. Verify dates and compare edges with COD-AB. |
| `SR` | [MapBiomas annual land cover](https://suriname.mapbiomas.org/en/veelgestelde-vragen/?tema=gegevens) | 30 m series. Confirm the CC BY-SA version and downstream terms before adapting. |
| `TO` | [SPC 2021 census units](https://pacificdata.org/data/dataset/2021_tonga_phc_admin_boundaries) | Check village levels against COD-AB and confirm the attribution licence version. |
| `VU` | [SPC 2016 census units](https://pacificdata.org/data/dataset/2016_vut_phc_admin_boundaries) | Reconcile island and enumeration areas with later boundaries. Attribution licence version unclear. |

Five more came from the additional ISO entries. They do not enter the 136.

| Code | Source | Why it needs separate work |
|---|---|---|
| `HK` | [Hong Kong ALS](https://data.gov.hk/en-data/dataset/hk-dpo-als_01-als) | 183,984 point features parsed across 19 files with bilingual fields. Flat and floor detail varies. Check custom redistribution terms and a separate mask. |
| `FO` | [Faroese house numbers](https://www.foroyakort.fo/tak-datur-nidur/tak-nidur-strikukort/) | Join points to the unit table. Check provider and date credits and the nautical-use exclusion. |
| `GL` | [Asiaq settlement maps](https://www.asiaq.gl/the-technical-base-map/) | Separate building IDs from house numbers. Check custom terms for adaptation and redistribution. |
| `NC` | [New Caledonia addresses](https://data.gouv.nc/explore/dataset/adresses_nouvelle_caledonie/) | Licence Ouverte 2.0 in metadata. Seven municipalities represented out of 33. Check the gaps. |
| `PF` | [Pirae addresses](https://www.data.gouv.fr/datasets/base-adresses-locales) | Lots and metric numbers, Licence Ouverte 2.0. Verify the separate territory-wide layer’s terms. |

## What was already planned

On **29 December 2026**, [`main` at `54e22a3`](https://github.com/Immortal-Protocols/lastbook/tree/54e22a3ee454fd1fd9adfc22d3e42e76ef535609/docs)
contained **39** `docs/REGIONS-*.md` files plus [REGIONS.md](REGIONS.md). They discuss **29**
international codes. The audit’s earlier inventory already included CH and NO. CZ, NZ and PL moved
from local plans into `main` after that inventory. Each counts once.

| Files on that commit | Suffixes after `REGIONS-` |
|---|---|
| Country proposals, A–C | [AE](REGIONS-AE.md), [AR](REGIONS-AR.md), [AT](REGIONS-AT.md), [BO](REGIONS-BO.md), [BR](REGIONS-BR.md), [CH](REGIONS-CH.md), [CL](REGIONS-CL.md), [CR](REGIONS-CR.md), [CZ](REGIONS-CZ.md) |
| Country proposals, D–I | [DE](REGIONS-DE.md), [DK](REGIONS-DK.md), [ES](REGIONS-ES.md), [FR](REGIONS-FR.md), [IE](REGIONS-IE.md), [IN](REGIONS-IN.md), [IT](REGIONS-IT.md) |
| Country proposals, L–T | [LK](REGIONS-LK.md), [MX](REGIONS-MX.md), [NL](REGIONS-NL.md), [NO](REGIONS-NO.md), [NZ](REGIONS-NZ.md), [PK](REGIONS-PK.md), [PL](REGIONS-PL.md), [PT](REGIONS-PT.md), [PY](REGIONS-PY.md), [TH](REGIONS-TH.md) |
| Canadian provinces and Greater London | [AB](REGIONS-AB.md), [MB](REGIONS-MB.md), [GB-LONDON](REGIONS-GB-LONDON.md) |
| Second Chilean study | [CL-DPA2023](REGIONS-CL-DPA2023.md) |
| Translations | [AR.es](REGIONS-AR.es.md), [BO.es](REGIONS-BO.es.md), [BR.pt](REGIONS-BR.pt.md), [CL-DPA2023.es](REGIONS-CL-DPA2023.es.md), [CR.es](REGIONS-CR.es.md), [LK.si](REGIONS-LK.si.md), [LK.ta](REGIONS-LK.ta.md), [MX.es](REGIONS-MX.es.md), [PY.es](REGIONS-PY.es.md) |

Count Canada once for Alberta, Manitoba, Ontario and British Columbia. The latter two and Guyana are in
[REGIONS.md](REGIONS.md). The GB file covers Greater London. Count each translation and the second
Chilean study with its original country.

The planning list used 193 UN members, two observers and `TW`, **196** entries. Here is how 60 were
set aside before screening the other 136.

| Evidence | Added | Codes |
|---|---:|---|
| US baseline | 1 | `US` |
| Discussed on `main` | 29 | `AE AR AT BO BR CA CH CL CR CZ DE DK ES FR GB GY IE IN IT LK MX NL NO NZ PK PL PT PY TH` |
| Additional open map PRs in the audit’s list, checked 29 December | 3 | [AU #38](https://github.com/Immortal-Protocols/lastbook/pull/38), [TR #646](https://github.com/Immortal-Protocols/lastbook/pull/646), [ZA #696](https://github.com/Immortal-Protocols/lastbook/pull/696) (draft) |
| Remaining local planning folders in the audit | 27 | `BD BE BG CO EE FI GR HR HU ID IS JP KE KR LT LV PE PH RO SE SG SI SK TW UA UY VN` |

[CA #39](https://github.com/Immortal-Protocols/lastbook/pull/39) and [GY #41](https://github.com/Immortal-Protocols/lastbook/pull/41)
were open too, for countries already counted. These are examples from the audit’s five PR codes.
A local folder reserves a place in this count even if it had no proposal file. It says nothing about a
merge. Of 47 entries in [the European configuration](../packaging/europe-countries.json), 14 were
still among the 136. The [country publication list](../packaging/country-publication.json) was empty.

Of the other **53** assigned ISO entries, 37 had checks, 11 had no extra check identified and five
had local candidates. See `additional_iso_checks` and the `additional_iso` candidate
rows. The user-assigned `XK` is outside all totals.
For example, `EH` needs an RTL test outside the primary 29.

## Limits of the screen and what would pass

AI assistants compared the 28 December audit with the repository and checked the shared publishers’
terms and guidance. Individual checks varied. Promising sources received more attention and several
requests failed. An empty `checks` list means only that the screen found no extra flag. For example,
some of the sources for `SZ` did not load.

The footprint tests used Natural Earth 1:10m [countries](https://raw.githubusercontent.com/nvkelso/natural-earth-vector/master/geojson/ne_10m_admin_0_countries.geojson)
and [map units](https://raw.githubusercontent.com/nvkelso/natural-earth-vector/master/geojson/ne_10m_admin_0_map_units.geojson).
They count positive intersections and compare area in longitude and latitude against the outline.
A raster footprint below 99.999% triggered review. Generalisation, latitude and small islands affect
those figures. They cannot establish pixel coverage or settle a boundary.

**This shared spec is planning-only; no full country map was built for this proposal.** Every actual
build and search remains offline after explicit source acquisition. Before publishing, retain exact
dated snapshots of all pinned inputs, verify per-country and per-source licences afresh, reproduce the
cut on those snapshots, inspect border and island samples, run the search cases offline and compare
feature counts by layer and district. Check SQLite integrity, installed size, credits and gaps on an
installed copy. If a layer fails, describe the gap and leave it out. Keep the map off the publication
list until it meets the [detailed coverage checks](../packaging/state_maps.py) and the user can see
what is included.
