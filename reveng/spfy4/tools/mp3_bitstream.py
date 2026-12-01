"""Fingerprint an MP3 encoder from the bitstream, with no tags of any kind.

The 874-file NOAA chain has no Xing, no LAME tag and no ID3 -- but a Layer III
stream is not anonymous. Every frame carries side info describing choices the
encoder MADE, and different encoders make them differently:

  main_data_begin   THE BIT RESERVOIR. A frame may point backwards into
                    previous frames' unused space. Quality encoders use it
                    constantly; simple, real-time and hardware encoders often
                    never do (always 0). This is the single strongest split.
  table_select      which Huffman tables the rate loop picked, per region.
                    A direct readout of the encoder's search strategy.
  block_type        how often it switches to short blocks on transients.
  scalefac_compress LSF packs scalefactors with a 9-bit selector; the subset an
                    encoder actually emits is narrow and characteristic.
  global_gain       the quantiser operating point, and its spread.
  protection_bit    whether CRC is written at all -- a build-time convention.
  private/copyright/original, padding -- flags most encoders leave at a fixed
                    value, so a nonzero one is a fingerprint on its own.

⚠ THIS NAMES A FAMILY, NOT A PRODUCT. The honest output is "consistent with X,
excludes Y", and the only way to say even that is to encode reference material
LOCALLY at identical settings and compare. `--reference` does exactly that, so
every claim has a control produced on this machine.

MPEG2 LSF mono geometry, which is what the NOAA chain is:
    header 4 | CRC 2 if protection_bit==0 | side info 9 | main data
    side info = main_data_begin(8) private(1) then ONE granule:
        part2_3_length(12) big_values(9) global_gain(8) scalefac_compress(9)
        window_switching(1) [block_type(2) mixed(1) tbl(5)x2 subgain(3)x3
                             | tbl(5)x3 region0(4) region1(3)]
        scalefac_scale(1) count1table_select(1)          = 72 bits = 9 bytes

    python mp3_bitstream.py --manifest ...json --filter 16000,24
    python mp3_bitstream.py --reference /home/wags/ctmp/ref.wav
"""
import argparse
import json
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path

BR_V2L3 = [0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160, 0]
BR_V1L3 = [0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320, 0]
SR_TAB = {3: (44100, 48000, 32000), 2: (22050, 24000, 16000),
          0: (11025, 12000, 8000)}


class Bits:
    def __init__(self, b):
        self.b, self.p = b, 0

    def get(self, n):
        v = 0
        for _ in range(n):
            byte = self.p >> 3
            if byte >= len(self.b):
                return v << 1
            v = (v << 1) | ((self.b[byte] >> (7 - (self.p & 7))) & 1)
            self.p += 1
        return v


