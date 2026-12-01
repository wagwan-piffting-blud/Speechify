"""Unpack real `codsb` frames and prove the layout is right BEFORE writing DSP.

Chain established from `synth_155mrf22.dll`:

    FUN_1000ec90   explode nbytes into bits, LSB-FIRST within each byte
    FUN_1000ed30   each field = sum(bit[j] << j), LSB-first, widths from
                   (ushort *)(&DAT_10012034 + (lpc_order - 15) * 0x70)
    FUN_1000e190   4 subframes x 80 samples = 320 samples/frame, ACELP

Order-15 variant: 25 fields, 224 bits = **28 bytes exactly**, and
RS4 codsb is 60,545,984 - 41,176 header = 60,504,808 = 28 * 2,160,886 with
zero remainder.

## Why this is falsifiable rather than a story

Unpacking ANY byte stream with ANY layout produces numbers. What separates a
correct layout from a wrong one is that the fields must behave like what they
claim to be:

    LSF fields (the 5 leading 8-bit fields)  encode the spectral envelope, which
        evolves slowly -> STRONG frame-to-frame autocorrelation
    pulse position fields (20-bit)           are an algebraic codebook index ->
        essentially WHITE, autocorrelation ~ 0
    gain fields (6-bit, 8-bit)               in between
    pitch lag (9-bit, subframes 0 and 2)     bounded and autocorrelated
    delta lag (5-bit, subframes 1 and 3)     narrow, centred

So the test is: leading fields autocorrelated, position fields not. A WRONG
frame size destroys frame alignment and must flatten the leading fields'
autocorrelation toward zero -- that is the control, and it is run automatically
at +/-1 byte and at a shifted origin.

⚠ A field being autocorrelated does not prove it is specifically an LSF. It
proves the layout is frame-aligned and that field is slowly varying, which is
all this step claims. The DSP has to earn the rest.
"""
import argparse
import json
import sys
from pathlib import Path

import numpy as np

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

DATA = Path(__file__).resolve().parent.parent / "data"

CODSB = {
    "RS4": r"/home/wags/.wine/drive_c/Program Files (x86)/ScanSoft/RealSpeakSolov4/speech/components/data/vf_tom_full_155mrf22_270_06.dat",
    "NextUp": r"/home/wags/.wine/drive_c/Program Files (x86)/NextUp-ScanSoft/speech/components/data/vf_tom_full_155mrf22_270_06.dat",
}
HDR = 41176                      # header+TOC size, from +0x7c
W15 = [8, 8, 8, 8, 8,
       9, 8, 5, 20, 6,
       5, 8, 5, 20, 6,
       9, 8, 5, 20, 6,
       5, 8, 5, 20, 6]
FRAME_SAMPLES = 320


def unpack(body, widths, fbytes, nframes, skip=0):
    """-> (nframes, nfields) int array, LSB-first bit order throughout."""
    need = nframes * fbytes
    seg = np.frombuffer(body[skip:skip + need], np.uint8)
    n = len(seg) // fbytes
    seg = seg[:n * fbytes].reshape(n, fbytes)
    bits = np.unpackbits(seg, axis=1, bitorder="little")
    out = np.zeros((n, len(widths)), np.int64)
    p = 0
    for i, w in enumerate(widths):
        chunk = bits[:, p:p + w].astype(np.int64)
        out[:, i] = (chunk * (1 << np.arange(w))).sum(axis=1)
        p += w
    return out


