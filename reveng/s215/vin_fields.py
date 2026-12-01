"""Unit-table field distributions and chunk inventory of voices, side by side: which fields a build left flat.
  python vin_fields.py VOICE_DIR [VOICE_DIR ...]"""
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, "/home/wags/Documents/Speechify/reveng/spfy4/tools/voicebuild")
import vb_vin as V  # noqa: E402

for vd in sys.argv[1:]:
    vin = next(Path(vd).glob("*.vin"))
    r = V.Riff(V.read_encoded(vin))
    ver, data = V.unit_version(r)
    stride = V.UNIT_LAYOUT[ver]["size"]
    n = len(data) // stride
    raw = np.frombuffer(data, np.uint8, n * stride).reshape(n, stride)
    print(f"\n== {vin}  unit version {ver}, {n} units, {stride} B/unit")
    for name, o, sz in V.UNIT_FIELDS[ver]:
        if name == "uid":
            continue
        v = raw[:, o].astype(np.int64) if sz == 1 else raw[:, o:o + sz].copy().view(f"<u{sz}").ravel().astype(np.int64)
        vals, cnt = np.unique(v, return_counts=True)
        top = sorted(zip(cnt, vals), reverse=True)[:5]
        print(f"   {name:18} distinct {len(vals):6}  min {v.min():6} med {int(np.median(v)):6} max {v.max():6}   top: "
              + ", ".join(f"{val}:{c / n:.1%}" for c, val in top))
    chunks = []
    for attr in ("chunks", "top", "items"):
        if hasattr(r, attr):
            try:
                chunks = [(t.decode("latin-1") if isinstance(t, bytes) else str(t), len(b)) for t, b in
                          (getattr(r, attr).items() if hasattr(getattr(r, attr), "items") else getattr(r, attr))]
                break
            except Exception:
                continue
    if chunks:
        print("   chunks: " + "  ".join(f"{t}:{s}" for t, s in chunks))
