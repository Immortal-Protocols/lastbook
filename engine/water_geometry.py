"""Versioned delta storage for water outlines. Other water tables keep their schema."""

from array import array
from struct import iter_unpack


KEY = 'geometry_encoding'
LEGACY = 'int32-delta-v1'
COMPACT = 'zigzag-delta-v1'


def encoding(db):
    """Existing files have no encoding marker. Read a marker from each open water database."""
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='meta'").fetchone():
        return LEGACY
    row = db.execute('SELECT value FROM meta WHERE key=?', (KEY,)).fetchone()
    value = LEGACY if row is None else row[0]
    if value not in (LEGACY, COMPACT):
        raise ValueError(f'Unsupported water geometry encoding: {value!r}')
    return value


def pack(blob):
    """Encode each little-endian signed 32-bit delta as a ZigZag unsigned varint."""
    out = bytearray()
    for signed, in iter_unpack('<i', blob):
        value = (signed << 1) ^ (signed >> 31)
        while value >= 128:
            out.append((value & 127) | 128)
            value >>= 7
        out.append(value)
    return bytes(out)


def unpack(blob):
    """Restore the legacy integer stream. Reject overflow, truncation and invalid ring counts."""
    if not isinstance(blob, bytes):
        raise ValueError('Water geometry must be stored as a BLOB')
    values = array('i')
    number = shift = 0
    for byte in blob:
        if shift == 28 and byte >= 16:
            raise ValueError('Water geometry varint exceeds 32 bits')
        number |= (byte & 127) << shift
        if byte & 128:
            shift += 7
        else:
            values.append((number >> 1) ^ -(number & 1))
            number = shift = 0
    if shift or not values or not 0 <= values[0] < len(values):
        raise ValueError('Invalid water geometry part count')
    offset = 1
    for _ in range(values[0]):
        if offset >= len(values) or values[offset] < 0:
            raise ValueError('Invalid water geometry ring length')
        offset += 1 + 2 * values[offset]
    if offset != len(values):
        raise ValueError('Invalid water geometry point count')
    return values.tobytes()


def rows_as_legacy(rows):
    """Decode the last column of geometry query rows for the existing renderer and merge key."""
    for *fields, blob in rows:
        try:
            geometry = unpack(blob)
        except ValueError:
            continue   # A damaged outline must not take out the rest of the tile.
        yield (*fields, geometry)
