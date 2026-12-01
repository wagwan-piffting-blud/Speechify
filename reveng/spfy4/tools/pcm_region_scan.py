"""Scan every Tom inventory END TO END for regions of raw PCM.

`voicepack_probe.py` computed ONE lag-1 autocorrelation per file and concluded
everything except `tom8.vdb` is coded. That is a global statistic: a file that is
95% coded frames and 5% raw PCM would still read as "coded", and codecs
routinely store some material raw. It also fixed the sample reading as int16,
which is wrong for `tom8.vdb` itself (59,508,248 B at 8 kHz is 2.07 h only if
samples are ONE byte).

So: slide over the whole file, score every block under FOUR readings, and report
the best. A speech waveform has strong positive lag-1 correlation at any of
these widths; coded frames have essentially none.

    int8        signed 8-bit linear
    mulaw       8-bit G.711 mu-law, expanded
    int16 LE / BE

Positive control is `tom8.vdb`, which IS the inventory PCM. Whichever reading
lights it up is the one whose threshold means anything — the tool calibrates on
that rather than on an assumed value, because a fixed rho>=0.8 gate has already
failed the known-PCM control once in this thread.

⚠ A high score does NOT prove speech: a slowly-varying table (energies,
coefficients) also correlates. Regions found here must be listened to before
being called audio.
"""
import argparse
import concurrent.futures as cf
import json
import sys
from pathlib import Path

import numpy as np

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

DATA = Path(__file__).resolve().parent.parent / "data"

FILES = {
    "tom8.vdb (control)":
        r"/home/wags/Documents/Speechify/en-US/tom/tom8.vdb",
    "NextUp codsb":
        r"/home/wags/.wine/drive_c/Program Files (x86)/NextUp-ScanSoft/speech/components/data/vf_tom_full_155mrf22_270_06.dat",
    "RS4 codsb":
        r"/home/wags/.wine/drive_c/Program Files (x86)/ScanSoft/RealSpeakSolov4/speech/components/data/vf_tom_full_155mrf22_270_06.dat",
    "VE Tom":
        r"/home/wags/.wine/drive_c/Program Files/VE/languages/enu/speech/components/enu_tom_premium-high_1-0-2.dat",
    "VE Ava":
        r"/home/wags/.wine/drive_c/Program Files/VE/languages/enu/speech/components/enu_ava_premium-high_1-0-1.dat",
}

_MU = None


def mulaw_table():
    global _MU
    if _MU is None:
        u = np.arange(256, dtype=np.int32)
        x = ~u & 0xff
        sign = x & 0x80
        exp = (x >> 4) & 0x07
        man = x & 0x0f
        mag = ((man << 1) + 33) << exp
        mag -= 33
        v = np.where(sign != 0, -mag, mag).astype(np.float32)
        _MU = v
    return _MU


def readings(buf):
    """-> {name: int16-ish float array} for each candidate sample format."""
    n = len(buf)
    out = {}
    out["int8"] = (buf.view(np.int8).astype(np.float32)) * 256.0
    out["mulaw"] = mulaw_table()[buf]
    m = n // 2 * 2
    le = buf[:m].view("<i2").astype(np.float32)
    be = buf[:m].view(">i2").astype(np.float32)
    out["int16 LE"] = le
    out["int16 BE"] = be
    return out


def block_r1(x, bs):
    """Lag-1 autocorrelation of every length-`bs` block, vectorized."""
    nb = len(x) // bs
    if nb == 0:
        return np.zeros(0, np.float32)
    a = x[:nb * bs].reshape(nb, bs).astype(np.float64)
    a -= a.mean(axis=1, keepdims=True)
    num = (a[:, :-1] * a[:, 1:]).sum(axis=1)
    den = (a * a).sum(axis=1)
    r = np.divide(num, den, out=np.zeros(nb), where=den > 1e-6)
    # blocks that are silent/constant carry no evidence either way
    r[den <= 1e-6] = np.nan
    return r.astype(np.float32)