def r1(x):
    """Frame-to-frame lag-1 autocorrelation of one field."""
    a = x.astype(np.float64)
    a = a - a.mean()
    d = (a * a).sum()
    if d <= 1e-9:
        return 0.0
    return float((a[:-1] * a[1:]).sum() / d)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--frames", type=int, default=400000)
    ap.add_argument("--file", default="RS4")
    a = ap.parse_args()

    bits = sum(W15)
    fbytes = bits // 8
    assert bits % 8 == 0, bits
    p = Path(CODSB[a.file])
    raw = p.read_bytes()
    body = raw[HDR:]
    print(f"[{a.file}] {p.name}")
    print(f"  file {len(raw):,} B   header {HDR:,}   body {len(body):,} B")
    print(f"  order-15 layout: {len(W15)} fields, {bits} bits = {fbytes} B/frame")
    q, rem = divmod(len(body), fbytes)
    print(f"  body / {fbytes} = {q:,} frames, remainder {rem}"
          f"{'   <== EXACT' if rem == 0 else ''}")
    if rem == 0:
        secs = q * FRAME_SAMPLES / 22050.0
        print(f"  => {secs/3600:.2f} h of inventory at 22.05 kHz")

    nf = min(a.frames, q)
    v = unpack(body, W15, fbytes, nf)
    print(f"\n  unpacked {v.shape[0]:,} frames x {v.shape[1]} fields")

    role = (["LSF"] * 5 +
            sum([[f"sf{s} lag", f"sf{s} pgain", f"sf{s} sign",
                  f"sf{s} pos", f"sf{s} gain"] for s in range(4)], []))
    print(f"\n  {'#':>3s}{'bits':>6s}{'role':>12s}{'distinct':>10s}"
          f"{'min':>8s}{'max':>9s}{'mean':>10s}{'r1':>8s}")
    rows = []
    for i, w in enumerate(W15):
        col = v[:, i]
        d = {"i": i, "bits": w, "role": role[i],
             "distinct": int(len(np.unique(col))), "min": int(col.min()),
             "max": int(col.max()), "mean": float(col.mean()), "r1": r1(col)}
        rows.append(d)
        print(f"  {i:>3d}{w:>6d}{role[i]:>12s}{d['distinct']:>10d}"
              f"{d['min']:>8d}{d['max']:>9d}{d['mean']:>10.1f}{d['r1']:>8.3f}")

    lsf = float(np.mean([r["r1"] for r in rows[:5]]))
    pos = float(np.mean([r["r1"] for r in rows if r["role"].endswith("pos")]))
    print(f"\n  mean r1  LSF fields {lsf:+.3f}   position fields {pos:+.3f}")

    print("\n" + "=" * 78)
    print("CONTROL — the same unpack at WRONG frame sizes and a shifted origin")
    print(f"  {'variant':<22s}{'LSF r1':>9s}{'pos r1':>9s}")
    ctrl = {}
    for nm, fb, sk in ((f"{fbytes-1} B/frame", fbytes - 1, 0),
                       (f"{fbytes+1} B/frame", fbytes + 1, 0),
                       (f"{fbytes} B, skip 1", fbytes, 1),
                       (f"{fbytes} B, skip 13", fbytes, 13)):
        vv = unpack(body, W15, fb, min(nf, 200000), skip=sk)
        if vv.shape[0] < 100:
            continue
        l = float(np.mean([r1(vv[:, i]) for i in range(5)]))
        pp = float(np.mean([r1(vv[:, i]) for i in (8, 13, 18, 23)]))
        ctrl[nm] = {"lsf_r1": l, "pos_r1": pp}
        print(f"  {nm:<22s}{l:>+9.3f}{pp:>+9.3f}")

    print("\n" + "=" * 78)
    print("PRE-REGISTERED READ")
    worst = max((c["lsf_r1"] for c in ctrl.values()), default=0.0)
    print(f"  correct layout LSF r1 {lsf:+.3f} vs best CONTROL {worst:+.3f}")
    if lsf > 0.5 and lsf > worst + 0.25 and abs(pos) < 0.15:
        verd = ("LAYOUT CONFIRMED — leading fields are strongly autocorrelated, "
                "position fields are white, and every misaligned control "
                "collapses. Frame geometry and bit order are right.")
    elif lsf <= worst + 0.10:
        verd = ("LAYOUT NOT CONFIRMED — a misaligned control scores as well, so "
                "the autocorrelation is not evidence of frame alignment.")
    else:
        verd = "PARTIAL — reported as-is, do not build DSP on it yet."
    print(f"\n  >>> {verd}")

    out = {"file": a.file, "frame_bytes": fbytes, "frames": int(q),
           "remainder": int(rem), "fields": rows, "control": ctrl}
    op = DATA / f"codsb_unpack_{a.file}.json"
    op.write_text(json.dumps(out, indent=1), encoding="utf-8")
    print(f"\nwrote {op}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
