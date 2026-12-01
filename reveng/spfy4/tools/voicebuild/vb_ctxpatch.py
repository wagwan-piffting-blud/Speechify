#!/usr/bin/env python3
"""Recompute `phone_ctx[4]` from the unit table, including the 0xFF sentinel.

tom and jill carry **47 distinct** values in each context byte with `max 255`;
ours carry **45, max 45**. 0xFF is the "no neighbour" marker -- `ccos_cell_
signed` reads it as a signed -1, which wraps to the previous row's last column
-- so at a phrase edge the vendor scores "there is nothing here" and we score
"there is a pau here". `vb_build1.feat_at()` returns `pau_feat` out of range,
so the sentinel can never be written by the builder.

⭐ THIS NEEDS NO CORPUS. A phone is two half-phone units, so the neighbouring
phones sit at uid -4, -2, +2, +4 -- the same offsets `spfy_anchor_ctx4_build`
walks for v100005 (`loff={4,2}`, `roff={2,4}`) -- and a neighbour is absent
exactly when it leaves the unit table or crosses into another `file_idx`. Both
are in the VIN already, so this is a field PATCH, not a rebuild.

⚠ VALIDATE BEFORE WRITING. `--validate tom` runs the identical recomputation
against a voice whose bytes the vendor wrote, and reports agreement. If the
rule cannot reproduce tom's own stored context -- including WHERE his 255s
are -- then it is the wrong rule and no voice should be patched with it.

    python vb_ctxpatch.py --validate tom
    python vb_ctxpatch.py --voice donnaf0t --out <dir> --name donnactx
"""
import argparse
import os
import shutil
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, HERE)

import vb_vin as V      # noqa: E402
import vb_listen as L   # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

# phone_ctx[0..3] = the phone at these UID deltas. Two half-phones per phone,
# so phone -2,-1,+1,+2 are uid -4,-2,+2,+4.
DELTAS = (-4, -2, 2, 4)
SENTINEL = 255


def load(name):
    d = L.VOICES[name]
    raw_bytes = V.read_encoded(d / f"{name}.vin")
    riff = V.Riff(raw_bytes)
    ver, ud = V.unit_version(riff)
    lay = V.UNIT_LAYOUT[ver]
    stride = lay["size"]
    n = len(ud) // stride
    raw = np.frombuffer(ud, dtype=np.uint8, count=n * stride).reshape(n, stride)
    off = dict((f[0], f[1]) for f in V.UNIT_FIELDS[ver])
    return d, riff, ver, lay, raw, off


