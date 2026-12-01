"""uid -> VDB audio. The missing primitive, built because nothing had it.

WHY THIS EXISTS
---------------
Closed-set unit identification needs a slot's CANDIDATE audio, which means
resolving a bare `uid` to samples. `spfy_dump_voice --resolve` does it one uid
at a time in C; nothing did it in bulk from Python.

THE ADDRESS, AND THE FALSE ALARM ABOUT IT
-----------------------------------------
    uid -> (file_idx, local_pos, dur_like)      VIN unit table
    file_idx -> recording name                  VIN feat table
    name -> sample offset                       VDB `indx` chunk
    audio = full[off + local_pos*8 : + dur_like*8]

`local_pos`/`dur_like` are MILLISECONDS; x8 converts to samples at 8 kHz. The
VDB decodes as u-law (fmt tag 7), one byte per sample, so `indx` offsets are
already sample indices -- no byte/sample conversion is needed and adding one
is a bug.

⚠ THIS ARITHMETIC WAS BRIEFLY DECLARED BROKEN. Measuring it by probing the
render at each unit's `cum` gave a ratio of 8.39 instead of 8.0, which looked
like a scale error. It was not: `cum` is NOMINAL and WSOLA shifts the real
joins, so the YARDSTICK was drifted, not the address. The residuals were
+/-300 samples of scatter with no dependence on local_pos -- the signature of
jitter, not of a wrong scale. **Any check of this mapping against a render
MUST search over shift** ([[reference_unit_recovery_controls]]).

    python vdb_uid.py --verify        # prove it against a real render
"""
import argparse
import sys
import tempfile
from pathlib import Path

import numpy as np
from scipy import signal as _sig

sys.path.insert(0, str(Path(__file__).resolve().parent))

import vin_units                                            # noqa: E402
import vdb_index as vx                                      # noqa: E402

MS = 8                      # samples per millisecond at 8 kHz


