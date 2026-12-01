"""Read the FULL LAME info tag from the real recordings, not just the version.

[[reference_codec_cannot_reach_the_gap]] established the files are stamped
"LAME 3.92" and that the genuine 3.92 binary (`examples/lame.exe`) still stops
0.074 short. But only the VERSION STRING was ever read. The LAME extension to
the Xing/Info frame also records, in the file itself:

    lowpass cutoff (100 Hz units)   ATH type        noise shaping
    quality (qval)                  stereo mode     source sample rate
    bitrate / VBR method            encoder delay   encoder padding

Those are the encoder's ACTUAL settings, written by the encoder that made the
file. If our invocation differs on any of them, the channel simulation has been
wrong in a knowable way and can be corrected exactly rather than guessed at --
and the lowpass in particular is the single biggest determinant of how much
high-frequency detail survives, which is what an NCC at 40 ms is sensitive to.

Also decodes OUR OWN `lame392_chain()` output through the same parser, so the
two are compared field by field rather than against documentation.

⚠ Encoder delay/padding matter separately: they set the time origin. A delay
mismatch shifts every window and would depress NCC for a reason that has
nothing to do with the audio.
"""
import argparse
import json
import struct
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

import differential as D                                      # noqa: E402
import office_gap as og                                       # noqa: E402

DATA = Path(__file__).resolve().parent.parent / "data"

SR_TABLE = {0: 44100, 1: 48000, 2: 32000, 3: 0}
MPEG_SR = {3: (44100, 48000, 32000), 2: (22050, 24000, 16000),
           0: (11025, 12000, 8000)}
STEREO_MODE = {0: "mono", 1: "stereo", 2: "dual", 3: "joint", 4: "force",
               5: "auto", 6: "intensity", 7: "undefined"}
VBR_METHOD = {0: "unknown", 1: "CBR", 2: "ABR", 3: "VBR-rh", 4: "VBR-mtrh",
              5: "VBR-mt", 8: "CBR-2pass", 9: "ABR-2pass"}
SRC_SR = {0: "<=32k", 1: "44.1k", 2: "48k", 3: ">48k"}


def find_first_frame(b):
    """-> (offset, mpeg_version_bits, sample_rate, channels) of frame 1."""
    i = 0
    if b[:3] == b"ID3":
        size = ((b[6] & 0x7F) << 21 | (b[7] & 0x7F) << 14
                | (b[8] & 0x7F) << 7 | (b[9] & 0x7F))
        i = 10 + size
    while i < len(b) - 4:
        if b[i] == 0xFF and (b[i + 1] & 0xE0) == 0xE0:
            ver = (b[i + 1] >> 3) & 0x03          # 3=MPEG1, 2=MPEG2, 0=MPEG2.5
            sr_i = (b[i + 2] >> 2) & 0x03
            chan = (b[i + 3] >> 6) & 0x03
            if ver in MPEG_SR and sr_i < 3:
                return i, ver, MPEG_SR[ver][sr_i], (1 if chan == 3 else 2)
        i += 1
    return None, None, None, None


