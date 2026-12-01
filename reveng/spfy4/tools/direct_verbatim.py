"""The channel objection, killed with a NEARLY TRANSPARENT channel.

`unit_audio_vs_selection.py` found real Wayback recordings hold 0.2% of windows
at NCC >= 0.99 against our VDB, where even a 100%-substituted selection of OUR
OWN audio holds 4.1%. The open objection was CHANNEL: those files are 24 kbps /
16 kHz, our simulation of that chain is known incomplete
([[reference_codec_cannot_reach_the_gap]] closes only ~34% of the gap), and the
>= 0.99 tail is very channel-sensitive (our own render falls 71.7% -> 9.7%
through it). A harsher-than-modelled channel could in principle produce 0.2%.

So run the same statistic on material where the channel is almost nothing.

`examples/NWS_Warning.mp3` is a DIRECT NOAA download -- proven byte-identical to
the copy on the server, 128 kbps / 44.1 kHz, SNR 48.4 dB. Its chain is roughly
five times the bitrate and nearly three times the bandwidth of the Wayback
files, and `uid_s4.s4_channel()` records it as costing essentially nothing
(unit agreement 92.1% -> 92.5%). `/home/wags/ctmp/extra_refs` holds it plus two more
direct references, each with VERBATIM CRS text.

    real stays near 0 here   =>  no channel argument survives. A channel this
                                 mild cannot be hiding a verbatim match, so
                                 the audio itself differs.
    real rises toward ours   =>  the Wayback 0.2% WAS the 24 kbps channel, and
                                 the AUDIO conclusion is withdrawn.

## PRE-REGISTERED

Primary: fraction of windows >= 0.99 against the clean `tom8.vdb`, exact search
(decim=1, topk=1). Secondary: >= 0.95.

    ours+channel ~= ours clean   REQUIRED. It is the proof the channel really
                                 is mild here. If this fails the file is not
                                 the transparent control it is supposed to be
                                 and the run is VOID.
    real << ours+channel         => DIFFERENT AUDIO, channel excluded
    real ~= ours+channel         => audio is ours
"""
import argparse
import concurrent.futures as cf
import json
import random
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

import avg_recover_test as A                                   # noqa: E402
import office_gap as og                                        # noqa: E402
import vdb_fast                                                # noqa: E402
from uid_closed import dump_records                            # noqa: E402

DATA = Path(__file__).resolve().parent.parent / "data"
TOM = Path(r"/home/wags/Documents/Speechify/en-US/tom")
REF_DIR = Path(r"/home/wags/ctmp/extra_refs")
SR, PLEN, HOP, SIL_RMS = 8000, 320, 160, 120.0
NW = 24

ARMS = ("ours clean", "ours + direct channel",
        "ours ALT-100% + direct channel", "real (direct)", "reversed real")


def direct_channel(src, dst):
    """The chain NWS_Warning went through: 44.1 kHz stereo 128 kbps, back to 8k."""
    mp3 = Path(str(dst) + ".128.mp3")
    subprocess.run(["ffmpeg", "-y", "-v", "quiet", "-i", str(src), "-ac", "2",
                    "-ar", "44100", "-b:a", "128k", str(mp3)], check=False)
    if not mp3.exists():
        return None
    subprocess.run(["ffmpeg", "-y", "-v", "quiet", "-i", str(mp3), "-ac", "1",
                    "-ar", str(SR), str(dst)], check=False)
    return dst if Path(dst).exists() else None


def windows(x, cap, rng):
    st = [i for i in range(0, len(x) - PLEN, HOP)
          if np.sqrt(np.mean(x[i:i + PLEN] ** 2)) >= SIL_RMS]
    rng.shuffle(st)
    return [x[i:i + PLEN].astype(np.float32) for i in st[:cap]]


