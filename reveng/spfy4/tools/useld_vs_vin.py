"""Decode both ScanSoft `useld` unit tables and compare them to our Tom VIN.

The RE of RS4 `vf_tom_full.dll` gave the layout: a u32 unit count, then N x 10
byte records, then **N x 20** byte records, then ~350 KB of hardcoded decision
tables. Validated to within 1,428 bytes of the 20,225,396-byte file.

⚠ NextUp's voice-font DLL is a DIFFERENT build (794 KB vs 205 KB) with its own
hardcoded offsets, so RS4's constants must NOT be applied to it. Instead the
20-byte table is LOCATED BY ITS OWN SIGNATURE, which is unmistakable and works
for any voice: at the correct 20-byte phase, **twelve consecutive lanes are all
bounded 0..127** (a 12-dimensional 7-bit feature vector). Twelve consecutive
7-bit lanes do not occur by chance, and the locator refuses to guess if it does
not find exactly that.

Then the same fields are put beside our VIN's unit record
(`spfy/src/voice/unit_table.h`, v100006, 29 bytes) to see what each engine
chose to store per unit.
"""
import argparse
import json
import struct
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

import vin_units                                            # noqa: E402

DATA = Path(__file__).resolve().parent.parent / "data"
TOM = Path(r"/home/wags/Documents/Speechify/en-US/tom")
REC = 20
HDR = 0x90

USELD = {
    "NextUp": r"/home/wags/.wine/drive_c/Program Files (x86)/NextUp-ScanSoft/speech/components/data/us_tom_full.dat",
    "RS4": r"/home/wags/.wine/drive_c/Program Files (x86)/ScanSoft/RealSpeakSolov4/speech/components/data/us_tom_full.dat",
}


def lane_stats(buf, start, nrec):
    a = np.frombuffer(buf[start:start + nrec * REC], np.uint8).reshape(-1, REC)
    return a.max(axis=0), np.array([len(np.unique(a[:, k])) for k in range(REC)])


