# Oslo street addresses offline (NO-03)

This pilot tests the [Norway proposal](REGIONS-NO.md) for [#31](https://github.com/Immortal-Protocols/lastbook/issues/31).
It builds one SQLite index. Use the [builder](../tools/build_pilot_no_oslo.py) to search it locally.
There is no app integration, Setup package, hosted download, street map, place-name register or apartment layer.

## Reproduce the build

Use Python 3.11 or later with SQLite FTS5 and a dedicated directory outside any Lastbook library.
Run these commands from the repository root in PowerShell.

```powershell
$root = 'D:\lastbook-builds\pilot-no'
New-Item -ItemType Directory -Force -Path $root | Out-Null
$env:TEMP = $env:TMP = $env:TMPDIR = $env:SQLITE_TMPDIR = $root
$env:PYTHONIOENCODING = 'ascii:strict'
python -B tools/build_pilot_no_oslo.py fetch --root $root
python -B tools/build_pilot_no_oslo.py build --root $root
python -B tools/build_pilot_no_oslo.py check --root $root
python -B tools/build_pilot_no_oslo.py search --root $root 'Gråkamveien 12 B, 0779 Oslo'
python -B -m unittest app.tests.test_build_pilot_no_oslo app.tests.test_test_list
```

Only `fetch` connects to Geonorge. The URLs roll forward. Both new ZIPs must match their pinned sizes
and SHA-256 digests before either goes into `source/`. If a release changes, keep the matching ZIPs and
rerun from `build` offline. Review new dates, counts and boundary evidence before changing any pins.
The CLI escapes non-ASCII characters in JSON. SQLite retains the original spelling.

## Kartverket snapshots

Both downloads returned HTTP 200 on **28 December 2026 UTC** and matched the [proposal pins](regions-no-proposed.json).
The dates below are the file updates in the [address feed](https://nedlasting.geonorge.no/geonorge/ATOM-feeds/MatrikkelenAdresse_AtomFeedCSV.xml)
and [county feed](https://nedlasting.geonorge.no/geonorge/ATOM-feeds/AdministrativeEnheterFylker_AtomFeedGEOJSON.xml).

| Dataset and download | File date | Bytes | SHA-256 of ZIP |
|---|---|---:|---|
| [Matrikkelen – Adresse](https://kartkatalog.geonorge.no/api/getdata/f7df7a18-b30f-4745-bd64-d0863812350c), [ordinary Oslo CSV](https://nedlasting.geonorge.no/geonorge/Basisdata/MatrikkelenAdresse/CSV/Basisdata_03_Oslo_4258_MatrikkelenAdresse_CSV.zip) | 2026-12-25 | 5,747,625 | `d048e20cefd4d1e6eedb2567a2535f974154458d36a9fa114d118974518ed0ac` |
| [Administrative enheter fylker](https://kartkatalog.geonorge.no/api/getdata/6093c8a8-fa80-11e6-bc64-92361f002671), [national GeoJSON](https://nedlasting.geonorge.no/geonorge/Basisdata/Fylker/GeoJSON/Basisdata_0000_Norge_4258_Fylker_GeoJSON.zip) | 2026-12-17 | 1,670,834 | `88f3e496a797232f8067b805826e5ceddabe579f205cce138a7459e9f35e6c57` |

Both datasets are [© Kartverket](https://www.kartverket.no/), [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/),
supplied as is under [Kartverket’s terms](https://www.kartverket.no/api-og-data/vilkar-for-bruk).
Lastbook checked county dates, calculated the Oslo extent, selected municipality 0301, separated the two
address types and added search keys. The database records the sources, dates, credits and changes in `meta`.

### Why the county reference date is in 2027

The county catalogue gives **1 January 2027** as the reference date. Of the 15 `Fylke` polygons in the
December file, only Nordland (`18`) and Trøndelag (`50`) have `gyldigFra = 20270101`. The Valen/Bogen
adjustment between Bindal and Nærøysund leaves Oslo unaffected. Oslo has `gyldigFra = 20261204`
and no end date. This file cannot establish the legal boundary across Norway on 28 December.

[County 03](https://api.kartverket.no/kommuneinfo/v1/fylker/03) lists just [municipality 0301](https://api.kartverket.no/kommuneinfo/v1/kommuner/0301).
Their live [county](https://api.kartverket.no/kommuneinfo/v1/fylker/03/omrade) and
[municipality](https://api.kartverket.no/kommuneinfo/v1/kommuner/0301/omrade) geometries matched.
The builder checks the dates and the unpadded EPSG:4258 extent, west to east 10.489165–10.951389
and south to north 59.809311–60.135106. It selects by `kommunenummer = '0301'` **first**.
The extent only checks main coordinates (`Øst` longitude and `Nord` latitude). A synthetic Akershus
row from `3205` inside the extent with postal town OSLO is excluded.

## What the database contains

`build/derived/geo/addresses/NO-03.sqlite` contains 106,399 distinct address UUIDs. Both address tables
retain `adresseId`, `uuidAdresse`, `adresseTekst`, municipality, postal town, four-digit postcode and main
coordinates. These fields matched the CSV in source order for every row within each type.

Two Windows builds with Python 3.13.13 and SQLite 3.50.4 took 55.487 and 59.961 seconds on an external
drive. Both produced **19,906,560 bytes** with SHA-256
`0b872e023575452518e3314b1bf9c2b89bc2cf0012e729ea89dfb3f91e5a7487`.
SQLite versions can affect file bytes.

| Table | Rows | Use |
|---|---:|---|
| `addr` | 106,264 | Street addresses (`vegadresse`). House number plus optional letter, with 57,062 lettered entries. |
| `cadastral` | 135 | Cadastral addresses (`matrikkeladresse`). The label stays intact, e.g. `96/100-1` in `0978 OSLO`. No house number or street search. |
| `street_fts` | 2,534 | One row per normalized street name. Search joins to `addr` using `norm`. |

All 447 postcodes are text. The 106,262 street addresses with postal town OSLO span `0010` to `1295`
with gaps. `0001 Oslo` returns no street here. The [postal register](https://www.bring.no/tjenester/adressetjenester/postnummer)
is discussed in [the proposal](REGIONS-NO.md#how-addresses-are-written). Two more addresses belong to 0301
and retain their supplied postal towns, `Enebakkveien 870, 1404 Siggerud` and `Trondheimsveien 740B, 1481 Hagan`.

## Offline acceptance

Use the `search` command above with each query below. Replace only the street for each alternative.
The exact and folded forms in each row returned the same `uuidAdresse` in the real build.
All 2,534 street names also matched under each of the three stored keys (7,602 lookups, including
repeated spellings when a key is unchanged).

| Query | Other street spellings |
|---|---|
| `Karl Johans gate 12B, 0154 Oslo` | Also accepts `12 B` |
| `Rådhusplassen 1, 0037 Oslo` | `Raadhusplassen`, `Radhusplassen` |
| `Økernveien 38A, 0576 Oslo` | `Oekernveien`, `Okernveien` |
| `Grønland 12B, 0188 Oslo` | `Groenland`, `Gronland` |
| `Bærumsveien 28A, 0284 Oslo` | `Baerumsveien`, `Barumsveien` |
| `Åkebergveien 14, 0650 Oslo` | `Aakebergveien`, `Akebergveien` |
| `Gråkamveien 12B, 0779 Oslo` | `Graakamveien`, `Grakamveien` |
| `Gäbleins vei 1, 0852 Oslo` | `Gableins vei` |
| `Dag Hammarskjölds vei 42, 0586 Oslo` | `Dag Hammarskjolds vei` |

Try a whole street alone, `0779 Oslo`, `Slottsplassen 1, 0010 Oslo` or `Enebakkveien 522, 1295 Oslo`.
`Lunden 26Æ` and `Lunden 26Å` are different doors. `Rådhusbrygge 1` is itself a street name.
Expect no hits for `Grakamveien 12B, 1295 Oslo`, `Grakamveien 12B H0201` or `96/100-1`.

The pilot’s `no-1` keys use NFC, case folding and collapsed spaces. FTS5 uses
`unicode61 remove_diacritics 0`. It matches a quoted phrase, then requires the whole stored key.
Original spellings rank first, followed by `æ/ø/å → ae/oe/aa`, then `a/o/a`. The two alternatives
also remove combining accents and map `đ/ŋ/ŧ` to `d/n/t`. Search returns up to eight street rows.
Numbers, letters and postcodes must match exactly. It does not translate names or expand abbreviations.

The [offline fixtures](../app/tests/test_build_pilot_no_oslo.py) exercise additional characters in synthetic
street fields. For Sámi letters, `Áčđŋšŧž 3, 0154 Oslo` and `Acdnstz 3, 0154 Oslo` must find the same row.
For Kven vowels, `Näätämö 6, 0154 Oslo` and `Naatamo 6, 0154 Oslo` must agree. These test spelling support
only. The Oslo file supplies no language links. The real examples with ä and ö above do not establish Kven coverage.

### What the current reader does

[`engine/address_search.py`](../engine/address_search.py) dispatches only `us` and `de-1`. Its German parser
reads `0779` as the house number in `Gråkamveien 12B, 0779 Oslo` and splits the street into `gr kamveien`.
The US path reads `0779 Oslo` as a number-first address. Both normalizers drop all the letters of
`Áčđŋšŧž`. For `Näätämö` they yield `n t m` (US) and `naeaetaemoe` (German).

With only this index, `find_addresses` and [`server.py`](../server.py) on loopback returned empty lists
for `Gråkamveien 12B, 0779 Oslo`, `0779 Oslo`, `Karl Johans gate 12B` and `12B Grakamveien`.
All four `/api/places` responses had HTTP status 200. The reader and distribution path remain open
questions. Keep this folder separate from any installed library.

## Rebuilding safely

The builder rechecks both pins, writes `build.new/` and checks SQLite integrity, metadata, counts, UUIDs,
municipalities and the FTS index. The adjacent `build/NO-03.sha256` detects edits. Before staging and
again before publication, it refuses unexpected files, directories, links and changes to the existing output.
It renames `build/` to `build.old/` and promotes `build.new/`, restoring the previous directory if promotion fails.
Close readers before rebuilding. Each rename is atomic, with a brief interval between them.

If cleanup fails after promotion, the new database stays live. The command reports `retained_old` and
`cleanup_error` and warns on stderr. Inspect any leftover `build.old/` or `build.new/` before moving it aside.
An interrupted run may leave the last good database in `build.old/`. Rebuilds refuse either leftover.
