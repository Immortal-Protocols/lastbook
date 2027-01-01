# Optional civic overlays, version 1

A school can have an evacuation yard and an overnight shelter with different rules. Keep each official
designation, its date and its warnings together. The only data in this proposal are invented test cases.

## Boundary with the map

On `5a7d1ac`, [server.py](../server.py) reads `poi(id, cls, name, lon, lat)` from
`derived/geo/national.sqlite` and `map.sqlite`. For views overlapping Southern California, `_poi_sources`
also selects the detailed map when installed and suppresses national points inside that area for classes
the detailed map covers. `map_contents` discovers POI classes in both files.
[build_places_region.py](../tools/build_places_region.py) builds a region's `places.sqlite` and, unless
`--no-poi` is set, the `poi` table in its own `national.sqlite` from OpenStreetMap. The app has no civic
overlay reader. See [MAPS.md](MAPS.md) for the existing layers.

Keep each independently sourced, non-ODbL register in **`derived/geo/civic/<source_id>.sqlite`**.
Never copy or join its rows into the ODbL databases, derive its positions from OSM or reuse OSM identifiers.
Keep attribution separate. Review each publisher's offline redistribution terms before any real build.
The map must work with zero overlays. A future read-only layer could appear in the existing Map layer
picker. Defaults and presentation are follow-up decisions.

## One file, one snapshot

`PRAGMA user_version = 1` identifies the schema. Reject other versions. The publisher's `source_version`
identifies the release. All text is nonblank when present. Optional fields use SQL NULL.

| Table | Fields | Rule |
|---|---|---|
| `source` (one row) | `source_id` | Primary key and filename stem. Use lowercase ASCII letters and digits in hyphen-separated groups. |
| | `publisher`, `title`, `licence_name`, `licence_url`, `attribution`, `mandatory_caution` | All required. The HTTP or HTTPS URL is stored as text only. |
| | `source_version`, `as_of`, `retrieved_on` | Release ID and two YYYY-MM-DD dates. The source date must be on or before retrieval. |
| | `excluded_count` | Nonnegative integer from the build receipt. |
| `designation` (one row per role) | `source_id`, `upstream_id` | Composite primary key. The first references `source`. The second is the publisher's stable designation ID as text. |
| | `name`, `lon`, `lat`, `facility_key` | WGS84 coordinates in degrees. Only the grouping key is optional. |
| | `role`, `activation`, `access_caveat`, `accessibility`, `publisher_warning` | The last two are optional. |
| | `hazards_json`, `extra_json` | JSON objects stored as text, called `hazards` and `extra` in the reference tool. |

Use the optional source-local `facility_key` only for grouping. Never deduplicate by name or coordinates.
Reject duplicate keys within a source. The same upstream ID can occur in another source. Preserve the
publisher's required attribution, mandatory caution and any row warning verbatim, including line breaks.
Return the source caution alongside any row warning.

* **Role** is one of `immediate_evacuation`, `temporary_shelter`, `hardened_shelter`, `info_help_point`,
  `emergency_department` or `emergency_potable_water`. Never flatten these into a generic OSM shelter pin.
* **Activation** is `permanent_structure`, `event_activated` or `unknown`. None implies open now.
  State eligibility or uncertainty in `access_caveat`. Include accessibility only as attested by the publisher.
* **Hazards** form a nonempty JSON object. Every row in a source must name the same hazards.
  `designated` requires a positive publisher designation for this role. `unknown` records explicit uncertainty.
  `unspecified` records publisher silence. Reject missing keys, blanks, booleans and nulls. No state promises
  safety. The test school's yard is designated for flood and tsunami. For the hall, flood is `unknown`
  and tsunami is `unspecified`.
* **Extras** default to `{}`. Allow a text `floor` and nonnegative integer nominal `capacity`. Review new
  country-specific keys without changing tables. Never put availability or other safety claims here.

## Admission and removal

Accept only durable designations active as of the source date. Following #564 and #582, exclude AED
inventories whose status or access can go stale, live-status-only pop-ups and feeds of current vacancies.
An event-activated designation can persist between events. The builder requires `lifecycle = active` and
`live_only = false` on input. Count every other row, including closed, demolished, former, planned,
unfinished or unknown records, before inserting anything. Missing provenance, invalid active rows and
unsupported roles fail the build.

[The reference tool](../tools/civic_overlay.py) creates new files only, sorts by upstream ID and returns
included and excluded counts. It opens each snapshot independently in SQLite read-only mode, checks
`PRAGMA integrity_check`, version, filename, table schema, primary keys, source and rows (rejecting
extra columns, missing primary keys or duplicate `(source_id, upstream_id)` pairs), then returns each
role with its provenance without allowing source metadata to replace designation fields.
To retire a source, validate and close its file, then remove just that file.

Run `python -B -S -m unittest app.tests.test_civic_overlay` offline. The test creates two synthetic
registers alongside a synthetic `national.sqlite` in a temporary directory. Removing `source-a.sqlite`
leaves `source-b.sqlite` and the OSM file byte-for-byte unchanged.