def recompute(raw, off, lay):
    """(n,4) predicted phone_ctx from phone_center + file_idx."""
    n = len(raw)
    pc = raw[:, off["phone_center"]].astype(np.int16)
    fi = (raw[:, off["file_idx"]].astype(np.int32)
          | (raw[:, off["file_idx"] + 1].astype(np.int32) << 8))
    out = np.full((n, 4), SENTINEL, dtype=np.uint8)
    idx = np.arange(n)
    for k, dlt in enumerate(DELTAS):
        j = idx + dlt
        ok = (j >= 0) & (j < n)
        jj = np.clip(j, 0, n - 1)
        ok &= (fi[jj] == fi)
        out[ok, k] = pc[jj[ok]].astype(np.uint8)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--validate", default=None,
                    help="voice whose stored phone_ctx is the ground truth")
    ap.add_argument("--voice", default=None)
    ap.add_argument("--out", default=None)
    ap.add_argument("--name", default=None)
    a = ap.parse_args()

    target = a.validate or a.voice
    if not target:
        print("pass --validate <voice> or --voice <voice>")
        return 2
    _d, riff, ver, lay, raw, off = load(target)
    stored = raw[:, off["phone_ctx"]:off["phone_ctx"] + 4]
    pred = recompute(raw, off, lay)

    print(f"{target}: v{ver}, {len(raw):,} units")
    print(f"{'byte':>6s}{'agree':>9s}{'stored 255':>12s}{'pred 255':>10s}"
          f"{'255 agree':>11s}")
    for k in range(4):
        s, p = stored[:, k], pred[:, k]
        agree = float(np.mean(s == p))
        s255, p255 = (s == SENTINEL), (p == SENTINEL)
        both = float(np.mean(s255 & p255) / max(np.mean(s255), 1e-12)) \
            if s255.any() else float("nan")
        print(f"{k:>6d}{agree:>8.1%}{np.mean(s255):>11.2%}"
              f"{np.mean(p255):>10.2%}{both:>10.1%}")

    if a.validate:
        ok = float(np.mean(stored == pred))
        print(f"\noverall agreement {ok:.2%}")
        # Split INTERIOR from BOUNDARY. If the neighbour rule is right and
        # only the out-of-range convention differs, interior agreement is
        # ~100% and the whole disagreement is the boundary. If interior is
        # also poor, the neighbour relation itself is wrong.
        interior = pred != SENTINEL
        for k in range(4):
            m = interior[:, k]
            if not m.any():
                continue
            ai = float(np.mean(stored[m, k] == pred[m, k]))
            print(f"  byte {k}: interior agreement {ai:6.1%} "
                  f"over {int(m.sum()):,} units")
        # What does the vendor put where we would put a sentinel?
        for k in (0,):
            m = ~interior[:, k]
            if m.any():
                vals, cnt = np.unique(stored[m, k], return_counts=True)
                top = sorted(zip(cnt, vals), reverse=True)[:5]
                print(f"  byte {k}: at our boundary the vendor stores "
                      + ", ".join(f"{int(v)}x{int(c):,}" for c, v in top))
        print("A rule that cannot reproduce the vendor's own bytes is the "
              "wrong rule.\nThe `255 agree` column is the one that matters "
              "here: it is what we\ncurrently never write.")
        return 0

    if not a.name:
        print("\nreport only -- pass --name and --out to write")
        return 0

    out_raw = raw.copy()
    out_raw[:, off["phone_ctx"]:off["phone_ctx"] + 4] = pred
    unit = riff.get(b"unit")
    subs = V.split_chunks(unit, 0, len(unit))
    newsub = [(t, out_raw.tobytes() if t == b"data" else b, p)
              for t, b, p in subs]
    assert riff.set(b"unit", V.join_chunks(newsub))

    d = L.VOICES[target]
    outdir = os.path.join(a.out or str(d.parent), a.name)
    os.makedirs(outdir, exist_ok=True)
    V.write_encoded(os.path.join(outdir, f"{a.name}.vin"), riff.to_bytes())
    for src_ext, dst_ext in ((f"{target}8.vdb", f"{a.name}8.vdb"),
                             (f"{target}.vcf", f"{a.name}.vcf"),
                             (f"{target}.keys", f"{a.name}.keys")):
        src = d / src_ext
        if not src.is_file():
            continue
        dst = os.path.join(outdir, dst_ext)
        if os.path.exists(dst):
            os.remove(dst)
        try:
            os.link(str(src), dst)
        except OSError:
            shutil.copy2(str(src), dst)

    L.VOICES = L.discover()
    _d2, _r2, _v2, _l2, raw2, off2 = load(a.name)
    diff = np.where((raw2 != raw).any(axis=0))[0]
    want = set(range(off["phone_ctx"], off["phone_ctx"] + 4))
    extra = sorted(set(diff.tolist()) - want)
    print(f"\n  readback: columns differing {sorted(diff.tolist())} "
          f"(expected {sorted(want)})")
    print("  " + ("OK -- only phone_ctx changed" if not extra
                  else f"⚠ ALSO CHANGED: {extra}"))
    print(f"\n-> {outdir}")
    return 0 if not extra else 1


if __name__ == "__main__":
    sys.exit(main())