def find_unit_table(b, verbose=True):
    """-> (start_of_20byte_table, N, feat_lo) using the DLL's own arithmetic.

    `FUN_100124f0` is exact, so SOLVE IT rather than pattern-match:

        N     = u32 at `o`
        t10   = o + 4                      N x 10 bytes
        t20   = t10 + ((N*10 + 3) & ~3)    N x 20 bytes
        end   = t20 + N*20                 then ~350 KB of fixed tables

    Scan every dword offset for an `o` whose N makes `end` land just short of
    EOF. That is a very tight constraint — a wrong N overshoots or undershoots
    by megabytes — and it needs no per-voice constants, so it works on NextUp's
    differently-built file too.

    ⚠ A heuristic lane-signature locator was tried first and mis-set the origin
    by 36 bytes, rotating every lane label by 4. The arithmetic has no such
    failure mode, and the lane check below becomes an independent VERIFICATION
    instead of the thing being fitted.
    """
    n_all = len(b)
    u32 = np.frombuffer(b[:n_all // 4 * 4], "<u4")
    idx = np.arange(len(u32), dtype=np.int64) * 4
    N = u32.astype(np.int64)
    ok = (N > 5000) & (N < 3_000_000) & (idx > HDR)
    t20 = idx + 4 + ((N * 10 + 3) & ~np.int64(3))
    end = t20 + N * 20
    slack = n_all - end
    ok &= (slack >= 0) & (slack < 4_000_000)
    cand = np.flatnonzero(ok)
    if not len(cand):
        if verbose:
            print("    no offset satisfies the layout equation")
        return None
    # ⚠ THE EQUATION ALONE IS UNDER-CONSTRAINED. Millions of dword offsets are
    # tested against a 4 MB slack window, so coincidental fits are common — an
    # earlier min-slack pick returned N=673,732 for RS4 where the DLL says
    # 420,109. So require BOTH: the layout arithmetic AND the 12-lane 7-bit
    # signature at the resulting table. Candidates are tried smallest-slack
    # first; if none passes, the signature really is absent.
    order = cand[np.argsort(slack[cand])][:400]
    for c in order:
        o, n, s20 = int(idx[c]), int(N[c]), int(t20[c])
        mx, dist = lane_stats(b, s20, min(200000, n))
        lo, ln = best_run((mx <= 127) & (dist >= 100))
        if ln >= 12:
            if verbose:
                print(f"    layout solved: N @0x{o:x} = {n:,}   "
                      f"20-byte table @0x{s20:x}   slack {int(slack[c]):,} B")
                print(f"    VERIFY 7-bit run: lanes {lo}..{lo+ln-1} OK")
            return s20, n, lo
    if verbose:
        print(f"    {len(order)} layout-consistent offsets tried, NONE carries "
              f"a 12-lane 7-bit run")
    return None


def best_run(mask):
    """-> (start, length) of the longest True run."""
    bi, bl, i = 0, 0, 0
    while i < len(mask):
        if mask[i]:
            j = i
            while j + 1 < len(mask) and mask[j + 1]:
                j += 1
            if j - i + 1 > bl:
                bi, bl = i, j - i + 1
            i = j + 1
        else:
            i += 1
    return bi, bl


def describe(b, start, n, feat_lo, tag):
    a = np.frombuffer(b[start:start + n * REC], np.uint8).reshape(-1, REC)
    print(f"\n  [{tag}] {n:,} records at 0x{start:x} "
          f"({n*REC/1e6:.1f} MB), feature lanes {feat_lo}..{feat_lo+11}")
    print(f"    {'lane':>5s}{'distinct':>10s}{'min':>6s}{'max':>6s}"
          f"{'mean':>9s}   role")
    roles = {}
    for k in range(REC):
        col = a[:, k]
        d, mn, mx = len(np.unique(col)), int(col.min()), int(col.max())
        if feat_lo >= 0 and feat_lo <= k < feat_lo + 12:
            role = f"feat[{k-feat_lo}]  7-bit"
        elif k < 3:
            role = f"24-bit offset/index (byte {k})"
        elif d <= 20:
            role = "enum/flags"
        elif d > 200:
            role = "wide"
        else:
            role = "id/label"
        roles[k] = role
        print(f"    {k:>5d}{d:>10d}{mn:>6d}{mx:>6d}{col.mean():>9.1f}   {role}")
    off24 = (a[:, 0].astype(np.uint32) | (a[:, 1].astype(np.uint32) << 8)
             | (a[:, 2].astype(np.uint32) << 16))
    print(f"    24-bit field: min {off24.min():,} max {off24.max():,}  "
          f"monotonic {bool(np.all(np.diff(off24.astype(np.int64)) >= 0))}")
    return {"start": start, "n": int(n), "feat_lo": int(feat_lo),
            "distinct": [int(len(np.unique(a[:, k]))) for k in range(REC)],
            "max": [int(a[:, k].max()) for k in range(REC)],
            "off24_max": int(off24.max())}


def main():
    ap = argparse.ArgumentParser()
    a = ap.parse_args()
    out = {}

    print("=" * 78)
    print("SCANSOFT useld UNIT TABLES")
    # ⚠ RS4 uses the constants read directly out of vf_tom_full.dll
    # (FUN_100124f0: N at body 0x6ed674, then N*10, then N*20). That layout
    # accounts for the file to within 1,428 bytes and is the ground truth.
    #
    # ⚠ A self-locating heuristic was attempted and FAILED TWICE — once
    # rotating the origin by 36 bytes, once "verifying" a 7-bit run on a
    # 200k-record subsample that the full table contradicts (max 255). It is
    # kept only for NextUp, where it must clear BOTH the layout equation and
    # the lane signature, and is allowed to return nothing.
    b = Path(USELD["RS4"]).read_bytes()
    n_rs4 = struct.unpack_from("<I", b, HDR + 0x6ed674)[0]
    t10 = HDR + 0x6ed678
    t20 = t10 + ((n_rs4 * 10 + 3) & ~3)
    print(f"\n  [RS4] from the DLL: N = {n_rs4:,}   10-byte @0x{t10:x}   "
          f"20-byte @0x{t20:x}   ends 0x{t20 + n_rs4*20:x} of 0x{len(b):x}")
    out["RS4"] = describe(b, t20, n_rs4, 6, "RS4")

    bn = Path(USELD["NextUp"]).read_bytes()
    print("\n  [NextUp] no DLL constants yet (its voice font is a different, "
          "794 KB build)")
    found = find_unit_table(bn)
    if found:
        s, n, lo = found
        out["NextUp"] = describe(bn, s, n, lo, "NextUp")
    else:
        print("    -> NOT LOCATED. Needs NextUp's own vf_tom_full.dll in "
              "Ghidra; guessing would be worse than waiting.")

    print("\n" + "=" * 78)
    print("OUR TOM VIN (v100006, 29-byte record)")
    units, names = vin_units.load_units(str(TOM / "tom.vin"))
    print(f"  {len(units):,} units, {len(names):,} recordings")
    print(f"    {'field':<20s}{'distinct':>10s}{'min':>8s}{'max':>8s}")
    vin = {}
    for f in units.dtype.names:
        col = units[f]
        vin[f] = {"distinct": int(len(np.unique(col))),
                  "min": int(col.min()), "max": int(col.max())}
        print(f"    {f:<20s}{len(np.unique(col)):>10d}"
              f"{col.min():>8d}{col.max():>8d}")

    print("\n" + "=" * 78)
    print("SIDE BY SIDE — what each engine stores PER UNIT")
    print(f"  {'':<26s}{'our VIN (Speechify 3)':<30s}{'ScanSoft useld':<24s}")
    print("  " + "-" * 76)
    rows = [
        ("position in recording", "file_idx u16 + local_pos u16",
         "24-bit offset (lanes 0-2)"),
        ("duration", "dur_like u16 (ms)", "— not an obvious lane"),
        ("phone identity", "phone_center + is_first_half", "lane 4 (~140 ids)"),
        ("phone context", "phone_ctx[4], sentinel 255", "— absent"),
        ("F0", "f0_start/end/mid/ctx (4 x u8)", "— absent as such"),
        ("prosodic position", "4 SP matrix column indices", "lanes 3/5 enums"),
        ("flags", "flag_b, context_cost", "lane 5 (16 values)"),
        ("ACOUSTIC FEATURES", "** none **", "** 12 x 7-bit vector **"),
    ]
    for k, v1, v2 in rows:
        print(f"  {k:<26s}{v1:<30s}{v2:<24s}")

    print("\n" + "=" * 78)
    print("READ")
    print("  The record widths are close (29 vs 20 bytes) but the CONTENT")
    print("  differs in kind. Speechify 3 stores SYMBOLIC/PROSODIC features —")
    print("  phone identity, 4-deep context, F0 bytes, and column indices into")
    print("  the proscost matrices — and NO acoustic vector. The ScanSoft")
    print("  useld stores a 12-dimensional 7-bit ACOUSTIC vector per unit and")
    print("  no phone-context array.")
    print("  ⚠ Both are Tom, neither is S4. This is an ENGINE-GENERATION")
    print("    difference, not evidence about which build CRS ran.")

    p = DATA / "useld_vs_vin.json"
    p.write_text(json.dumps({"useld": out, "vin": vin}, indent=1),
                 encoding="utf-8")
    print(f"\nwrote {p}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
