#!/usr/bin/env python3
"""Read the ckls word-anchor table and show every entry for a given word.

"near" plays as `n ao r th iy` cut from "northeast" -- ten units where the
word needs six, in one contiguous run. That shape is an ANCHOR: spfy_synth
expands a multi-uid anchor across its whole half-phone span, OVERWRITING the
per-half-phone picks the DP made. So the question is what uid span the anchor
carries, and whether that span is the word it claims.
"""
import struct
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
T = Path(r"/home/wags/Documents/Speechify/reveng/spfy4/tools")
for p in (T, T / "wayback", T / "voicebuild"):
    sys.path.insert(0, str(p))
import vb_vin as V
from vb_uidsrc import Src

WANT = [w.lower() for w in (sys.argv[1:] or ["near"])]
VOICE = "crsmaraP10"
d = Path(r"/home/wags/Documents/Speechify/reveng/en-US") / VOICE
riff = V.Riff(V.read_encoded(d / f"{VOICE}.vin"))
ck = riff.get(b"ckls")
cx = riff.get(b"cklx")
print(f"ckls {len(ck):,} bytes   cklx {len(cx):,} bytes")

# cklx is the index: fixed-size records pointing into the ckls string blob.
# Probe the record size by finding one that makes the offsets monotonic.
for rec in (8, 12, 16, 20):
    n = len(cx) // rec
    offs = [struct.unpack_from("<I", cx, i * rec)[0] for i in range(min(n, 64))]
    if all(0 <= a <= len(ck) for a in offs) and offs == sorted(offs):
        print(f"  cklx record size looks like {rec} ({n:,} entries)")
        break
else:
    rec = None
    print("  could not infer cklx record size")

src = Src(VOICE, tg=r"/home/wags/ctmp/donnast2_tg8_arpacanon_flat")

# ckls is a blob of NUL-terminated names; scan it and report hits with the
# bytes that follow, so the span encoding is visible rather than assumed.
blob = bytes(ck)
i = 0
hits = 0
while i < len(blob) and hits < 12:
    j = blob.find(b"\x00", i)
    if j < 0:
        break
    s = blob[i:j].decode("latin-1", "replace")
    if s.lower() in WANT:
        tail = blob[j + 1:j + 13]
        vals = struct.unpack_from("<III", tail) if len(tail) >= 12 else ()
        print(f"\n  offset {i}: {s!r}  next 12 bytes {tail.hex()}")
        print(f"    as 3x u32: {vals}")
        for v in vals:
            if 0 <= v < src.n:
                w = src.where(v)
                nm = src.names.get(int(src.pc[v]))
                if w:
                    print(f"      uid {v}: phone {nm} in {w[0]} @ "
                          f"{w[1]/1000:.2f}s")
        hits += 1
    i = j + 1
print(f"\n  {hits} occurrence(s) of {WANT} in the ckls blob")
