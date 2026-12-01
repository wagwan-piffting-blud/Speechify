"""Mass unit-level diff: "S3 picked x, S4 picked y, the delta is..."

One probe per WORD gave only 6 disagreements -- too few to read anything from.
Units are 25-60 ms inside words of 200-500 ms, so sampling the utterance on a
fixed grid instead yields an order of magnitude more paired observations from
the same two clean references.

Both sides are recovered identically (VDB waveform NCC -> recording -> UID),
so the comparison is symmetric. Our side scores ~1.0 because our render IS
concatenated VDB audio, which doubles as a live check on the matcher.

Every reported difference is checked against the AGREEMENT group, because a
field that looks extreme among disagreements means nothing unless it also
separates the two groups.

    python unit_mass_diff.py [--hop 0.03] [--min-ncc 0.95]
"""
import argparse
import json
import sys
from pathlib import Path

import numpy as np
import soundfile as sf
from scipy import signal

sys.path.insert(0, str(Path(__file__).parent))
import vdb_index as vx
import vin_units as vu

TOM = Path(r"/home/wags/Documents/Speechify/en-US/tom")
PAIRS = [
    (Path(r"/home/wags/ctmp/doppler_radar_ref.wav"), Path(r"/home/wags/ctmp/lady_off.wav")),
    (Path(r"/home/wags/ctmp/indiana_ref.wav"),
     Path(r"/home/wags/ctmp/spfy_listen/1_indiana_hostedFE/0_off.wav")),
]
FIELDS = ["dur_like", "phone_center", "is_first_half", "f0_start", "f0_end",
          "f0_mid", "f0_ctx", "flag_b", "context_cost", "sp_syl_in_phrase",
          "sp_syl_type", "sp_word_in_phrase", "sp_syl_in_word"]


def load8(p):
    x, sr = sf.read(str(p), dtype="float64")
    if x.ndim > 1:
        x = x.mean(1)
    if sr != 8000:
        g = np.gcd(sr, 8000)
        x = signal.resample_poly(x, 8000 // g, sr // g)
    return x


def grid_uids(x, a8, d8, e8, units, lookup, name2fid, hop, dur, min_ncc):
    """-> {frac_position: (uid, ncc)} over the voiced grid."""
    L = int(dur * 8000)
    starts = [s for s in range(0, len(x) - L, int(hop * 8000))
              if np.sqrt(np.mean(x[s:s + L] ** 2)) > 0.02]
    if not starts:
        return {}
    probes = [x[s:s + L].astype(np.float32) for s in starts]
    best, pos = vx.search(a8, d8, probes)
    out = {}
    for s, b, p in zip(starts, best, pos):
        if float(b) < min_ncc:
            continue
        nm, boff = vx.locate(e8, int(p))
        fid = name2fid.get(nm)
        if fid is None:
            continue
        uid = vu.uid_at(lookup, units, fid, boff / 8.0, tol_ms=5)
        if uid is not None:
            out[s / len(x)] = (uid, float(b))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--hop", type=float, default=0.030)
    ap.add_argument("--dur", type=float, default=0.040)
    ap.add_argument("--min-ncc", type=float, default=0.95)
    args = ap.parse_args()

    units, names = vu.load_units(TOM / "tom.vin")
    lookup = vu.build_lookup(units)
    name2fid = {}
    for fid, nm in enumerate(names):
        if nm:
            name2fid.setdefault(nm, fid)
    a8, d8, e8 = vx.load(TOM / "tom8.vdb")

    pairs = []
    for ref, ours in PAIRS:
        if not (ref.exists() and ours.exists()):
            continue
        g4 = grid_uids(load8(ref), a8, d8, e8, units, lookup, name2fid,
                       args.hop, args.dur, args.min_ncc)
        g3 = grid_uids(load8(ours), a8, d8, e8, units, lookup, name2fid,
                       args.hop, args.dur, args.min_ncc)
        # pair by nearest normalised position; the two renders differ in
        # length so absolute time cannot be used
        k3 = sorted(g3)
        for f4, (u4, n4) in sorted(g4.items()):
            if not k3:
                break
            j = min(range(len(k3)), key=lambda i: abs(k3[i] - f4))
            if abs(k3[j] - f4) > 0.03:
                continue
            u3, n3 = g3[k3[j]]
            pairs.append((u3, u4, n3, n4))
        print(f"{ref.name}: {len(g4)} S4 windows, {len(g3)} ours, "
              f"running pairs {len(pairs)}")

    if not pairs:
        raise SystemExit("no paired windows")
    same = [p for p in pairs if p[0] == p[1]]
    diff = [p for p in pairs if p[0] != p[1]]
    print()
    print(f"{len(pairs)} paired windows: {len(same)} same unit "
          f"({100.0*len(same)/len(pairs):.0f}%), {len(diff)} different")
    print(f"median NCC — ours {np.median([p[2] for p in pairs]):.3f}, "
          f"S4 {np.median([p[3] for p in pairs]):.3f}")

    if not diff or not same:
        return 0
    print()
    print("FIELD COMPARISON. 'delta' is S4-minus-S3 within disagreements;")
    print("the two right columns test whether the field also SEPARATES the")
    print("agree and disagree groups (S3-side value), which is what would")
    print("make it explanatory rather than incidental.")
    print()
    print(f"{'field':20s} {'delta mean':>10s} {'up/down':>9s} "
          f"{'agree':>8s} {'disagree':>9s} {'sep':>6s}")
    print("-" * 68)
    for f in FIELDS:
        d = np.array([int(units[u4][f]) - int(units[u3][f])
                      for u3, u4, _, _ in diff], dtype=float)
        va = np.array([int(units[u3][f]) for u3, _, _, _ in same], dtype=float)
        vd = np.array([int(units[u3][f]) for u3, _, _, _ in diff], dtype=float)
        pooled = np.sqrt((va.var() + vd.var()) / 2.0)
        sep = (vd.mean() - va.mean()) / pooled if pooled > 1e-9 else 0.0
        if np.all(d == 0) and abs(sep) < 0.05:
            continue
        print(f"{f:20s} {d.mean():10.2f} "
              f"{int((d>0).sum()):4d}/{int((d<0).sum()):<4d} "
              f"{va.mean():8.1f} {vd.mean():9.1f} {sep:6.2f}")
    print()
    print("'sep' is a standardised difference (Cohen's d). |d| < 0.3 is")
    print("negligible; a field needs both a consistent delta AND real")
    print("separation to be a candidate explanation.")

    n_adj = sum(1 for u3, u4, _, _ in diff if abs(int(u3) - int(u4)) == 1)
    n_rec = sum(1 for u3, u4, _, _ in diff
                if units[u3]["file_idx"] == units[u4]["file_idx"])
    print()
    print(f"of {len(diff)} disagreements: {n_adj} are ADJACENT uids "
          f"(same spot, different half-phone boundary), "
          f"{n_rec} are in the same recording")
    return 0


if __name__ == "__main__":
    sys.exit(main())
