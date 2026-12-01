"""S3 vs S4 in the 0-4 kHz band both engines actually have. Matched processing.

Everything upstream made this possible and nothing else has:
  * the audio is byte-identical to NOAA's own payload (wb_verify_bytes.py)
  * it is ONE production chain, identified (lame_id.py)
  * it is ONE speaker, ECAPA-verified with leave-one-out (wb_find_tom.py)
  * the text is the VERBATIM product text the engine was fed (wb_corpus.py)

So for the first time both arms can be pushed through the SAME processing and
compared on matched text. Above 4 kHz no comparison is possible -- our VDB has
nothing there and `tom16.vdb` would hallucinate it -- so the band is where both
engines genuinely have content.

    S4:  decode                       -> lowpass 4 kHz -> 8 kHz
    S3:  render 8 kHz -> 16 kHz -> LAME 3.92 -q2 -b24 -> decode
                                      -> lowpass 4 kHz -> 8 kHz

⚠ THE ASYMMETRY THIS RUN MEASURES RATHER THAN ASSUMES. S4's 0-4 kHz was coded
while LAME also spent bits on 4-6.3 kHz; ours had nothing up there, so every bit
went to 0-4 kHz and our band comes out LESS coding-degraded. That is a real
confound in our favour and it is quantified by the BITS control below: the same
wideband source encoded whole, versus lowpassed to 4 kHz first and then encoded.
Whatever that control shows is the amount of the S3-vs-S4 gap that is bit
allocation rather than engine.

CONTROLS, both required before the comparison is read:
  WITHIN-S4   two disjoint halves of the S4 files against each other. This is
              the noise floor; any S3-vs-S4 difference must clear it.
  BITS        the bit-allocation asymmetry above, in the same units.

PRE-REGISTERED
  S3-vs-S4 distance <= WITHIN-S4 floor
      -> the 0-4 kHz band is the SAME. Whatever makes S4 sound different is
         then either above 4 kHz (which we cannot render) or in timing.
  S3-vs-S4 distance > floor + BITS
      -> a real 0-4 kHz difference that is neither noise nor bit allocation.
  in between
      -> INCONCLUSIVE, reported as such.

    python s3_s4_matched_band.py --pairs 50
"""
import argparse
import json
import subprocess
import sys
import tempfile
import wave
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import wb_corpus                                                  # noqa: E402

TOMSET = HERE.parent / "data" / "wb_tom_subset.json"
LAME = Path(r"/home/wags/ctmp/lame_builds/lame-3.92.exe")
EXE = Path(r"/home/wags/ctmp/spfy_build_linux32/src/cli/spfy_synth")
TOM = HERE.parent.parent.parent / "en-US" / "tom"
WIDE = Path(r"/mnt/d/__crs/wayback/lub/20151024194956_wxradio_06.wav")
SR = 8000


def sh(c):
    subprocess.run(c, check=False, capture_output=True)


def ff(src, dst, extra):
    sh(["ffmpeg", "-y", "-loglevel", "error", "-i", str(src), "-ac", "1"]
       + extra + [str(dst)])
    return dst.exists() and dst.stat().st_size > 4000


def to_band(src, dst):
    """The shared measurement band: lowpass 4 kHz, then 8 kHz mono."""
    return ff(src, dst, ["-af", "lowpass=f=4000", "-ar", "8000",
                         "-c:a", "pcm_s16le"])


def through_chain(wav16, dst):
    m = dst.with_suffix(".mp3")
    sh([str(LAME), "--quiet", "-m", "m", "-b", "24", "-q", "2",
        str(wav16), str(m)])
    if not m.exists():
        return False
    return ff(m, dst, ["-ar", "16000", "-c:a", "pcm_s16le"])


def rd(p):
    with wave.open(str(p), "rb") as f:
        return np.frombuffer(f.readframes(f.getnframes()),
                             dtype="<i2").astype(np.float64)


