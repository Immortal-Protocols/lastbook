# Compact national geometry (#673)

This draft reads one `derived/geo/national.sqlite` on the existing server thread.
An original file (application ID zero, no compact tables or ranking views) keeps its
read-only SQLite connection and existing SQL. The compact path returns the same
ordered feature rows for the same inclusive padded bounds and zoom. The server
still applies its existing coverage rules and projection. Map selection and
merging belong to #610. This draft adds no installer, catalog entry or conversion.

## Trust and cost

`server.NATIONAL_DESCRIPTOR` defaults to `None`. To enable a compact layer, trusted
application code must supply `Descriptor(version=1, size=..., sha256=..., pages=...)`
before serving requests. The values must come from an independently authenticated
inventory for that exact file. The producer must have checked the spatial index
against the source features and verified the support data. No inventory ships
here. Never derive trust from the candidate, a neighboring receipt or its header.

Use a closed, immutable, self-contained file in storage protected from concurrent
writers. On first use the reader checks the length and hashes the entire file in
1 MiB chunks before parsing it with SQLite. It then verifies the schema, styles,
RTree and page IDs, and hashes each compressed blob without inflating it. These
two passes cost linear I/O once per verified identity. One process-wide cache
entry holds styles and page hashes, keyed by descriptor, path, device, file ID,
size and timestamps. File identity checks detect ordinary replacement or edits.
They cannot secure a directory against a writer who can race opens or forge metadata.

| Scope | Limits |
| --- | --- |
| File | 1 GiB, 131,072 geometry pages, 4,096 styles, 4 MiB of page hashes |
| Handle | SQLite cache target 2 MiB, SQLite value/row limit 2 MiB + 1 KiB, no decoded page cache |
| Page | 2 MiB compressed, 16 MiB inflated, 128 features, 1 MiB per geometry |
| Tile | 4,096 candidate pages, 32 MiB compressed and inflated combined, 100,000 hits, 12 MiB returned geometry |

## ZR01 layout

SQLite uses 4,096-byte pages, application ID `0x5A523031` and user version zero.
The exact table, index and view definitions are in [the reader](../engine/compact_national.py).
`poi` and `meta` remain ordinary tables. Two views over `rankplace` serve the place
ranking query. Each `boxes(id,l,r,b,t,z,m)` RTree entry covers one `page(id,data)`
at a single minimum zoom, with maximum zoom 30. Page IDs start at one.

Each blob is one zlib stream. Its little-endian `<HII` prefix gives the feature
count, name bytes and coordinate bytes. Next come byte-shuffled `<4fIHHI` records
(bounds, feature ID, zero-based style ID, name length, geometry length), UTF-8
names (65535 means null), then the original delta geometry shuffled by int32.
Shuffling groups byte zero of every record, then byte one, and so on.

Each tile uses a short read transaction. The reader checks every selected blob's
SHA-256, limits inflation to the remaining budget plus one sentinel byte, requires
exact stream termination and validates bounds, lengths and part counts. It returns
only complete, ID-sorted results. A failed read or rollback closes the handle.
The request fails with HTTP 503 and `no-store`, leaving both tile caches untouched.
The next request can reopen a verified file. There is no fallback to partial tiles.

Run `python -B -m unittest -v app.tests.test_compact_national_reader app.tests.test_test_list`
offline with Python 3.11+ on a little-endian host with SQLite RTree and zlib.