def prep(job):
    stem, tmpdir, seed = job
    tmp = Path(tmpdir)
    rng = random.Random(seed)
    text = (REF_DIR / f"{stem}.crs.txt").read_text(encoding="utf-8").strip()
    text = " ".join(text.replace("\r", " ").replace("\n", " ").split())
    out = {"stem": stem}
    clean = tmp / f"{stem}_clean.wav"
    cands, picks, _e = dump_records(text, clean, tmp / f"{stem}_d.ndjson")
    if not clean.exists():
        return None
    out["ours clean"] = A.load_wav(clean)
    ch = direct_channel(clean, tmp / f"{stem}_ch.wav")
    out["ours + direct channel"] = A.load_wav(ch) if ch else None

    cand = [(k, [u for u in cands.get(k, []) if u != uid and u >= 0])
            for k, uid in picks.items()]
    cand = [(k, p) for k, p in cand if p]
    if len(cand) >= 20:
        ovr = tmp / f"{stem}_ovr.ndjson"
        with open(ovr, "w", encoding="utf-8") as fp:
            for k, p in cand:
                fp.write('{"t":"pick","phrase":%d,"slot":%d,"uid":%d}\n'
                         % (k[0], k[1], rng.choice(p)))
        alt = tmp / f"{stem}_alt.wav"
        dump_records(text, alt, tmp / f"{stem}_d2.ndjson", override=ovr)
        if alt.exists():
            c2 = direct_channel(alt, tmp / f"{stem}_alt_ch.wav")
            out["ours ALT-100% + direct channel"] = (A.load_wav(c2) if c2
                                                     else None)
    src = REF_DIR / f"{stem}.wav"
    rp = og.to_8k(src, tmp / f"{stem}_real.wav")
    r = A.load_wav(rp) if rp else None
    out["real (direct)"] = r
    out["reversed real"] = r[::-1].copy() if r is not None else None
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--windows", type=int, default=900)
    ap.add_argument("--stems", default="")
    a = ap.parse_args()
    rng = np.random.default_rng(23)
    tmp = Path(tempfile.mkdtemp(prefix="dirver_"))

    stems = ([s for s in a.stems.split(",") if s] or
             sorted({p.name[:-len(".crs.txt")] for p in
                     REF_DIR.glob("*.crs.txt")
                     if (REF_DIR / f"{p.name[:-len('.crs.txt')]}.wav").exists()}))
    print(f"direct references: {stems}")
    print(f"rendering + ALT-SELECT + 128 kbps channel, {NW} workers",
          flush=True)
    with cf.ThreadPoolExecutor(max_workers=NW) as ex:
        got = [g for g in ex.map(prep, [(s, str(tmp), 900 + i)
                                        for i, s in enumerate(stems)]) if g]
    print(f"  {len(got)} references prepared", flush=True)

    batch, index = [], []
    for g in got:
        for arm in ARMS:
            x = g.get(arm)
            if x is None:
                continue
            P = windows(x, a.windows, rng)
            if len(P) < 20:
                continue
            index.append((arm, g["stem"], len(batch), len(P)))
            batch.extend(P)
    print(f"exact search over {len(batch)} windows (decim=1, topk=1)",
          flush=True)
    s = vdb_fast.VdbSearcher(str(TOM / "tom8.vdb"), decim=1, probe_len=PLEN,
                             verbose=False)
    v, _p = s.search(np.asarray(batch), topk=1, batch=128, progress=True)
    v = np.asarray(v, float)

    bad = int((v > 1.0001).sum())
    print(f"\n  range check: {bad} of {len(v)} above 1.0"
          f"{'   <-- VOID' if bad else '   OK'}")

    per, per_stem = {}, {}
    for arm, stem, off, n in index:
        per.setdefault(arm, []).extend(v[off:off + n].tolist())
        per_stem.setdefault((stem, arm), []).extend(v[off:off + n].tolist())

    def row(x):
        x = np.asarray(x, float)
        return {"n": len(x), "median": float(np.median(x)),
                "e95": float(100 * (x >= 0.95).mean()),
                "e99": float(100 * (x >= 0.99).mean())}

    print("\n" + "=" * 78)
    print("DIRECT-DOWNLOAD MATERIAL — 128 kbps / 44.1 kHz, a MILD channel")
    print(f"  {'arm':<32s}{'n':>7s}{'median':>9s}{'>=0.95':>9s}{'>=0.99':>9s}")
    print("-" * 78)
    out = {}
    for arm in ARMS:
        if arm not in per:
            continue
        d = row(per[arm])
        out[arm] = d
        print(f"  {arm:<32s}{d['n']:>7d}{d['median']:>9.4f}"
              f"{d['e95']:>8.1f}%{d['e99']:>8.1f}%")

    print("\n  per reference (>=0.99):")
    for stem in sorted({s for s, _ in per_stem}):
        cells = []
        for arm in ("ours + direct channel", "real (direct)"):
            k = (stem, arm)
            cells.append(f"{arm.split()[0]}={row(per_stem[k])['e99']:.1f}%"
                         if k in per_stem else f"{arm.split()[0]}=-")
        print(f"    {stem:<16s}{'   '.join(cells)}")

    print("\n" + "=" * 78)
    print("PRE-REGISTERED READ")
    clean = out.get("ours clean", {}).get("e99")
    chan = out.get("ours + direct channel", {}).get("e99")
    alt = out.get("ours ALT-100% + direct channel", {}).get("e99")
    real = out.get("real (direct)", {}).get("e99")
    floor = out.get("reversed real", {}).get("e99")
    if None in (clean, chan, real):
        print("  missing an arm -- INCONCLUSIVE")
        return 1
    keep = 100.0 * chan / max(clean, 1e-9)
    print(f"  ours clean                 {clean:6.1f}%")
    print(f"  ours + direct channel      {chan:6.1f}%   "
          f"({keep:.0f}% of clean retained)")
    if alt is not None:
        print(f"  ours ALT-100% + channel    {alt:6.1f}%   "
              f"<- selection changed, audio ours")
    print(f"  real (direct)              {real:6.1f}%")
    print(f"  reversed floor             {floor:6.1f}%")

    if keep < 40.0:
        verdict = ("VOID -- this channel is NOT mild (it destroyed "
                   f"{100-keep:.0f}% of our own verbatim windows), so it "
                   "cannot serve as the transparent control")
    elif real < chan * 0.25:
        verdict = ("DIFFERENT UNIT AUDIO -- confirmed on a nearly transparent "
                   "channel. No channel argument survives.")
    elif real >= chan * 0.8:
        verdict = "AUDIO IS OURS -- the Wayback result was the 24 kbps channel"
    else:
        verdict = "INCONCLUSIVE -- reported as-is"
    print(f"\n  >>> {verdict}")

    p = DATA / "direct_verbatim.json"
    p.write_text(json.dumps({"overall": out,
                             "per_stem": {f"{s}|{arm}": row(x)
                                          for (s, arm), x in per_stem.items()}},
                            indent=1), encoding="utf-8")
    print(f"\nwrote {p}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
