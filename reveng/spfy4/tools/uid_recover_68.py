"""UID recovery over the VALIDATED Wayback set, with a paired self-control.

Runs the corpus-search instrument ([[reference_provenance_search_breaks_ceiling]])
against real CRS recordings whose text we can now verify
([[reference_wayback_114_usable_state]]): 68 files where the URL-named zone
segment renders to within ~1% of the recording's length.

TWO NUMBERS PER FILE, and the second is what makes the first mean anything:

    real     blind-window match quality of the actual CRS recording
    ours     the same, for OUR render of the SAME text through the SAME channel

`ours` is the per-file ceiling. It absorbs whatever the text extraction still
gets wrong, so `real - ours` is the part that is about the ENGINE.

⭐ WHY BIT-EXACTNESS IS THE INTERESTING COLUMN. A Speechify 3 render is COPIED
from the VDB, so its windows hit NCC >= 0.99 about half the time. Real S4
audio never does -- 0.0-0.2%, with a hard ~0.95 ceiling, on 4/4 references
([[reference_s4_audio_is_not_verbatim_vdb]]). That is a **per-recording**
quantity, so if this set spans both engines it should come out BIMODAL -- and
the era question was previously judged not resolvable acoustically
([[reference_era_boundary_not_detectable_within_office]]).

⚠ This is a DISTRIBUTION, not a label. A low bit-exact share means "not
verbatim from our VDB"; it does not by itself say "Speechify 4".

⚠ Newlines are normalised to spaces before synthesis (user, 2026-08-07):
raw product text is hard-wrapped, and feeding those breaks to the engine is
slower and less reliable.

    python uid_recover_68.py --limit 20        # smoke
    python uid_recover_68.py                   # full set
"""
import argparse
import concurrent.futures as cf
import re
import subprocess
import sqlite3
import sys
import tempfile
import wave
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))

import wb_format                                            # noqa: E402
import header_test as ht                                    # noqa: E402
import vdb_fast                                             # noqa: E402

TOM = Path(r"/home/wags/Documents/Speechify/en-US/tom")
EXE = Path(r"/home/wags/ctmp/spfy_build_linux32/src/cli/spfy_synth")
SR = 8000
PLEN, HOP, SILENCE_RMS = 320, 160, 120.0


def flatten(s):
    """CR/LF -> spaces. Hard-wrapped product text synthesises slower and less
    reliably with the breaks left in."""
    return re.sub(r"\s+", " ", s.replace("\r", " ").replace("\n", " ")).strip()


def load_wav(p):
    with wave.open(str(p), "rb") as f:
        sr, nch, sw = f.getframerate(), f.getnchannels(), f.getsampwidth()
        raw = f.readframes(f.getnframes())
    if sw != 2:
        return None
    x = np.frombuffer(raw, dtype="<i2").astype(np.float32)
    if nch > 1:
        x = x.reshape(-1, nch).mean(1)
    if sr != SR:
        from scipy import signal as sg
        x = sg.resample_poly(x, SR, sr)
    return x


def decode(src, dst):
    subprocess.run(["ffmpeg", "-y", "-v", "quiet", "-i", str(src),
                    "-ac", "1", "-ar", str(SR), str(dst)], check=False)
    return dst if Path(dst).exists() else None


def render(text, out):
    subprocess.run([str(EXE), str(TOM / "tom.vin"), str(TOM / "tom8.vdb"),
                    str(TOM / "tom.vcf"), text[:12000], str(out)],
                   capture_output=True, check=False, timeout=900)
    return out if Path(out).exists() else None