def ltas(x, n=512):
    if len(x) < n * 8:
        return None
    w = np.hanning(n)
    P = np.array([np.abs(np.fft.rfft(x[i:i + n] * w)) ** 2
                  for i in range(0, len(x) - n, n // 2)])
    e = P.sum(axis=1)
    sp = P[e >= np.percentile(e, 60)].mean(axis=0)
    db = 10.0 * np.log10(np.maximum(sp, 1e-12))
    return db - db.max()


def formants(x, n=512):
    """Long-term F1/F2/F3 from LPC roots on voiced frames."""
    order = 12
    out = []
    for i in range(0, len(x) - n, n):
        f = x[i:i + n]
        if np.sqrt(np.mean(f * f)) < 300:
            continue
        w = f * np.hamming(n)
        r = np.correlate(w, w, "full")[n - 1:n + order].copy()
        if r[0] <= 0:
            continue
        r[0] *= 1.0001
        a = np.zeros(order + 1)
        a[0] = 1.0
        e = r[0]
        ok = True
        for k in range(1, order + 1):
            acc = r[k] + (np.dot(a[1:k], r[k - 1:0:-1]) if k > 1 else 0.0)
            kk = -acc / e
            an = a.copy()
            an[1:k] = a[1:k] + kk * a[k - 1:0:-1]
            an[k] = kk
            a = an
            e *= (1 - kk * kk)
            if e <= 0:
                ok = False
                break
        if not ok:
            continue
        rt = np.roots(a)
        rt = rt[np.imag(rt) > 0]
        if len(rt) < 3:
            continue
        fr = np.sort(np.angle(rt) * SR / (2 * np.pi))
        fr = fr[(fr > 180) & (fr < 3800)]
        if len(fr) >= 3:
            out.append(fr[:3])
    return np.median(np.array(out), axis=0) if len(out) >= 12 else None


def dist(a, b, lo=0.0, hi=4000.0):
    """RMS dB difference of two LTAS curves over a frequency range.

    ⚠ Banded, because a single 0-4 kHz number hides WHERE the difference is,
    and a level offset confined to the bottom band has a completely different
    cause from a broadband mismatch. Broadcast chains routinely high-pass at
    100-300 Hz, so a sub-400 Hz shelf is a chain signature, not an engine one."""
    n = min(len(a), len(b))
    f = np.fft.rfftfreq(512, 1.0 / SR)[:n]
    m = (f >= lo) & (f < hi)
    if not m.any():
        return float("nan")
    return float(np.sqrt(np.mean((a[:n][m] - b[:n][m]) ** 2)))


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    ap.add_argument("--pairs", type=int, default=50)
    a = ap.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    tom = {r["path"] for r in
           json.loads(TOMSET.read_text(encoding="utf-8"))}
    built, _sk = wb_corpus.build()
    pairs = [p for p in built if p["audio"] in tom][:a.pairs]
    print(f"{len(pairs)} matched pairs (byte-verified, Tom-verified, "
          f"verbatim text)\n")
    if len(pairs) < 12:
        print("too few pairs")
        return 1

    td = Path(tempfile.mkdtemp(prefix="mb_"))
    s4c, s3c, s4f, s3f = [], [], [], []
    for i, p in enumerate(pairs):
        b4 = td / f"s4_{i}.wav"
        if not to_band(p["audio"], b4):
            continue
        r8 = td / f"r_{i}.wav"
        sh([str(EXE), str(TOM / "tom.vin"), str(TOM / "tom8.vdb"),
            str(TOM / "tom.vcf"), p["text"][:1800], str(r8)])
        if not r8.exists():
            continue
        u16 = td / f"u_{i}.wav"
        ch = td / f"c_{i}.wav"
        b3 = td / f"s3_{i}.wav"
        if not ff(r8, u16, ["-ar", "16000", "-c:a", "pcm_s16le"]):
            continue
        if not through_chain(u16, ch) or not to_band(ch, b3):
            continue
        x4, x3 = rd(b4), rd(b3)
        c4, c3 = ltas(x4), ltas(x3)
        if c4 is None or c3 is None:
            continue
        s4c.append(c4)
        s3c.append(c3)
        f4, f3 = formants(x4), formants(x3)
        if f4 is not None and f3 is not None:
            s4f.append(f4)
            s3f.append(f3)
    print(f"usable: {len(s4c)} LTAS pairs, {len(s4f)} formant pairs\n")
    if len(s4c) < 10:
        print("too few usable")
        return 1

    m4, m3 = np.mean(s4c, axis=0), np.mean(s3c, axis=0)
    d_main = dist(m4, m3)

    # CONTROL 1: within-S4 spread, the noise floor.
    h1 = np.mean(s4c[0::2], axis=0)
    h2 = np.mean(s4c[1::2], axis=0)
    floor = dist(h1, h2)

    # CONTROL 2: the bit-allocation asymmetry, in the same units.
    w16 = td / "wb16.wav"
    wlp = td / "wblp.wav"
    bits = float("nan")
    aw_l = None
    if ff(WIDE, w16, ["-ar", "16000", "-c:a", "pcm_s16le"]) and \
            ff(WIDE, wlp, ["-af", "lowpass=f=4000", "-ar", "16000",
                           "-c:a", "pcm_s16le"]):
        cw, cl = td / "cw.wav", td / "cl.wav"
        bw, bl = td / "bw.wav", td / "bl.wav"
        if through_chain(w16, cw) and through_chain(wlp, cl) and \
                to_band(cw, bw) and to_band(cl, bl):
            aw, al = ltas(rd(bw)), ltas(rd(bl))
            if aw is not None and al is not None:
                aw_l = (aw, al)
                bits = dist(aw, al)

    freq = np.fft.rfftfreq(512, 1.0 / SR)
    # ⚠ The bottom band is printed at 50 Hz because a 400 Hz average hides
    # its shape, and the shape is what says whether it is a high-pass (a chain
    # signature) or something else. Tom's F0 is ~113 Hz, so a broadcast
    # high-pass at 100-300 Hz would sit right on the fundamental.
    print(f"LTAS, dB re peak\n{'Hz':>6s}{'S4':>9s}{'S3':>9s}{'S3-S4':>9s}")
    for f0 in list(range(0, 400, 50)) + list(range(400, 4000, 400)):
        w = 50 if f0 < 400 else 400
        m = (freq >= f0) & (freq < f0 + w)
        if not m.any():
            continue
        mark = "  <- F0" if f0 <= 113 < f0 + w else ""
        print(f"{f0:>6d}{m4[m].mean():>9.1f}{m3[m].mean():>9.1f}"
              f"{(m3[m] - m4[m]).mean():>9.1f}{mark}")

    print(f"\n{'band':<14s}{'S3 vs S4':>11s}{'within-S4':>11s}{'bits':>9s}")
    bands = [("0-400 Hz", 0.0, 400.0), ("400-4000 Hz", 400.0, 4000.0),
             ("0-4000 Hz all", 0.0, 4000.0)]
    banded = {}
    for nm, lo, hi in bands:
        dm = dist(m4, m3, lo, hi)
        fl = dist(h1, h2, lo, hi)
        bt = (dist(aw_l[0], aw_l[1], lo, hi) if aw_l else float("nan"))
        banded[nm] = (dm, fl, bt)
        print(f"{nm:<14s}{dm:>11.2f}{fl:>11.2f}{bt:>9.2f}")
    print("  ⚠ A shelf confined to the bottom band is a CHAIN signature "
          "(broadcast\n    high-pass at 100-300 Hz is routine), not an engine "
          "one. The band that\n    carries the voice is 400-4000.")

    if s4f:
        F4, F3 = np.median(s4f, axis=0), np.median(s3f, axis=0)
        print(f"\nlong-term formants (Hz), n={len(s4f)}")
        print(f"{'':<6s}{'F1':>8s}{'F2':>8s}{'F3':>8s}")
        print(f"{'S4':<6s}" + "".join(f"{v:>8.0f}" for v in F4))
        print(f"{'S3':<6s}" + "".join(f"{v:>8.0f}" for v in F3))
        print(f"{'diff':<6s}" + "".join(f"{v:>8.0f}" for v in (F3 - F4)))

    print("\nPRE-REGISTERED READING")
    if not np.isfinite(bits):
        print("  BITS control failed; the reading is not safe. Stop.")
        return 2
    dv, fv, bv = banded["400-4000 Hz"]
    print(f"\n  THE VOICE BAND (400-4000 Hz), read on its own:")
    if dv <= fv:
        print(f"    {dv:.2f} dB is at or below the within-S4 floor "
              f"({fv:.2f}) -- identical.")
    elif dv > fv + bv:
        print(f"    {dv:.2f} dB exceeds floor {fv:.2f} + bits {bv:.2f} -- a "
              f"real difference.")
    else:
        print(f"    {dv:.2f} dB sits inside floor {fv:.2f} + bits {bv:.2f} "
              f"= {fv + bv:.2f} -- within what\n    bit allocation alone "
              f"could produce. Not attributable to the engine.")
    if d_main <= floor:
        print(f"  ⭐ {d_main:.2f} dB is AT OR BELOW the within-S4 floor "
              f"({floor:.2f} dB).\n     The 0-4 kHz band is the SAME. "
              f"Whatever makes S4 sound different is\n     above 4 kHz, which "
              f"we cannot render, or in timing -- NOT in the shared\n"
              f"     spectrum.")
    elif d_main > floor + bits:
        print(f"  ⭐ {d_main:.2f} dB exceeds floor {floor:.2f} + bits "
              f"{bits:.2f} = {floor + bits:.2f}.\n     A real 0-4 kHz "
              f"difference that is neither noise nor bit allocation.")
    else:
        print(f"  {d_main:.2f} dB sits between the floor ({floor:.2f}) and "
              f"floor+bits ({floor + bits:.2f}).\n     INCONCLUSIVE -- the "
              f"gap is within what bit allocation alone could\n     produce. "
              f"Reported as such.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
