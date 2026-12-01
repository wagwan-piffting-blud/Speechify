"""Structural survey of the four Tom voice packs — headers, sections, PCM.

`tom_lineage.py` answered the behavioural question and its own control fired
VOID: two builds of the same ScanSoft voice-font line do not match each other
at the waveform level (0.6847 vs a 0.6668 floor) even though each self-matches
at 0.98-0.99. So rendered output cannot settle lineage, and the inventories
themselves have to be opened.

Three of the four containers are already partly legible from their first bytes:

    SCANSOFT<type><hdrlen>1.00  enu  22050 Tom      <- scansoft + realspeak
      type 'codsb' = coded speech database (the waveform inventory)
      type 'useld' = unit-selection database (the symbolic side)
    VE: no SCANSOFT magic; NVAR archive, vssq5f22 coder
      ([[reference_nuance_ve_tom]] — undocumented in either tree)

What this does, per file:
  1. parse the fixed-width ASCII header
  2. hunt a section/chunk table after it
  3. **PCM-likelihood scan** — read the body as int16 and measure lag-1
     autocorrelation per block. Speech PCM sits near +0.9; entropy-coded or
     compressed data sits near 0. This locates raw audio WITHOUT knowing the
     format, and its absence is equally informative: it means the inventory is
     coded and a decoder is required before any waveform comparison.

⚠ Read-only. Voice packs are never modified.
"""
import argparse
import json
import re
import sys
from pathlib import Path

import numpy as np

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

DATA = Path(__file__).resolve().parent.parent / "data"

PACKS = {
    "scansoft.codsb": r"/home/wags/.wine/drive_c/Program Files (x86)/NextUp-ScanSoft/speech/components/data/vf_tom_full_155mrf22_270_06.dat",
    "scansoft.useld": r"/home/wags/.wine/drive_c/Program Files (x86)/NextUp-ScanSoft/speech/components/data/us_tom_full.dat",
    "realspeak.codsb": r"/home/wags/.wine/drive_c/Program Files (x86)/ScanSoft/RealSpeakSolov4/speech/components/data/vf_tom_full_155mrf22_270_06.dat",
    "realspeak.useld": r"/home/wags/.wine/drive_c/Program Files (x86)/ScanSoft/RealSpeakSolov4/speech/components/data/us_tom_full.dat",
    "ve.tom": r"/home/wags/.wine/drive_c/Program Files/VE/languages/enu/speech/components/enu_tom_premium-high_1-0-2.dat",
    "speechify.vdb": r"/home/wags/Documents/Speechify/en-US/tom/tom8.vdb",
}


def parse_scansoft_header(b):
    if b[4:12] != b"SCANSOFT":
        return None
    def f(o, n=8):
        return b[o:o + n].decode("latin1").strip()
    return {"bom": b[:4].hex(), "type": f(12), "hdrlen": int.from_bytes(
        b[20:24], "little"), "version": f(24), "lang": f(32),
        "rate": f(40), "voice": f(48), "tail": f(56, 40)}


def pcm_scan(path, block=4096, step=None, limit=None):
    """Lag-1 autocorrelation of the file read as int16, per block.

    Speech PCM -> ~+0.9 (adjacent samples are highly correlated).
    Compressed / entropy-coded / encrypted -> ~0.
    """
    size = Path(path).stat().st_size
    n = min(size, limit or size)
    step = step or max(block, n // 4000)
    rho, offs = [], []
    with open(path, "rb") as fp:
        off = 0
        while off + block * 2 <= n:
            fp.seek(off)
            raw = fp.read(block * 2)
            x = np.frombuffer(raw, "<i2").astype(np.float64)
            x = x - x.mean()
            d = float(np.dot(x, x))
            if d > 1e-6:
                rho.append(float(np.dot(x[:-1], x[1:]) / d))
                offs.append(off)
            off += step
    return np.asarray(offs), np.asarray(rho)


def longest_run(offs, rho, thresh, step):
    best = (0, 0, 0)
    i = 0
    while i < len(rho):
        if rho[i] >= thresh:
            j = i
            while j + 1 < len(rho) and rho[j + 1] >= thresh:
                j += 1
            span = offs[j] - offs[i] + step
            if span > best[0]:
                best = (span, offs[i], offs[j] + step)
            i = j + 1
        else:
            i += 1
    return best


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--thresh", type=float, default=0.80)
    a = ap.parse_args()
    out = {}

    for name, p in PACKS.items():
        p = Path(p)
        print("=" * 78)
        if not p.exists():
            print(f"{name}: NOT PRESENT ({p})")
            continue
        b = p.read_bytes()[:4096]
        size = p.stat().st_size
        print(f"{name}   {size/1e6:.1f} MB   {p.name}")
        hdr = parse_scansoft_header(b)
        rec = {"path": str(p), "size": size}
        if hdr:
            rec["header"] = hdr
            print(f"  SCANSOFT header: type={hdr['type']!r} "
                  f"hdrlen={hdr['hdrlen']} ver={hdr['version']!r} "
                  f"lang={hdr['lang']!r} rate={hdr['rate']!r} "
                  f"voice={hdr['voice']!r}")
            if hdr["tail"]:
                print(f"    tail: {hdr['tail']!r}")
            h = hdr["hdrlen"]
            words = np.frombuffer(b[h:h + 128], "<u4")
            print(f"    first 16 u32 after header @0x{h:x}: "
                  + " ".join(f"{w:08x}" for w in words[:16]))
        else:
            print(f"  no SCANSOFT magic; first 32 bytes {b[:32].hex()}")
        # printable 4-char tags, a cheap chunk-table hint
        tags = sorted(set(re.findall(rb"[A-Za-z][A-Za-z0-9_]{3,15}",
                                     b[:2048])))
        if tags:
            print("    ascii tags in first 2 KB: "
                  + ", ".join(t.decode() for t in tags[:12]))

        offs, rho = pcm_scan(p)
        step = int(offs[1] - offs[0]) if len(offs) > 1 else 0
        frac = float((rho >= a.thresh).mean()) if len(rho) else 0.0
        span, lo, hi = longest_run(offs, rho, a.thresh, step)
        rec["pcm"] = {"blocks": int(len(rho)),
                      "median_rho": float(np.median(rho)) if len(rho) else 0,
                      "frac_pcm_like": frac,
                      "longest_run_bytes": int(span),
                      "run_lo": int(lo), "run_hi": int(hi)}
        print(f"  PCM scan: median lag-1 rho {np.median(rho):+.3f}   "
              f"{100*frac:.1f}% of blocks >= {a.thresh}")
        if span:
            print(f"    longest PCM-like run: {span/1e6:.2f} MB "
                  f"@ 0x{lo:x}..0x{hi:x}  "
                  f"(~{span/2/22050/60:.1f} min at 22 kHz, "
                  f"{span/2/8000/60:.1f} min at 8 kHz)")
        else:
            print("    NO PCM-like run — inventory is CODED, a decoder is "
                  "required")
        out[name] = rec

    print("=" * 78)
    print("READ")
    print("  speechify.vdb is the positive control: it IS raw 8 kHz PCM, so a")
    print("  high fraction there proves the scan works. A near-zero fraction")
    print("  elsewhere means that pack stores coded units, not waveforms.")
    p = DATA / "voicepack_probe.json"
    p.write_text(json.dumps(out, indent=1), encoding="utf-8")
    print(f"\nwrote {p}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
