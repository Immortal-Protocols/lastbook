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

With the descriptor disabled, a tile cache hit or a tile fully covered by the
detailed map needs no national database. A cache miss that needs national rows
still checks the application ID and looks for conflicting markers in
`sqlite_master`. An unpinned ZR01 file fails that check. With a descriptor,
the digest is part of the tile version and the server checks the file identity
before serving even a cached tile.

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

## Verification at state scale

The first compact open blocks the requesting thread. A process restart, a
changed file or eviction from the single-entry cache requires both passes
again. Later opens reuse the verified metadata and each tile checks only the
compressed pages it selects.

The original Texas database held 9,852,024 features in 2,728,189,952 bytes.
The local ZR01 build used 743,817,216 bytes (709 MiB). Its 76,973 geometry
pages need 2.35 MiB of SHA-256 digests. This fits both `MAX_FILE` (1 GiB)
and `MAX_PAGES` (131,072). Check both limits for each region.

On Windows x64 with Python 3.13.13 and SQLite 3.50.4, five fresh processes
took **2.28 s median** (2.22–2.74 s) to open and verify Texas. The separate
medians were 0.74 s for the file hash and 1.60 s for schema, index and
page checks. Reopening in the same process took 0.51 ms median. Timings
exclude tile queries and process startup. The OS file cache was warm.

For slow storage, a 900 MB file at 50–100 MB/s would take **9–18 seconds**
just to read for SHA-256. A second uncached pass over nearly as many bytes
could bring the I/O alone to roughly 18–36 seconds. These are estimates in
decimal MB. Seeks, CPU time and filesystem caching can change the total.

Before any rollout, measure cold and repeated opens, first tiles and peak
memory on a slow removable drive. A future installer could authenticate the
region's descriptor, stream the whole-file hash while staging, then validate
the schema and index and build the page digests before publishing the file.
Store the verified metadata with the descriptor in protected storage bound to
that immutable installation. On open, check the binding and file identity.
Reverify or refuse on any mismatch. Keep checking each selected page before
inflation. Multi-GiB files remain out of scope until the file, page-count
and digest memory limits have been sized and tested together.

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