def frames(b):
    """Yield (offset, header_int, framelen) walking the stream by frame size."""
    i = 0
    if b[:3] == b"ID3":
        i = 10 + ((b[6] & 0x7F) << 21 | (b[7] & 0x7F) << 14
                  | (b[8] & 0x7F) << 7 | (b[9] & 0x7F))
    n = 0
    while i < len(b) - 4:
        if b[i] != 0xFF or (b[i + 1] & 0xE0) != 0xE0:
            i += 1
            continue
        h = int.from_bytes(b[i:i + 4], "big")
        ver, lay = (h >> 19) & 3, (h >> 17) & 3
        bri, sri = (h >> 12) & 15, (h >> 10) & 3
        if ver == 1 or lay != 1 or bri in (0, 15) or sri == 3:
            i += 1
            continue
        sr = SR_TAB[ver][sri]
        br = (BR_V1L3 if ver == 3 else BR_V2L3)[bri] * 1000
        pad = (h >> 9) & 1
        spf = 1152 if ver == 3 else 576
        flen = (spf // 8) * br // sr + pad
        if flen < 24:
            i += 1
            continue
        yield i, h, flen, ver
        n += 1
        i += flen
    return


def parse_side(b, off, h, ver):
    """LSF mono only (which is the chain in question)."""
    # ⚠ Header bit map, which a first pass got wrong and which invalidated
    # every side-info field downstream of it:
    #   16 protection (0 = CRC PRESENT)   9 padding   8 private
    #    3 copyright                      2 original  1-0 emphasis
    # Reading protection at bit 8 shifts the side info by the 2 CRC bytes and
    # turns every field into uniform noise -- which is exactly how it was
    # caught, since 1-bit fields came out 50/50 on both the corpus and the
    # local reference.
    mono = ((h >> 6) & 3) == 3
    prot = ((h >> 16) & 1) == 0
    q = off + 4 + (2 if prot else 0)
    if ver == 3 or not mono:
        return None
    s = Bits(b[q:q + 9])
    d = {"main_data_begin": s.get(8), "private": s.get(1),
         "part2_3_length": s.get(12), "big_values": s.get(9),
         "global_gain": s.get(8), "scalefac_compress": s.get(9)}
    wsf = s.get(1)
    d["window_switching"] = wsf
    if wsf:
        d["block_type"] = s.get(2)
        d["mixed"] = s.get(1)
        d["tables"] = (s.get(5), s.get(5))
        d["subblock_gain"] = (s.get(3), s.get(3), s.get(3))
        d["region0"] = d["region1"] = None
    else:
        d["block_type"] = 0
        d["mixed"] = 0
        d["tables"] = (s.get(5), s.get(5), s.get(5))
        d["region0"] = s.get(4)
        d["region1"] = s.get(3)
    d["scalefac_scale"] = s.get(1)
    d["count1table"] = s.get(1)
    d["protection"] = prot
    d["padding"] = (h >> 9) & 1
    d["copyright"] = (h >> 3) & 1
    d["original"] = (h >> 2) & 1
    d["emphasis"] = h & 3
    return d


def profile(paths, cap=400):
    agg = {k: Counter() for k in
           ("main_data_begin", "block_type", "scalefac_compress", "tables",
            "region0", "region1", "scalefac_scale", "count1table", "private",
            "protection", "padding", "copyright", "original", "emphasis")}
    gg, p23, bv = [], [], []
    nfr = nfile = 0
    for p in paths[:cap]:
        try:
            b = Path(p).read_bytes()
        except Exception:
            continue
        got = 0
        for off, h, _fl, ver in frames(b):
            d = parse_side(b, off, h, ver)
            if d is None:
                break
            for k in agg:
                v = d.get(k)
                agg[k][v if not isinstance(v, tuple) else v] += 1
            gg.append(d["global_gain"])
            p23.append(d["part2_3_length"])
            bv.append(d["big_values"])
            got += 1
            nfr += 1
        if got:
            nfile += 1
    return agg, gg, p23, bv, nfr, nfile


def report(name, agg, gg, p23, bv, nfr, nfile):
    import statistics as st
    print(f"\n=== {name} ===")
    print(f"  {nfile} files, {nfr} frames parsed")
    if not nfr:
        print("  nothing parsed")
        return
    mdb = agg["main_data_begin"]
    zero = 100.0 * mdb.get(0, 0) / nfr
    print(f"  BIT RESERVOIR  main_data_begin == 0 on {zero:.1f}% of frames")
    print(f"                 top values: " + ", ".join(
        f"{k}:{100.0 * v / nfr:.1f}%" for k, v in mdb.most_common(6)))
    print(f"                 -> {'NEVER used' if zero > 99.5 else ('rarely used' if zero > 80 else 'used routinely')}")
    bt = agg["block_type"]
    print(f"  BLOCK TYPE     " + ", ".join(
        f"{k}:{100.0 * v / nfr:.1f}%" for k, v in bt.most_common()))
    tb = agg["tables"]
    print(f"  HUFFMAN TABLES {len(tb)} distinct combos; top: " + ", ".join(
        f"{k}:{100.0 * v / nfr:.0f}%" for k, v in tb.most_common(4)))
    sc = agg["scalefac_compress"]
    print(f"  scalefac_compress: {len(sc)} distinct; top " + ", ".join(
        f"{k}:{100.0 * v / nfr:.0f}%" for k, v in sc.most_common(5)))
    for k in ("region0", "region1", "scalefac_scale", "count1table",
              "private", "protection", "padding", "copyright", "original",
              "emphasis"):
        c = agg[k]
        print(f"  {k:<17s} " + ", ".join(
            f"{a}:{100.0 * v / nfr:.0f}%" for a, v in c.most_common(4)))
    print(f"  global_gain    median {st.median(gg):.0f} "
          f"range {min(gg)}-{max(gg)}")
    print(f"  part2_3_length median {st.median(p23):.0f} "
          f"range {min(p23)}-{max(p23)}")
    print(f"  big_values     median {st.median(bv):.0f} "
          f"range {min(bv)}-{max(bv)}")


def make_refs(src, sr, kbps, outdir):
    """Reference encodes produced HERE, at the chain's exact settings."""
    outdir.mkdir(parents=True, exist_ok=True)
    made = []
    lame = Path(r"/home/wags/Documents/Speechify/examples/lame.exe")
    if lame.exists():
        o = outdir / "lame_exe.mp3"
        subprocess.run([str(lame), "--quiet", "-m", "m", "--resample",
                        str(sr / 1000.0), "-b", str(kbps), str(src), str(o)],
                       check=False)
        if o.exists():
            made.append(("lame.exe (repo copy)", [o]))
    for tag, args in (("ffmpeg libmp3lame",
                       ["-c:a", "libmp3lame"]),
                      ("ffmpeg libshine", ["-c:a", "libshine"])):
        o = outdir / (tag.split()[-1] + ".mp3")
        r = subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i",
                            str(src), "-ac", "1", "-ar", str(sr), "-b:a",
                            f"{kbps}k"] + args + [str(o)],
                           capture_output=True, check=False)
        if o.exists() and o.stat().st_size > 1000:
            made.append((tag, [o]))
    return made


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    ap.add_argument("--manifest", default="")
    ap.add_argument("roots", nargs="*")
    ap.add_argument("--filter", default="",
                    help="'sr,kbps' -- keep only that chain, e.g. 16000,24")
    ap.add_argument("--cap", type=int, default=400)
    ap.add_argument("--reference", default="",
                    help="a WAV to encode locally at the same settings")
    a = ap.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    files = []
    if a.manifest:
        files += [r["path"] for r in
                  json.loads(Path(a.manifest).read_text(encoding="utf-8"))]
    for r in a.roots:
        p = Path(r)
        files += [str(x) for x in p.rglob("*.mp3")] if p.is_dir() else [str(p)]
    files = [f for f in files if f.lower().endswith(".mp3")]

    want_sr = want_br = None
    if a.filter:
        want_sr, want_br = (int(x) for x in a.filter.split(","))
        keep = []
        for f in files:
            try:
                b = Path(f).read_bytes()[:200000]
            except Exception:
                continue
            for off, h, _fl, ver in frames(b):
                sr = SR_TAB[ver][(h >> 10) & 3]
                br = (BR_V1L3 if ver == 3 else BR_V2L3)[(h >> 12) & 15]
                if sr == want_sr and br == want_br:
                    keep.append(f)
                break
        files = keep
    print(f"{len(files)} files match" + (f" ({a.filter})" if a.filter else ""))
    if not files:
        return 1
    report("NOAA CHAIN", *profile(files, a.cap))

    if a.reference:
        with tempfile.TemporaryDirectory() as td:
            for tag, outs in make_refs(Path(a.reference), want_sr or 16000,
                                       want_br or 24, Path(td)):
                report(f"REFERENCE: {tag}",
                       *profile([str(o) for o in outs], a.cap))
        print("\n⚠ Compare the RESERVOIR line first. If the NOAA chain never "
              "uses it and every\n  local LAME build does, LAME is excluded "
              "regardless of what any tag says.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
