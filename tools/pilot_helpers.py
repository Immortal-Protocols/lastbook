"""Offline building blocks for local map pilots. No reader or country-specific imports."""
from __future__ import annotations

import hashlib
import os
import shutil
import sqlite3
import stat
import sys
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from contextlib import closing
from dataclasses import dataclass, field
from itertools import pairwise
from math import isfinite
from pathlib import Path, PurePosixPath
from typing import TypedDict


def ascii_text(msg: object) -> str:
    return str(msg).encode('ascii', 'backslashreplace').decode('ascii')


def warn(msg: object) -> None:
    print('WARNING: ' + ascii_text(msg), file=sys.stderr)


def sha256_file(path: Path) -> str:
    """Hash a file in bounded chunks, including large extracts and archives."""
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def verify_pinned(path: Path, expected_bytes: int, expected_sha256: str, label: str) -> None:
    if path.stat().st_size != expected_bytes:
        raise ValueError(ascii_text(f'{label}: pinned size mismatch'))
    if sha256_file(path) != expected_sha256:
        raise ValueError(ascii_text(f'{label}: pinned SHA-256 mismatch'))


Box = tuple[float, float, float, float]
Edge = tuple[float, float, float, float]
Point = Sequence[float]


def pad_box(bbox: Box, margin: float = 0.15) -> Box:
    """Expand a west, south, east, north envelope by degrees within world bounds."""
    west, south, east, north = bbox
    if not (isfinite(margin) and margin >= 0 and -180 <= west <= east <= 180 and -90 <= south <= north <= 90):
        raise ValueError('Invalid bounding box or margin')
    return max(-180, west - margin), max(-90, south - margin), min(180, east + margin), min(90, north + margin)


class PolygonPart:
    """One GeoJSON shell and its disjoint holes, indexed by latitude without simplifying edges."""

    def __init__(self, rings: Sequence[Sequence[Point]], *, swap_xy: bool = False, half_open: bool = False):
        if not rings:
            raise ValueError('Missing polygon shell')
        self._half_open = half_open
        self._bands: dict[int, list[Edge]] = defaultdict(list)
        for i, ring in enumerate(rings):
            if len(ring) < 4 or ring[0] != ring[-1]:
                raise ValueError('Expected a closed polygon ring')
            points = [(y, x) if swap_xy else (x, y) for x, y in ring]
            if not all(-180 <= x <= 180 and -90 <= y <= 90 for x, y in points):
                raise ValueError('Invalid longitude or latitude')
            if i == 0:
                xs, ys = zip(*points)
                self.bbox = min(xs), min(ys), max(xs), max(ys)
            for (x1, y1), (x2, y2) in pairwise(points):
                if y1 > y2:
                    x1, y1, x2, y2 = x2, y2, x1, y1
                edge = x1, y1, x2, y2
                for band in range(int(y1 * 10), int(y2 * 10) + 1):
                    self._bands[band].append(edge)

    def contains(self, lon: float, lat: float) -> bool:
        """Include shell and hole boundaries by default. Even-odd crossings subtract hole interiors."""
        west, south, east, north = self.bbox
        if not (west <= lon <= east and south <= lat <= north):
            return False
        inside = False
        for x1, y1, x2, y2 in self._bands.get(int(lat * 10), ()):
            if y1 <= lat <= y2:
                cross = (x2 - x1) * (lat - y1) - (lon - x1) * (y2 - y1)
                if cross == 0 and not self._half_open and min(x1, x2) <= lon <= max(x1, x2):
                    return True
                # Count the lower endpoint only, so the eastward ray counts a vertex once.
                if lat < y2 and cross > 0:
                    inside = not inside
        return inside


class RegionMask:
    """Compile (region code, GeoJSON geometry) pairs. Repeated codes add more parts."""

    def __init__(self, regions: Iterable[tuple[str, dict]], *, swap_xy: bool = False,
                 prefer: str | None = None, half_open: bool = False):
        self.parts: list[tuple[str, PolygonPart]] = []
        for code, geometry in regions:
            kind, coords = geometry.get('type'), geometry.get('coordinates')
            if not code or kind not in ('Polygon', 'MultiPolygon') or not coords:
                raise ValueError('Expected a region code and a nonempty Polygon or MultiPolygon')
            for rings in ([coords] if kind == 'Polygon' else coords):
                self.parts.append((code, PolygonPart(rings, swap_xy=swap_xy, half_open=half_open)))
        if not self.parts:
            raise ValueError('No regions')
        self.parts.sort(key=lambda item: (item[0] != prefer, item[0]))
        west, south, east, north = zip(*(part.bbox for _, part in self.parts))
        self.bbox = min(west), min(south), max(east), max(north)

    def assign(self, lon: float, lat: float) -> str | None:
        """On shared boundaries prefer the requested code, then the lowest code."""
        for code, part in self.parts:
            if part.contains(lon, lat):
                return code
        return None


@dataclass
class ClipAudit:
    """Keep separate counts per layer, after the caller's choice of deduplication."""
    target: str | None = None
    regions: Counter[str] = field(default_factory=Counter)
    neighbours: Counter[str] = field(default_factory=Counter)
    unmatched: int = 0

    def record(self, code: str | None) -> bool:
        """Count an assignment and return whether to keep the candidate."""
        if code is None:
            self.unmatched += 1
        elif self.target is not None and code != self.target:
            self.neighbours[code] += 1
        else:
            self.regions[code] += 1
            return True
        return False