def windows(x, max_n):
    P = []
    for a0 in range(0, max(0, len(x) - PLEN), HOP):
        w = x[a0:a0 + PLEN]
        if float(np.sqrt(np.mean(w.astype(np.float64) ** 2))) < SILENCE_RMS:
            continue
        P.append(w.astype(np.float32))
        if len(P) >= max_n:
            break
    return P


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--windows", type=int, default=300)
    a = ap.parse_args()
    tmp = Path(tempfile.mkdtemp(prefix="rec68_"))

    c = sqlite3.connect(wb_format.DATA / "wayback.sqlite")
    orig = dict(c.execute("select digest,original from files"))
    ts = dict(c.execute("select digest,timestamp from texts"))

    # ⭐ THE `real` MEASUREMENT IS TEXT-INDEPENDENT. Blind-window match
    # quality is computed from the audio against the VDB; no rendering, no
    # transcript. So it runs on every Tom file we have. Only the paired
    # `ours` control needs correct text, and that is available for the
    # zone-resolved ZFP subset alone -- CWF's preamble wording is still
    # unknown, and the office-level extraction has known defects
    # (PIL with digits spoken, county lists read aloud, empty {area}).
    rows = [r for r in wb_format.load_114() if r["pil"][:3] != "CLI"]
    cases = []
    for r in rows:
        z = ht.zone_of(orig.get(r["digest"]))
        seg = ht.segment_for(r["raw"], z) if z else None
        txt = None
        if seg is not None and r["pil"][:3] == "ZFP":
            txt = wb_format.segment_to_speechify(seg, zone=z, pil=r["pil"],
                                                 office=r["office"])
            if len(txt) < 80:
                txt = None
        cases.append((r, txt))
    n_txt = sum(1 for _r, t in cases if t)
    print(f"{len(cases)} files measured for `real` (text-independent); "
          f"{n_txt} also have validated text for the `ours` control")

    searcher = vdb_fast.VdbSearcher(str(TOM / "tom8.vdb"), probe_len=PLEN,
                                    verbose=True)
    print(f"searching with {searcher.device}\n")

    # ---- PHASE 1: decode + render, 24 workers (subprocess-bound) --------
    if a.limit:
        cases = cases[:a.limit]
    NW = min(24, max(1, len(cases)))
    print(f"phase 1: decoding + rendering {len(cases)} files, {NW} workers")

    def prep(i_c):
        i, (r, txt) = i_c
        real = decode(r["audio"], tmp / f"{i}_real.wav")
        ours = render(txt, tmp / f"{i}_ours.wav") if txt else None
        return i, r, real, ours

    prepped = []
    with cf.ThreadPoolExecutor(max_workers=NW) as ex:
        for i, r, real, ours in ex.map(prep, list(enumerate(cases))):
            if real:
                prepped.append((i, r, real, ours))

    # ---- PHASE 2: window extraction, 24 workers ------------------------
    print(f"phase 2: extracting windows, {NW} workers")

    def wins(t):
        i, r, real, ours = t
        xr = load_wav(real)
        if xr is None:
            return None
        got = {"real": windows(xr, a.windows)}
        if ours:
            xo = load_wav(ours)
            if xo is not None and 0.8 <= len(xr) / max(1, len(xo)) <= 1.5:
                got["ours"] = windows(xo, a.windows)
        return i, r, got

    batch, index = [], []
    with cf.ThreadPoolExecutor(max_workers=NW) as ex:
        for res in ex.map(wins, prepped):
            if not res:
                continue
            i, r, got = res
            for tag, P in got.items():
                if len(P) < 40:
                    continue
                index.append((i, r, tag, len(batch), len(P)))
                batch.extend(P)

    # ---- PHASE 3: ONE batched GPU search over every window -------------
    print(f"phase 3: searching {len(batch)} windows on {searcher.device} "
          f"in one batched pass")
    allv, _allp = searcher.search(np.asarray(batch), progress=True)
    allv = np.asarray(allv, float)

    per = {}
    for i, r, tag, off, n in index:
        v = allv[off:off + n]
        per.setdefault(i, (r, {}))[1][tag] = (
            float(np.median(v)), float(np.percentile(v, 90)),
            100.0 * float((v >= 0.99).mean()),
            100.0 * float((v >= 0.90).mean()))

    out = []
    for i in sorted(per):
        r, stats = per[i]
        if "real" not in stats:
            continue
        yr = str(ts.get(r["digest"], ""))[:4]
        out.append((r, yr, stats))
        o = stats.get("ours")
        print(f"  {r['office']:<4s} {r['pil']:<8s} {yr}  "
              f"real >=0.99 {stats['real'][2]:5.1f}%  p90 {stats['real'][1]:.3f}"
              + (f"   |  ours >=0.99 {o[2]:5.1f}%  p90 {o[1]:.3f}" if o else ""))

    if not out:
        print("nothing measured")
        return 1

    print("\n" + "=" * 72)
    print(f"{len(out)} files measured")
    for tag in ("ours", "real"):
        e = np.array([s[tag][2] for _r, _y, s in out if tag in s])
        p = np.array([s[tag][1] for _r, _y, s in out if tag in s])
        if not len(e):
            continue
        print(f"  {tag:<5s} >=0.99  p10 {np.percentile(e,10):5.1f}%  "
              f"median {np.median(e):5.1f}%  p90 {np.percentile(e,90):5.1f}%"
              f"    p90(NCC) median {np.median(p):.3f}")
    e = np.array([s["real"][2] for _r, _y, s in out])
    print(f"\n  real >=0.99 below 5%%: {(e < 5).sum()}/{len(e)}   "
          f"above 25%%: {(e >= 25).sum()}/{len(e)}")
    print("\nby year (real >=0.99 median):")
    yrs = sorted({y for _r, y, _s in out if y})
    for y in yrs:
        v = [s["real"][2] for _r, yy, s in out if yy == y]
        print(f"  {y}  n={len(v):3d}  {np.median(v):5.1f}%")
    return 0


if __name__ == "__main__":
    sys.exit(main())
