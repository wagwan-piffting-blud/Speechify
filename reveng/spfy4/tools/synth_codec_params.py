"""Three-way read of the ScanSoft synth siblings: recover the codec's frame
geometry from constants that SCALE WITH SAMPLE RATE.

`synth_sibling_diff.py` established that 155mrf22 / 112mrf16 / 83swf11 are one
algorithm with different constants (.text 17% different, .data differing only in
the ASCII name). This tool reads the constants three at a time.

The logic: a decoder parameter that is a duration — frame length, hop, window,
filter memory — must be proportional to the sample rate, so the triple
(v22, v16, v11) will sit on a line through the origin against (22050, 16000,
11025). A parameter that is a bit allocation or a table dimension will NOT.
Ranking triples by how well they fit that proportionality separates the two
without needing to read a single instruction.

⚠ 83swf11 is a different coder FAMILY (`swf` vs `mrf`), so a triple that fits
22/16 but breaks at 11 is still evidence — it is reported separately rather than
discarded, because the `mrf` pair alone is the one that matters for Tom.

⚠ Equal-RVA comparison is only meaningful because the pairwise diff showed the
code did NOT shift wholesale (17% differing, longest run 286 B). If a future
sibling shows most of .text differing, this tool's premise is void.
"""
import argparse
import json
import sys
from pathlib import Path

import numpy as np

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

import pefile                                               # noqa: E402

DATA = Path(__file__).resolve().parent.parent / "data"
RS4 = Path(r"/home/wags/.wine/drive_c/Program Files (x86)/ScanSoft/RealSpeakSolov4/speech/components/synthesizer")

# name -> nominal sample rate. 83swf11 is 11.025 kHz by the family convention.
SIB = [("155mrf22", 22050.0), ("112mrf16", 16000.0), ("83swf11", 11025.0)]


def sections(p):
    pe = pefile.PE(str(p), fast_load=True)
    out = {}
    for s in pe.sections:
        nm = s.Name.rstrip(b"\x00").decode("ascii", "replace")
        out[nm] = (s.VirtualAddress, s.get_data())
    pe.close()
    return out


def u16_at(buf, i):
    return int(buf[i]) | (int(buf[i + 1]) << 8)


