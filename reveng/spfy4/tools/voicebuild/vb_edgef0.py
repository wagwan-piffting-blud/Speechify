#!/usr/bin/env python3
"""Where does speech ask for a pitch the inventory cannot supply?

A seam exceeds 2 semitones when the two units' EDGE PITCHES differ, and
`>2 st seams/s` is the gate: ours 1.286 against jill 0.331
([[project_joins_are_the_only_detected_cue]]). Selection tuning caps at −13% of
that ([[project_seams_and_accent_are_one_dial]]), so the rest has to come from
the inventory — and this says exactly which part of it.

For every preselection key speech actually requests, the candidates in that
group are measured for edge F0 straight out of the VDB. A key whose candidates
all sit at one pitch forces a mismatched join no matter which one the DP picks;
a key with a wide spread lets it match. The product of DEMAND and NARROWNESS is
the list new material should target.

⛔ Stored `f0_start` is zero under `--f0 absent`, so the pitch is MEASURED from
the audio, never read from the container.

⛔ The number is meaningless without jill. Her prsl groups go through the
identical estimator on the identical key set, so "our spread is 3.1 st" only
means something beside "hers is 5.4 st". Demand is computed ONCE, on our voice,
and applied to both — a key set derived per-voice would compare different
questions.

⚠ Read the RATIO of narrow-and-wanted keys, not the mean spread. One key
requested 400 times with no pitch variety costs more seams than fifty keys
requested twice.

    py vb_edgef0.py --voice crsmara_st2Cd --ref jill --top 1500
"""
import argparse
import audioop
import os
import re
import struct
import subprocess
import sys
import tempfile
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

import vb_vin as V      # noqa: E402
import vb_listen as L   # noqa: E402
import vb_prsl as P     # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

SYNTH = r"/home/wags/ctmp/spfy_build_linux32/src/cli/spfy_synth"
DUMP = r"/home/wags/ctmp/spfy_build_linux32/src/cli/spfy_dump_voice"
EX = Path(r"/home/wags/Documents/Speechify/examples")
SR = 8000
PRE_MS, POST_MS = 10, 30
_SLOT = re.compile(r'^\{"hp":(\d+),.*?"ctx":\[([0-9,]+)\]')


def resolve(spec):
    d = L.VOICES.get(spec)
    if d is not None:
        return Path(d), spec
    p = Path(spec)
    return p, sorted(p.glob("*.vin"))[0].stem


def read_indx(riff):
    blob = riff.get(b"indx")
    n = struct.unpack_from("<I", blob, 0)[0]
    out, p = [], 4
    for _ in range(n):
        off = struct.unpack_from("<I", blob, p)[0]
        p += 4
        nl = struct.unpack_from("<H", blob, p)[0]
        p += 2
        out.append((off, blob[p:p + nl].decode("latin-1")))
        p += nl
    return out


def units_of(vin):
    r = subprocess.run([DUMP, "--index", str(vin)], capture_output=True,
                       text=True, encoding="utf-8", errors="replace")
    out = {}
    for line in r.stdout.splitlines():
        if not line or line.startswith("#"):
            continue
        f = line.split("\t")
        if len(f) < 6:
            continue
        try:
            out[int(f[0])] = (int(f[1]), int(f[2]), int(f[3]), f[4])
        except ValueError:
            continue
    return out


def demand(spec, texts, workers=12):
    d, stem = resolve(spec)
    cnt = Counter()

    def one(t):
        fd, wav = tempfile.mkstemp(suffix=".wav")
        os.close(fd)
        fd, src = tempfile.mkstemp(suffix=".txt")
        os.close(fd)
        Path(src).write_text(t, encoding="utf-8")
        env = {k: v for k, v in os.environ.items() if not k.startswith("SPFY_")}
        env["SPFY_SYNTH_DEBUG"] = "1"
        r = subprocess.run([SYNTH, str(d / f"{stem}.vin"),
                            str(d / f"{stem}8.vdb"), str(d / f"{stem}.vcf"),
                            "-f", src, wav], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", env=env,
                           timeout=1800)
        loc = Counter()
        for line in (r.stdout + "\n" + r.stderr).splitlines():
            m = _SLOT.match(line.strip())
            if not m:
                continue
            c = [int(x) for x in m.group(2).split(",")]
            if len(c) >= 4:
                loc[c[1] * 10000 + c[2] * 100 + c[3]] += 1
        for p in (wav, src):
            try:
                os.remove(p)
            except OSError:
                pass
        return loc

    with ThreadPoolExecutor(max_workers=workers) as ex:
        for loc in ex.map(one, texts):
            cnt.update(loc)
    return cnt