def parse(path):
    b = Path(path).read_bytes()
    off, ver, sr, ch = find_first_frame(b)
    if off is None:
        return None
    out = {"stream_sr": sr, "channels": ch,
           "mpeg": {3: "1", 2: "2", 0: "2.5"}.get(ver)}
    # Xing/Info sits at a fixed offset inside the first frame that depends on
    # MPEG version and channel count.
    for cand in (off + 36, off + 21, off + 13):
        if b[cand:cand + 4] in (b"Xing", b"Info"):
            x = cand
            break
    else:
        return out | {"tag": None}
    out["tag"] = b[x:x + 4].decode()
    flags = struct.unpack(">I", b[x + 4:x + 8])[0]
    p = x + 8
    if flags & 1:
        out["frames"] = struct.unpack(">I", b[p:p + 4])[0]
        p += 4
    if flags & 2:
        out["bytes"] = struct.unpack(">I", b[p:p + 4])[0]
        p += 4
    if flags & 4:
        p += 100
    if flags & 8:
        out["xing_quality"] = struct.unpack(">I", b[p:p + 4])[0]
        p += 4
    enc = b[p:p + 9]
    if not enc.startswith(b"LAME") and not enc.startswith(b"L3.99"):
        return out | {"encoder": enc.decode("latin1", "replace").strip()}
    out["encoder"] = enc.decode("latin1", "replace").strip()
    t = b[p:p + 36]
    if len(t) < 36:
        return out
    out["revision"] = t[9] >> 4
    out["vbr_method"] = VBR_METHOD.get(t[9] & 0x0F, str(t[9] & 0x0F))
    out["lowpass_hz"] = t[10] * 100
    enc_flags = t[19]
    out["ath_type"] = enc_flags & 0x0F
    out["nspsytune"] = bool(enc_flags & 0x10)
    out["nssafejoint"] = bool(enc_flags & 0x20)
    out["bitrate_kbps"] = t[20]
    d = (t[21] << 4) | (t[22] >> 4)
    pad = ((t[22] & 0x0F) << 8) | t[23]
    out["enc_delay"] = d
    out["enc_padding"] = pad
    misc = t[24]
    out["src_sample_rate"] = SRC_SR.get(misc & 0x03)
    out["unwise"] = bool(misc & 0x04)
    out["stereo_mode"] = STEREO_MODE.get((misc >> 3) & 0x07)
    out["noise_shaping"] = misc >> 6
    out["mp3_gain"] = t[25]
    return out


FIELDS = ("encoder", "mpeg", "stream_sr", "channels", "bitrate_kbps",
          "vbr_method", "lowpass_hz", "ath_type", "noise_shaping",
          "stereo_mode", "src_sample_rate", "enc_delay", "enc_padding",
          "nspsytune", "unwise")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--files", type=int, default=120)
    a = ap.parse_args()

    rows = og.corpus()[:a.files]
    real = []
    for r in rows:
        t = parse(r["audio"])
        if t:
            t["office"] = r["office"]
            real.append(t)
    print(f"parsed {len(real)} real recordings\n")

    tmp = Path(tempfile.mkdtemp(prefix="ltag_"))
    clean = og.render("Today sunny with highs in the upper 70s and northwest "
                      "winds 10 to 15 miles per hour.", tmp / "c.wav")
    ours = None
    if clean:
        mp3 = tmp / "ours.392.mp3"
        subprocess.run([str(D.LAME392), "-b", "24", "-m", "m",
                        "--resample", "16", "--quiet", str(clean), str(mp3)],
                       capture_output=True, check=False)
        if mp3.exists():
            ours = parse(mp3)

    print("=" * 78)
    print("LAME INFO TAG — REAL RECORDINGS vs OUR lame392_chain()")
    print(f"  {'field':<18s}{'ours':>14s}   real (value: count)")
    print("-" * 78)
    mismatch = []
    for f in FIELDS:
        c = Counter(str(x.get(f)) for x in real)
        top = c.most_common(3)
        mine = str(ours.get(f)) if ours else "?"
        shown = "  ".join(f"{v}:{n}" for v, n in top)
        flag = ""
        if ours and top and top[0][0] != mine:
            flag = "   <-- MISMATCH"
            mismatch.append((f, mine, top[0][0]))
        print(f"  {f:<18s}{mine:>14s}   {shown}{flag}")

    print("\n" + "=" * 78)
    if not ours:
        print("could not encode a reference with lame.exe")
    elif mismatch:
        print("SETTINGS OUR CHANNEL GETS WRONG (fix these before any further")
        print("channel modelling — they are read from the files, not guessed):")
        for f, mine, theirs in mismatch:
            print(f"  {f:<18s} ours={mine:<12s} real={theirs}")
    else:
        print("Every recorded setting already matches. The residual gap is NOT")
        print("an encoder-settings problem, and no LAME invocation will close it.")

    p = DATA / "lame_tag.json"
    p.write_text(json.dumps({"ours": ours, "real": real}, indent=1),
                 encoding="utf-8")
    print(f"\nwrote {p}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