def fit_quality(vals, rates):
    """How well does v = k * rate hold? -> (k, max relative error)."""
    v = np.asarray(vals, float)
    r = np.asarray(rates, float)
    if np.any(v <= 0):
        return None, 1e9
    k = float((v * r).sum() / (r * r).sum())
    pred = k * r
    return k, float(np.max(np.abs(v - pred) / np.maximum(v, 1e-9)))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--lo", type=int, default=16, help="min constant value")
    ap.add_argument("--hi", type=int, default=8192, help="max constant value")
    ap.add_argument("--tol", type=float, default=0.06,
                    help="max relative error to call a triple rate-proportional")
    ap.add_argument("--top", type=int, default=40)
    a = ap.parse_args()

    sec = {n: sections(RS4 / f"synth_{n}.dll") for n, _ in SIB}
    names = [n for n, _ in SIB]
    rates = [r for _, r in SIB]

    txt = {n: sec[n][".text"][1] for n in names}
    rva = sec[names[0]][".text"][0]
    n_cmp = min(len(txt[n]) for n in names)
    print(f".text compared over {n_cmp:,} B at RVA 0x{rva:x}\n")

    arrs = {n: np.frombuffer(txt[n][:n_cmp], np.uint8) for n in names}
    diff_any = np.zeros(n_cmp, bool)
    for n in names[1:]:
        diff_any |= arrs[names[0]] != arrs[n]

    prop, mrf_only, other = [], [], []
    for i in range(0, n_cmp - 1):
        if not (diff_any[i] or diff_any[i + 1]):
            continue
        vals = [u16_at(txt[n], i) for n in names]
        if len(set(vals)) < 2:
            continue
        if not all(a.lo <= v <= a.hi for v in vals):
            continue
        k, err = fit_quality(vals, rates)
        rec = {"rva": rva + i, "vals": vals, "k": k, "err": err}
        if err <= a.tol:
            # a duration in samples => k is that duration in seconds
            rec["ms"] = 1000.0 * k
            prop.append(rec)
        else:
            k2, e2 = fit_quality(vals[:2], rates[:2])
            if e2 <= a.tol / 2:
                rec["k_mrf"], rec["err_mrf"], rec["ms_mrf"] = k2, e2, 1000.0 * k2
                mrf_only.append(rec)
            else:
                other.append(rec)

    print("=" * 78)
    print(f"RATE-PROPORTIONAL over all three  (rel err <= {a.tol})")
    print(f"  {'RVA':>10s} {'22050':>7s} {'16000':>7s} {'11025':>7s} "
          f"{'k=v/rate':>10s} {'ms':>8s} {'err':>7s}")
    prop.sort(key=lambda r: r["err"])
    for r in prop[:a.top]:
        v = r["vals"]
        print(f"  0x{r['rva']:08x} {v[0]:>7d} {v[1]:>7d} {v[2]:>7d} "
              f"{r['k']:>10.6f} {r['ms']:>8.3f} {r['err']:>7.4f}")
    print(f"  ({len(prop)} total)")

    print("\n" + "=" * 78)
    print(f"RATE-PROPORTIONAL for the mrf PAIR only (22 vs 16), breaks at 11")
    print(f"  {'RVA':>10s} {'22050':>7s} {'16000':>7s} {'11025':>7s} "
          f"{'k(mrf)':>10s} {'ms':>8s}")
    mrf_only.sort(key=lambda r: r["err_mrf"])
    for r in mrf_only[:a.top]:
        v = r["vals"]
        print(f"  0x{r['rva']:08x} {v[0]:>7d} {v[1]:>7d} {v[2]:>7d} "
              f"{r['k_mrf']:>10.6f} {r['ms_mrf']:>8.3f}")
    print(f"  ({len(mrf_only)} total)")

    # Arithmetic triples: v22 - v16 == v16 - v11. Frame geometry often steps
    # by a fixed block rather than tracking the rate exactly.
    print("\n" + "=" * 78)
    print("ARITHMETIC triples  (v22-v16 == v16-v11, step >= 8)")
    print(f"  {'RVA':>10s} {'22050':>7s} {'16000':>7s} {'11025':>7s} {'step':>7s}")
    ari = []
    for r in prop + mrf_only + other:
        v = r["vals"]
        if v[0] - v[1] == v[1] - v[2] and abs(v[0] - v[1]) >= 8:
            ari.append(r)
    ari.sort(key=lambda r: -abs(r["vals"][0] - r["vals"][1]))
    for r in ari[:a.top]:
        v = r["vals"]
        print(f"  0x{r['rva']:08x} {v[0]:>7d} {v[1]:>7d} {v[2]:>7d} "
              f"{v[0]-v[1]:>7d}")
    print(f"  ({len(ari)} total)")

    print("\n" + "=" * 78)
    print(".rdata COEFFICIENT TABLES")
    rd = {n: sec[n][".rdata"] for n in names}
    for n in names:
        r0, d = rd[n]
        print(f"  [{n}] RVA 0x{r0:x}  {len(d):,} B")
    m = min(len(d) for _, d in rd.values())
    r0 = rd[names[0]][0]

    # float32 plausibility: real coefficient tables have a narrow exponent band.
    for n in names:
        f = np.frombuffer(rd[n][1][:m // 4 * 4], "<f4")
        fin = np.isfinite(f)
        small = fin & (np.abs(f) < 1e6) & ((np.abs(f) > 1e-8) | (f == 0))
        print(f"  [{n}] as f32: {100.0*small.mean():.1f}% plausible, "
              f"range [{np.min(f[small]):.4g}, {np.max(f[small]):.4g}]")
    a0 = np.frombuffer(rd[names[0]][1][:m // 4 * 4], "<f4")
    a1 = np.frombuffer(rd[names[1]][1][:m // 4 * 4], "<f4")
    print(f"\n  first 12 f32, 155mrf22: " +
          " ".join(f"{x:.5g}" for x in a0[:12]))
    print(f"  first 12 f32, 112mrf16: " +
          " ".join(f"{x:.5g}" for x in a1[:12]))
    i16a = np.frombuffer(rd[names[0]][1][:m // 2 * 2], "<i2")
    i16b = np.frombuffer(rd[names[1]][1][:m // 2 * 2], "<i2")
    print(f"  first 16 i16, 155mrf22: " + " ".join(f"{x:6d}" for x in i16a[:16]))
    print(f"  first 16 i16, 112mrf16: " + " ".join(f"{x:6d}" for x in i16b[:16]))

    # Where does .rdata stop differing? That boundary is the end of the
    # rate-specific tables and the start of shared constants/strings.
    da = np.frombuffer(rd[names[0]][1][:m], np.uint8)
    db = np.frombuffer(rd[names[1]][1][:m], np.uint8)
    d = da != db
    win = 256
    nb = m // win
    frac = d[:nb * win].reshape(nb, win).mean(axis=1)
    hot = np.flatnonzero(frac > 0.25)
    if len(hot):
        print(f"\n  rate-specific region (>25% differing per 256 B window): "
              f"0x{r0 + hot[0]*win:x} .. 0x{r0 + (hot[-1]+1)*win:x} "
              f"({(hot[-1]+1-hot[0])*win/1024:.1f} KB of {m/1024:.1f} KB)")
        gaps = np.flatnonzero(np.diff(hot) > 1)
        print(f"  {len(gaps)+1} contiguous block(s) in that region")
        s = hot[0]
        for g in list(gaps) + [len(hot) - 1]:
            e = hot[g]
            print(f"    0x{r0+s*win:08x} .. 0x{r0+(e+1)*win:08x}  "
                  f"{(e+1-s)*win:,} B")
            if g + 1 < len(hot):
                s = hot[g + 1]

    out = {"proportional": prop[:200], "mrf_only": mrf_only[:200],
           "arithmetic": [r["vals"] + [r["rva"]] for r in ari[:200]]}
    p = DATA / "synth_codec_params.json"
    p.write_text(json.dumps(out, indent=1), encoding="utf-8")
    print(f"\nwrote {p}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
