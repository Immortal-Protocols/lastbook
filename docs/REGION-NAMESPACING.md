# Region IDs and address indexes

Draft for #737. Review this contract before publishing international indexes. The
[reference validator](../tools/region_namespace.py) and [offline fixtures](../app/tests/test_region_namespace.py)
run independently of Setup. No catalog, library or client changes here.

## Keep the storage key stable

A map ID names a map unit. An address ID names the pair `derived/geo/addresses/<id>.sqlite`
and `<id>.json`. Keep all 52 bare US codes, including DC and PR, reserved in **both**
collections. Read existing `CA`, `TX`, `CO`, etc. in place, including databases without a
`meta` table and receipts containing only `files`. Supply `US`, `US-<code>` and the
`us` normalization scheme in memory. Keep the legacy single `addresses.sqlite` fallback
in US scope and leave the built-in pack choices `base` and `us` alone.

[The inventory](REGIONS-GLOBAL-BASE.md#when-two-letters-mean-two-places) finds 27 ISO
overlaps. Only PR means the same place. Reserve **all** bare pairs for legacy use,
even where a country code like `GE` would pass an older reader's syntax check.

## Declare jurisdiction and links

Each new product declares an assigned ISO 3166-1 alpha-2 `country` and, when regional,
a full ISO 3166-2 `subdivision`. The reference checks the country list, subdivision
format and country prefix, plus US state membership. Publishers must verify the actual
subdivision assignment and coverage. Each new index declares a `scheme` matching
SQLite `meta.norm`. Carry the same jurisdiction into SQLite metadata and map receipts.

A proposed catalog fragment uses a synthetic scheme for the fixture.

```json
{
  "maps": [
    {"id": "CO", "kind": "state"},
    {"id": "country-co", "country": "CO", "address_indexes": ["CO-DC"]}
  ],
  "address_indexes": [
    {"id": "CO", "kind": "state-addresses"},
    {"id": "CO-DC", "country": "CO", "subdivision": "CO-DC", "scheme": "fixture-1"}
  ]
}
```

- Use `CC-<tag>` for new indexes and regional maps. The tag is 1 to 48 ASCII letters,
  digits or underscores. For example, `PT-20w` can cover `PT-20`. Keep country map
  names such as `country-co`, `eu-de` and `na-mx`. Check their country against the entry.
- Each new map lists exact, unique `address_indexes`. An empty list means map only.
  Resolve links in the effective catalog. Reject missing targets, different countries
  and, for subdivision maps, different subdivisions. A country map can link several
  indexes. Only an old state map without links defaults to an existing same-ID index.
- Compare IDs with `casefold()` within each collection, including on case-sensitive
  hosts. Reject duplicates in a catalog and case aliases across catalogs, registry
  keys, unit directories, database stems and receipts. Check before creating or
  clearing any output. This protects case-insensitive NTFS, exFAT and APFS volumes.
  Keep exact spelling for references, archives, paths and removal.
- Only an exact ID with unchanged jurisdiction and scheme can update an occupied slot.
  Stage the database and receipt together. Never fill half a staged pair from an old
  release. A live installer must roll back both on failure. Remove only explicitly
  selected products, and preflight surviving map links (`plan_removal`) so a shared
  address index is retained—or its deletion refused—while another installed map still
  links it. A map link confers no ownership over a shared index.

## Search before ranking

First restrict eligible indexes by structured country, subdivision and supported
scheme. Only use US postal codes and state names as US readings. Preserve other
matching jurisdictions for an ambiguous text qualifier and label results by geography.

| Text after the street | Eligible jurisdictions without a structured filter |
|---|---|
| `CO` | Colorado (`US-CO`, stored as `CO` or `US-CO`) and Colombia (`CO`, including `CO-DC`) |
| `Georgia` | Georgia state (`US-GA`) and Georgia country (`GE`) |
| `GA` | Georgia state (`US-GA`) and Gabon (`GA`) |

For example, country `GE` plus "Georgia" searches only Georgia country. The fixtures
use `GE-ALL` and `GA-ALL` as illustrative storage keys. Keep jurisdiction in the result
through deduplication. Never fall back to another country on a scoped miss.

## Older readers and coordination

Desktop v1.1.27 accepts only `[A-Z]{2}` address IDs and can use the selected map ID
as the default address ID. One regional address ID invalidates the **whole** fetched
manifest, leaving the previous catalog in use. Serve the existing v1 feed separately.
`legacy_catalog` models a publisher filtering the regional collections to known US
entries **before** v1 validation; the offline tests verify both rejection of the
unfiltered mixed catalog and acceptance of the filtered view against the current
source `engine/setup/manifest.py` validator (not a shipped installer binary). Gate
the richer feed and iPad catalog generation on reader support. An old installer
cannot reliably carry qualified files across upgrades.

| Draft | Already provides | Minimal hook after review |
|---|---|---|
| #486 | Regional address IDs, folded duplicate checks and full-stem carry-over | Preserve jurisdiction, scheme and links in manifest validation and merge. Reserve US IDs and carry files as pairs. |
| #610 | Named map units, registry, independent removal and multi-directory search | Check folded names and identity before replacement. Resolve links in Setup and scope queries before merging results. |
| #680 | Qualified country map IDs, country in `map-set.json` and picker | Emit jurisdiction and links in catalog entries. Use `[]` for map-only builds and exact links in the picker. |

Run `python -B -S -m unittest app.tests.test_region_namespace` offline. The fixtures
exercise SQLite lookup and file replacement in temporary libraries. They do not run
a production installer, publish data or implement new language parsers.