def scan_one(item):
    name, path, bs, hdr = item
    p = Path(path)
    if not p.exists():
        return name, {"error": f"missing {p}"}
    buf = np.memmap(p, dtype=np.uint8, mode="r")[hdr:]
    rec = {"bytes": int(len(buf)), "block_samples": bs, "readings": {}}
    for rn, x in readings(np.asarray(buf)).items():
        r = block_r1(x, bs)
        ok = np.isfinite(r)
        if not ok.any():
            continue
        rr = r[ok]
        rec["readings"][rn] = {
            "blocks": int(len(rr)),
            "median": float(np.median(rr)),
            "p90": float(np.percentile(rr, 90)),
            "p99": float(np.percentile(rr, 99)),
            "max": float(rr.max()),
            "frac_gt_0.5": float((rr > 0.5).mean()),
            "frac_gt_0.8": float((rr > 0.8).mean()),
        }
    return name, rec


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--block", type=int, default=4096,
                    help="samples per block")
    ap.add_argument("--hdr", type=int, default=0,
                    help="bytes to skip at the head of every file")
    ap.add_argument("--regions", default="",
                    help="file key to dump contiguous PCM-like regions for")
    a = ap.parse_args()

    jobs = [(k, v, a.block, a.hdr) for k, v in FILES.items()]
    print(f"scanning {len(jobs)} files, {a.block}-sample blocks, "
          f"{len(jobs)} workers", flush=True)
    with cf.ThreadPoolExecutor(max_workers=len(jobs)) as ex:
        got = dict(ex.map(scan_one, jobs))

    print("\n" + "=" * 90)
    print(f"{'file':<22s}{'reading':<11s}{'median':>9s}{'p90':>8s}{'p99':>8s}"
          f"{'max':>8s}{'>0.5':>9s}{'>0.8':>9s}")
    print("-" * 90)
    ctrl = None
    for name in FILES:
        rec = got.get(name, {})
        if "error" in rec:
            print(f"{name:<22s}{rec['error']}")
            continue
        best = max(rec["readings"].items(), key=lambda kv: kv[1]["median"])
        for rn, d in rec["readings"].items():
            mark = "  <== best" if rn == best[0] else ""
            print(f"{name if rn == list(rec['readings'])[0] else '':<22s}"
                  f"{rn:<11s}{d['median']:>9.3f}{d['p90']:>8.3f}"
                  f"{d['p99']:>8.3f}{d['max']:>8.3f}"
                  f"{100*d['frac_gt_0.5']:>8.2f}%{100*d['frac_gt_0.8']:>8.2f}%"
                  f"{mark}")
        if "control" in name:
            ctrl = best
        print()

    print("=" * 90)
    if ctrl is None:
        print("NO CONTROL — cannot calibrate a threshold. Reported as-is.")
    else:
        rn, d = ctrl
        print(f"CALIBRATION from the known-PCM control: reading '{rn}', "
              f"median {d['median']:.3f}, {100*d['frac_gt_0.5']:.1f}% of blocks "
              f">0.5")
        print("  Any other file with a comparable fraction holds PCM-like data")
        print("  in that fraction of its blocks. A file near 0 is fully coded.")

    if a.regions and a.regions in FILES:
        name = a.regions
        buf = np.memmap(FILES[name], dtype=np.uint8, mode="r")[a.hdr:]
        rn = max(got[name]["readings"].items(),
                 key=lambda kv: kv[1]["median"])[0]
        x = readings(np.asarray(buf))[rn]
        r = block_r1(x, a.block)
        hot = np.nan_to_num(r) > 0.5
        step = a.block * (1 if rn in ("int8", "mulaw") else 2)
        runs, i = [], 0
        while i < len(hot):
            if hot[i]:
                j = i
                while j + 1 < len(hot) and hot[j + 1]:
                    j += 1
                runs.append((i * step, (j + 1 - i) * step))
                i = j + 1
            else:
                i += 1
        runs.sort(key=lambda t: -t[1])
        print(f"\nPCM-like regions in [{name}] under '{rn}': "
              f"{len(runs)} runs, largest 12:")
        for off, ln in runs[:12]:
            print(f"  +0x{off:09x}  {ln/1e6:9.3f} MB")
        got[name]["regions_top"] = [[int(o), int(l)] for o, l in runs[:200]]

    p = DATA / "pcm_region_scan.json"
    p.write_text(json.dumps(got, indent=1), encoding="utf-8")
    print(f"\nwrote {p}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