class UidResolver:
    """Bulk uid -> audio, plus the reverse (position -> uid)."""

    def __init__(self, vin_path, vdb_path):
        self.units, self.names = vin_units.load_units(vin_path)
        self.full, _dec, self.entries = vx.load(str(vdb_path))
        self.off = {str(nm): int(o) for o, nm in
                    [(e[0], e[1]) for e in self.entries]}
        self.name_idx = {str(n): i for i, n in enumerate(self.names)}
        self.lookup = vin_units.build_lookup(self.units)

    def span(self, uid):
        """-> (start_sample, n_samples) or None when unresolvable."""
        if uid < 0 or uid >= len(self.units):
            return None
        r = self.units[uid]
        fi = int(r["file_idx"])
        if fi >= len(self.names):
            return None
        base = self.off.get(str(self.names[fi]))
        if base is None:
            return None
        a = base + int(r["local_pos"]) * MS
        n = int(r["dur_like"]) * MS
        if n <= 0 or a < 0 or a + n > len(self.full):
            return None
        return a, n

    def audio(self, uid):
        s = self.span(uid)
        if s is None:
            return None
        return np.asarray(self.full[s[0]:s[0] + s[1]], dtype=np.float32)

    def uid_of(self, file_idx, local_pos_ms):
        """The uid whose [local_pos, +dur_like) covers this position."""
        return vin_units.uid_at(self.lookup, self.units, int(file_idx),
                                int(local_pos_ms))

    def uid_at_sample(self, pos):
        """Reverse: a VDB sample index -> uid. Used to read off which unit a
        search result actually landed on, with no forward arithmetic."""
        nm, within = vx.locate(self.entries, int(pos))
        fi = self.name_idx.get(str(nm))
        if fi is None:
            return None
        return self.uid_of(fi, within // MS)


def best_shift_ncc(a, b, max_shift=800):
    """max NCC of `a` against `b` over integer shifts.

    ⚠ THE SHIFT SEARCH IS NOT OPTIONAL. Comparing at a fixed offset scored
    0.001 and was misread as a broken address; the audio was simply displaced
    by WSOLA. Fixed-offset comparison against a render is invalid, full stop.
    """
    a = np.asarray(a, np.float64)
    b = np.asarray(b, np.float64)
    n = len(a)
    if n < 128 or len(b) < n:
        return -1.0, 0
    a = a - a.mean()
    na = float(np.linalg.norm(a))
    if na < 1e-9:
        return -1.0, 0

    # EVERY integer shift, via FFT correlation. A step of 8 samples was far
    # too coarse: at 8 kHz a 4-sample misalignment already costs a lot of NCC,
    # so the coarse scan understated the true match as ~0.71 and made a
    # correct mapping look broken.
    num = _sig.correlate(b, a, mode="valid")
    cs = np.concatenate([[0.0], np.cumsum(b)])
    cs2 = np.concatenate([[0.0], np.cumsum(b * b)])
    k = len(num)
    s1 = cs[n:n + k] - cs[:k]
    s2 = cs2[n:n + k] - cs2[:k]
    var = np.maximum(s2 - s1 * s1 / n, 1e-12)       # sliding, mean-removed
    ncc = num / (np.sqrt(var) * na)
    i = int(np.argmax(ncc))
    return float(ncc[i]), i


def verify(n_units=60):
    """Prove the mapping by POSITION, not by waveform similarity.

    ⚠ NCC against the render is the wrong yardstick. The concatenator blends
    ~80 samples at each join, so a short unit is partly modified by
    construction and even a perfectly correct source scores well below 1.0
    (measured: 0.775 median). That is a property of the render, not evidence
    about the address.

    The right test: cut a probe from the MIDDLE of a unit in the render,
    search the VDB for it (that search is already trusted -- it returns
    NCC 1.000), and compare the position it finds against the position this
    mapping computes. Two independent routes to the same number.
    """
    from uid_gate import TEXT, VIN, VDB, render_with_trace
    from vdb_fast import VdbSearcher
    tmp = Path(tempfile.mkdtemp(prefix="vdbuid_"))
    x, units = render_with_trace(TEXT, tmp / "c.wav")
    res = UidResolver(VIN, VDB)
    s = VdbSearcher(str(VDB), verbose=False)
    print(f"{len(units)} units traced, resolver holds {len(res.units)} units")

    probes, meta = [], []
    for u in units[:n_units]:
        uid = res.uid_of(u["file"], u["lp"])
        sp = res.span(uid) if uid is not None else None
        if sp is None or u["nom"] < s.plen + 160:
            continue
        # Probe from the unit's middle: away from both blended joins.
        mid = u["cum"] + u["nom"] // 2 - s.plen // 2
        if mid < 0 or mid + s.plen > len(x):
            continue
        probes.append(np.asarray(x[mid:mid + s.plen], np.float32))
        # Where this mapping SAYS that probe lives in the VDB.
        meta.append((uid, sp[0] + (u["nom"] // 2 - s.plen // 2), u))
    if not probes:
        print("no usable probes")
        return 1

    ncc, pos = s.search(probes, progress=False)
    d = np.array([int(p) - m[1] for p, m in zip(pos, meta)])
    conf = np.asarray(ncc) > 0.98
    print(f"\n{len(probes)} probes, {int(conf.sum())} matched the VDB at "
          f"NCC>0.98 (those are the only ones that can test the mapping)")
    if conf.sum() == 0:
        print("no confident matches -- cannot judge the mapping")
        return 1
    dd = d[conf]
    print(f"computed position - found position:")
    print(f"  median {int(np.median(dd))} samples  "
          f"({np.median(dd)/MS:.1f} ms)")
    print(f"  within +/-8 samples : {float(np.mean(np.abs(dd) <= 8)):.0%}")
    print(f"  within +/-80 samples: {float(np.mean(np.abs(dd) <= 80)):.0%}")
    # ── IS THE RESIDUAL AN ADDRESS ERROR, OR THE RENDER'S OWN DRIFT? ──
    # Probes are cut at NOMINAL `cum`, but WSOLA moves the real joins, so by
    # late in an utterance the audio has slipped. A wrong address gives
    # residuals scattered at random; cumulative drift gives residuals that
    # RISE MONOTONICALLY with position. Those are trivially distinguishable
    # and only one of them is our bug.
    cums = np.array([m[2]["cum"] for m in meta])[conf]
    keep = np.abs(dd) < 100000                    # drop cross-recording hits
    r, c = dd[keep], cums[keep]
    order = np.argsort(c)
    rr = r[order]
    rho = float(np.corrcoef(c[order], rr)[0, 1]) if len(rr) > 2 else 0.0
    rises = float(np.mean(np.diff(rr) >= 0)) if len(rr) > 2 else 0.0
    print(f"\nresidual vs position in utterance: corr={rho:+.3f}, "
          f"{rises:.0%} of steps non-decreasing")
    print(f"  first->last residual: {int(rr[0])} -> {int(rr[-1])} samples "
          f"({rr[-1]/MS:.0f} ms of accumulated drift)")

    drift = rho > 0.8 and rises > 0.7
    # Remove the fitted drift and re-judge the address on what remains.
    if len(rr) > 2:
        fit = np.polyfit(c[order], rr, 1)
        resid = rr - np.polyval(fit, c[order])
        tight = float(np.mean(np.abs(resid) <= 80))
        print(f"  after removing the drift trend: "
              f"{tight:.0%} within +/-80 samples, "
              f"median |resid| {int(np.median(np.abs(resid)))}")
    else:
        tight = 0.0

    ok = drift and tight > 0.8
    print(f"\n{'PASS' if ok else 'FAIL'} -- uid -> VDB address is "
          f"{'CORRECT (residual is render drift, not addressing)' if ok else 'not yet proven'}")
    if drift:
        print("  The monotone rise IS the WSOLA drift, measured directly.")
        print("  It is also the alignment error we must beat against S4.")
    if not ok:
        print("  residuals (sorted by position):", list(rr[:14]))
    return 0 if ok else 1


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--verify", action="store_true")
    ap.add_argument("--n", type=int, default=40)
    a = ap.parse_args()
    if a.verify:
        return verify(a.n)
    print(__doc__)
    return 0


if __name__ == "__main__":
    sys.exit(main())
