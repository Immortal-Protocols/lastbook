# Local Niedersachsen candidate build (Windows / Linux)

Use this branch if GitHub Actions cannot reach Geofabrik. The original source ZIP remains on your computer. Nothing is installed into an existing Lastbook library or pushed to GitHub by the script.

## Windows PowerShell

Install Python 3.12 and Git if missing. Open PowerShell in a folder with at least 15 GiB free.

```powershell
git clone --branch feature/niedersachsen-maps --single-branch https://github.com/xX17warstarXx/offline-Niedersachsen-DE-NI-.git
cd offline-Niedersachsen-DE-NI-
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install "geopandas>=1.0,<2" "shapely>=2.0,<3" "pyogrio>=0.10,<1"
.\.venv\Scripts\python.exe -B tools/local_de_ni_build.py "$HOME\Downloads\niedersachsen-latest-free.gpkg.zip"
```

Change the ZIP path if needed; keep the original Geofabrik filename. The script downloads the smaller official references, validates pinned BKG and ALKIS-address ZIP checksums, validates and hashes the local OSM ZIP, runs regional tests, builds the address index, compares official street names and integrates GeoNam, builds the map and exercises Lastbook's runtime. It then runs the upstream unittest command. No existing map is overwritten.

The 2026-11-30 dated OSM ZIP must match the previously verified SHA-256; a latest/newer archive is independently hashed and its version recorded. A new archive is not assumed to be the previously tested one. If a pinned official source changes, the build stops rather than silently accepting it.

## Results

- `DE-NI-work/candidate/`: staged offline map, not an installed or official Setup pack.
- `DE-NI-work/verification/`: small logs, source/output hashes and reports. Share these reports (not the map ZIP) for review. A failed stage leaves its log; a final result.json appears only after runtime smoke tests and upstream test execution.
- `DE-NI-work/references/`: reference downloads. If a run fails, keep the logs. Start a fresh work directory via `--work` to avoid overwriting a candidate. Verified reference ZIPs can be copied into its references subdirectory to avoid repeat downloads.

The ALKIS-derived addresses lack postcodes; BKG generalized geometry is diagnostic; eight official unassigned street records are recorded separately. No absolute coverage guarantee or confirmed POI deduplication. No automatic release or PR update. The Windows candidate build used the local wrapper through the map build, enrichment, runtime smoke and initial upstream test run. The full upstream suite was subsequently run separately after OpenSSL became available (1118 tests, 148 skips, 11 expected failures, no unexpected failures; old log did not record a commit). The revised smoke runs in a temporary copy and requires roughly 2.2 GB extra free disk space for the existing candidate. It reads no existing library catalogue and checks input database hashes against build.json.

## Recheck an existing candidate without rebuilding

From the updated repository, use Python 3.12 and Git (needed for the exact revision):

```powershell
.\.venv\Scripts\python.exe -B -m unittest -v tools.test_build_region_de_ni tools.test_de_ni_enrich tools.test_fetch_de_ni_references
.\.venv\Scripts\python.exe -B tools/smoke_de_ni_runtime.py "D:\DE-NI-work\candidate" > smoke-summary.json
```

Adjust the path to your existing candidate. The JSON reports the checked-out commit and tracked working-tree status, recomputed input SQLite hashes, and upstream source hashes recorded in the build manifest (not freshly hashed source archives). Share only this result summary and regional test totals, not raw logs or catalogue content. No rebuild or new reference downloads are needed.
