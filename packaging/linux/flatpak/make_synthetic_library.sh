#!/usr/bin/env bash
# A small synthetic library for the Flatpak smoke tests, so they need no published pack: app/tests/fixture.py's made-up
# library, with a real AV1 video (made with the runtime's own GStreamer) in place of its patterned videos/a.mp4, and a real
# one-page PDF in place of documents/s.pdf, holding the text its search index has ("boil water for one minute").
#   bash packaging/linux/flatpak/make_synthetic_library.sh DEST          # makes DEST/LastbookData
# Needs python3 and the installed org.lastbook.Lastbook Flatpak (for gst-launch-1.0 and its AV1 encoder).
set -euo pipefail
APP=org.lastbook.Lastbook
DEST="$(realpath -m "${1:?where to make LastbookData}")"
ROOT="$(dirname "$(dirname "$(dirname "$(dirname "$(realpath "$0")")")")")"
[ -e "$DEST/LastbookData" ] && { echo "$DEST/LastbookData already exists" >&2; exit 1; }
DATA="$(cd "$ROOT" && python3 -I -B -c 'import sys; sys.path.insert(0, "app/tests"); import fixture; print(fixture.ensure())')"
mkdir -p "$DEST"
cp -a "$DATA" "$DEST/LastbookData"
LIB="$DEST/LastbookData/library-data"

# A one-page PDF with the text the fixture's search index holds for documents/s.pdf (page 1)
python3 -I -B - "$LIB/documents/s.pdf" <<'PY'
import sys
text = 'Boil water for one minute.'
content = f'BT /F1 24 Tf 72 700 Td ({text}) Tj ET'.encode()
objs = [b'<< /Type /Catalog /Pages 2 0 R >>', b'<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
        b'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>',
        b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>',
        b'<< /Length %d >>\nstream\n' % len(content) + content + b'\nendstream']
out, offsets = bytearray(b'%PDF-1.4\n'), []
for n, body in enumerate(objs, 1):
    offsets.append(len(out))
    out += b'%d 0 obj\n' % n + body + b'\nendobj\n'
xref = len(out)
out += b'xref\n0 %d\n0000000000 65535 f \n' % (len(objs) + 1) + b''.join(b'%010d 00000 n \n' % o for o in offsets)
out += b'trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n' % (len(objs) + 1, xref)
open(sys.argv[1], 'wb').write(out)
PY

# Ten seconds of a moving test picture, AV1 in MP4 (most of the published library's first-aid videos are AV1)
rm -f "$LIB/videos/a.mp4"
flatpak run --filesystem="$LIB/videos" --command=gst-launch-1.0 $APP -q \
  videotestsrc num-buffers=250 pattern=ball ! video/x-raw,width=640,height=360,framerate=25/1 ! svtav1enc ! av1parse ! mp4mux \
  ! filesink location="$LIB/videos/a.mp4"

# The catalog's sizes for the two replaced files
python3 -I -B - "$LIB" <<'PY'
import json, sys
from pathlib import Path
lib = Path(sys.argv[1])
recs = json.loads((lib / 'catalog.json').read_text(encoding='utf-8'))
for r in recs:
    r['bytes'] = (lib / r['path']).stat().st_size
(lib / 'catalog.json').write_text(json.dumps(recs), encoding='utf-8')
PY
echo "$DEST/LastbookData"