class Audio:
    """u-law VDB with a decoded-recording cache."""

    def __init__(self, d, stem):
        vdb = V.Riff(V.read_encoded(d / f"{stem}8.vdb"))
        self.data = vdb.get(b"data")
        self.indx = read_indx(vdb)
        self.cache = {}

    def pcm(self, fi):
        if fi not in self.cache:
            if fi + 1 >= len(self.indx):
                self.cache[fi] = None
            else:
                raw = self.data[self.indx[fi][0]:self.indx[fi + 1][0]]
                self.cache[fi] = np.frombuffer(
                    audioop.ulaw2lin(raw, 2), dtype=np.int16)
        return self.cache[fi]

    def edge_f0(self, fi, lp_ms):
        x = self.pcm(fi)
        if x is None:
            return None
        a = max(0, (lp_ms - PRE_MS) * SR // 1000)
        b = min(x.size, (lp_ms + POST_MS) * SR // 1000)
        if b - a < 256:
            return None
        seg = x[a:b].astype(np.float64)
        seg -= seg.mean()
        if float(np.dot(seg, seg)) < 1e-6:
            return None
        lo, hi = int(SR / 350.0), int(SR / 70.0)
        nf = 1 << (2 * seg.size - 1).bit_length()
        F = np.fft.rfft(seg, nf)
        ac = np.fft.irfft(F * np.conj(F), nf)[:hi + 1]
        if ac[0] <= 0:
            return None
        ac = ac / ac[0]
        k = int(np.argmax(ac[lo:hi + 1])) + lo
        if ac[k] < 0.45:
            return None
        return SR / float(k)


def spread_map(spec, keys, audio=None):
    d, stem = resolve(spec)
    riff = V.Riff(V.read_encoded(d / f"{stem}.vin"))
    groups = {k: c for k, c in P.decode_prsl(riff.get(b"prsl"))}
    units = units_of(d / f"{stem}.vin")
    au = audio or Audio(d, stem)
    out = {}
    for key in keys:
        cands = groups.get(key)
        if not cands:
            out[key] = (0, 0, float("nan"))
            continue
        f0s = []
        for uid in cands[:80]:
            u = units.get(uid)
            if not u:
                continue
            v = au.edge_f0(u[0], u[1])
            if v:
                f0s.append(v)
        if len(f0s) >= 4:
            p10, p90 = np.percentile(f0s, [10, 90])
            st = 12.0 * np.log2(max(p90, 1e-6) / max(p10, 1e-6))
        else:
            st = float("nan")
        out[key] = (len(cands), len(f0s), st)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--voice", required=True)
    ap.add_argument("--ref", default="jill")
    ap.add_argument("--top", type=int, default=1200)
    ap.add_argument("--narrow-st", type=float, default=2.0,
                    help="a group this narrow cannot supply a matching pitch")
    ap.add_argument("--out", default=r"/home/wags/ctmp/vocab_gap/edgef0_gap.txt")
    a = ap.parse_args()

    texts = [p.read_text(encoding="utf-8", errors="replace")
             for p in sorted(EX.glob("*.txt"))]
    gap = Path(r"/home/wags/ctmp/vocab_gap/texts_gapfill.txt")
    if gap.is_file():
        lines = [l.split("|", 1)[1] for l in
                 gap.read_text(encoding="utf-8").splitlines() if "|" in l]
        texts += ["\n".join(lines[i:i + 20])
                  for i in range(0, len(lines), 20)]
    print(f"demand sample: {len(texts)} documents")
    dem = demand(a.voice, texts)
    keys = [k for k, _n in dem.most_common(a.top)]
    print(f"{len(dem):,} distinct keys requested, taking the top {len(keys):,}"
          f" ({100.0 * sum(dem[k] for k in keys) / max(sum(dem.values()), 1):.0f}%"
          f" of all requests)\n")

    ours = spread_map(a.voice, keys)
    ref = spread_map(a.ref, keys)

    def summarise(tag, m):
        st = np.array([m[k][2] for k in keys if np.isfinite(m[k][2])])
        pool = np.array([m[k][0] for k in keys])
        narrow = [k for k in keys
                  if np.isfinite(m[k][2]) and m[k][2] < a.narrow_st]
        wdem = sum(dem[k] for k in narrow)
        tot = sum(dem[k] for k in keys)
        print(f"{tag:<16}{len(st):>7}{np.median(pool):>9.0f}"
              f"{np.median(st):>11.2f}{np.percentile(st, 25):>9.2f}"
              f"{100.0 * len(narrow) / max(len(st), 1):>11.1f}%"
              f"{100.0 * wdem / max(tot, 1):>13.1f}%")
        return narrow

    print(f"{'voice':<16}{'keys':>7}{'med pool':>9}{'med st':>11}{'p25 st':>9}"
          f"{'% narrow':>11}{'% of demand':>13}")
    n_ours = summarise(a.voice, ours)
    summarise(a.ref, ref)

    rows = []
    for k in n_ours:
        rr = ref.get(k, (0, 0, float("nan")))
        gain = (rr[2] - ours[k][2]) if np.isfinite(rr[2]) else 0.0
        rows.append((dem[k] * max(gain, 0.0), dem[k], ours[k], rr, k))
    rows.sort(reverse=True)
    print(f"\nTOP WANTED-BUT-PITCH-FLAT CONTEXTS  ({len(rows)} qualify)")
    print(f"  {'score':>7} {'req':>5} {'pool':>5} {'ours st':>8} "
          f"{'jill st':>8}  triphone key")
    for sc, rq, o, rr, k in rows[:25]:
        print(f"  {sc:>7.0f} {rq:>5d} {o[0]:>5d} {o[2]:>8.2f} "
              f"{rr[2]:>8.2f}  {k}")
    outp = Path(a.out)
    outp.parent.mkdir(parents=True, exist_ok=True)
    with outp.open("w", encoding="utf-8") as f:
        for sc, rq, o, rr, k in rows:
            f.write(f"{k}\t{rq}\t{o[0]}\t{o[2]:.3f}\t{rr[2]:.3f}\t{sc:.1f}\n")
    print(f"\nwrote {len(rows)} rows -> {outp}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