def ensure_server_ranking_tables(conn: sqlite3.Connection) -> None:
    """Add the two build_map tables used by server.places without dropping data or committing."""
    conn.execute('CREATE TABLE IF NOT EXISTS feat('
                 'id INTEGER PRIMARY KEY, layer TEXT, cls TEXT, name TEXT, minz INTEGER, geom BLOB)')
    conn.execute('CREATE VIRTUAL TABLE IF NOT EXISTS feat_idx USING rtree(id,minx,maxx,miny,maxy,minz,maxz)')


def check_sqlite_integrity(db_path: Path, fts_tables: Sequence[str] = ()) -> None:
    """Check an existing database. FTS5 needs write access even for its consistency command."""
    mode = 'rw' if fts_tables else 'ro'
    with closing(sqlite3.connect(db_path.resolve().as_uri() + '?mode=' + mode, uri=True)) as db:
        if db.execute('PRAGMA integrity_check').fetchall() != [('ok',)]:
            raise ValueError(ascii_text(f'Failed integrity_check: {db_path.name}'))
        for table in fts_tables:
            if not table.isidentifier():
                raise ValueError('Invalid FTS5 table name')
            # rank=1 also compares an external-content index with its source rows.
            db.execute(f'INSERT INTO "{table}"("{table}",rank) VALUES(?,1)', ('integrity-check',))
        db.rollback()


Manifest = Mapping[str, str | None]  # Required relative POSIX file names -> optional SHA-256.


def _check_path(path: Path, directory: bool) -> None:
    info = os.lstat(path)
    if (getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
            or not (stat.S_ISDIR if directory else stat.S_ISREG)(info.st_mode)):
        raise ValueError(ascii_text(f'Unsafe preview path: {path}'))


def _check_tree(folder: Path, manifest: Manifest, *, partial: bool = False) -> None:
    """Only failed-stage cleanup may accept a subset of the required files."""
    def fail(error: OSError) -> None:
        raise error

    dirs = {p.as_posix() for name in manifest for p in PurePosixPath(name).parents}
    found = set()
    _check_path(folder, True)
    for base, children, names in os.walk(folder, followlinks=False, onerror=fail):
        for name in children + names:
            path = Path(base) / name
            rel = path.relative_to(folder).as_posix()
            directory = name in children
            if rel not in (dirs if directory else manifest):
                raise ValueError(ascii_text(f'Unexpected preview entry: {rel}'))
            _check_path(path, directory)
            if not directory:
                found.add(rel)
                if manifest[rel] is not None and sha256_file(path) != manifest[rel]:
                    raise ValueError(ascii_text(f'Modified preview file: {rel}'))
    if not partial and found != manifest.keys():
        raise ValueError(ascii_text(f'Incomplete preview: {folder}'))


def validate_live_tree(folder: Path, manifest: Manifest) -> dict[str, str]:
    """Reject foreign entries, links and modified stubs. Return hashes for change detection."""
    _check_tree(folder, manifest)
    return {name: pin or sha256_file(folder / name) for name, pin in manifest.items()}


class PublishResult(TypedDict):
    retained_old: bool
    cleanup_error: str | None


_RESTORE = ('Inspect and restore build.old/ to build/ to preserve the only previous build. '
            'Discard it intentionally only after verification.')


def atomic_publish(root: Path, manifest: Manifest, build: Callable[[Path], None],
                   validate: Callable[[Path], None]) -> PublishResult:
    """Build and validate a complete bundle in a dedicated, single-writer directory.

    Both callbacks receive build.new/ and must close all handles before returning.
    The validator raises on failure. No caller code runs between the two renames.
    """
    root = root.absolute()  # A callback changing cwd must never redirect cleanup.
    root.mkdir(parents=True, exist_ok=True)
    _check_path(root, True)
    live, stage, old = (root / name for name in ('build', 'build.new', 'build.old'))
    manifest = dict(manifest)

    def previous() -> dict[str, str] | None:
        if os.path.lexists(old):
            if not os.path.lexists(live):
                raise ValueError(_RESTORE)
            raise ValueError('Inspect build.old/ and move it aside or remove it only after verifying build/.')
        if os.path.lexists(live):
            return validate_live_tree(live, manifest)
        return None

    before = previous()
    if os.path.lexists(stage):
        raise ValueError('Inspect build.new/ and move it aside or remove it before rebuilding.')
    stage.mkdir()
    try:
        build(stage)
        staged = validate_live_tree(stage, manifest)
        validate(stage)
        if validate_live_tree(stage, manifest) != staged or previous() != before:
            raise ValueError('Preview changed during rebuild')
        if before is not None:
            live.rename(old)
        try:
            # Catch late files and stub edits without rehashing large archives while live is absent.
            if before is not None:
                _check_tree(old, manifest)
            stage.rename(live)
        except BaseException:
            if before is not None:
                try:
                    old.rename(live)
                except OSError as error:
                    raise RuntimeError(_RESTORE) from error
            raise
    except BaseException as error:
        # Never sweep a foreign file into cleanup, even when the builder failed.
        if os.path.lexists(stage):
            try:
                _check_tree(stage, manifest, partial=True)
                shutil.rmtree(stage)
            except (OSError, ValueError) as cleanup:
                error.add_note(ascii_text(f'Inspect retained build.new/: {cleanup}'))
        raise

    if before is not None:
        try:
            if validate_live_tree(old, manifest) != before:
                raise ValueError('Previous preview changed during publication')
            shutil.rmtree(old)
        except (OSError, ValueError) as error:
            warn(f'New build is live. Inspect retained build.old/: {error}')
            return {'retained_old': True, 'cleanup_error': ascii_text(error)}
    return {'retained_old': False, 'cleanup_error': None}
