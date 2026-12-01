#!/usr/bin/env python3
"""Trace every slot of a rendered sentence back to the WORD it was cut from.

`vb_whyslot.py` answers "what was asked for and what was picked" and stops at
the unit id. That is enough when the fault is selection, and useless when the
fault is what the audio at that address actually contains. This goes one step
further and reads the source recording's own TextGrid at the exact millisecond
the unit points to.

    slot 4  z.0  uid 73276  ->  cle_20100527235106_CLENSHNW6 @ 65710 ms
                                phones tier says  Z      (0.030 s)
                                words  tier says  "is"

⚠ THE PHONE COLUMN IS A CONTROL THAT CANNOT FAIL and is printed only to prove
the address arithmetic. The units were BUILT from these TextGrids, so the phone
at that address agrees by construction; if it ever disagrees the address maths
is wrong, not the voice. The WORD column is the informative one -- it says
which word of which bulletin the sound was borrowed from, and the DURATION
column says whether the aligner gave it a plausible extent.

⚠ `local_pos` is relative to the unit's CHUNK, not the recording. A recording
longer than CHUNK_MS gets extra `indx` entries named `stem~k`, and only the
VDB's own index knows where chunk k starts:

    abs_ms = (indx_offset[stem~k] - indx_offset[stem]) / 8 + local_pos

⚠ `file_idx` is a STORED_ID, not an indx position. Our builds assign them
identically so direct indexing is correct HERE and would be wrong for tom.

    python vb_slotsrc.py donnasfix --hard 1
    python vb_slotsrc.py donnasfix --text "It is a pleasure." --phone zh
"""
import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
from collections import Counter

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, HERE)

from paths import BUILD, REPO  # noqa: E402
import vb_vin as V  # noqa: E402
import vb_prsl as P  # noqa: E402
import vb_listen as L  # noqa: E402
import vb_fe  # noqa: E402
from vb_addrcheck import read_indx  # noqa: E402
from vb_build1 import phone_index  # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

SYNTH = BUILD / "src" / "cli" / "spfy_synth.exe"
CORPUS = REPO / "reveng" / "en-US" / "donnart" / "output"
BPMS = 8                                  # bytes per ms, 8 kHz mu-law
# Which TextGrid set each build was actually cut from.
TGDIR = {"donnasfix": CORPUS / "audio_tg_sfix"}
# The FE's reduced symbols against MFA's ARPAbet: the SAME sound under two
# label sets, so a disagreement here is not an address error. `ax`/`ix` are the
# FE's reductions of AH/IH, `el`/`en` its syllabic L/N, `dx` its flap.
SAME = {("ix", "ih"), ("ax", "ah"), ("el", "l"), ("en", "n"),
        ("dx", "t"), ("dx", "d"), ("pau", "")}
_TIER = re.compile(r'name = "(\w+)"')
_IVAL = re.compile(r'intervals \[\d+\]:\s*xmin = ([\d.]+)\s*xmax = ([\d.]+)'
                   r'\s*text = "([^"]*)"')


def tg_tiers(path):
    """{'words': [(a, b, text)], 'phones': [...]} for one TextGrid."""
    try:
        txt = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return {}
    marks = [(m.start(), m.group(1)) for m in _TIER.finditer(txt)]
    out = {}
    for k, (pos, name) in enumerate(marks):
        end = marks[k + 1][0] if k + 1 < len(marks) else len(txt)
        out[name] = [(float(a), float(b), t)
                     for a, b, t in _IVAL.findall(txt, pos, end)]
    return out


def at(rows, t):
    """(text, a, b) of the interval containing t, or ('', 0, 0)."""
    for a, b, s in rows:
        if a <= t < b:
            return s, a, b
    return "", 0.0, 0.0


def dump(voice, text, wav):
    d = L.VOICES[voice]
    fd, path = tempfile.mkstemp(suffix=".jsonl")
    os.close(fd)
    env = {k: v for k, v in os.environ.items() if not k.startswith("SPFY_")}
    env["SPFY_UID_DUMP"] = path
    p = subprocess.run(
        [str(SYNTH), str(d / f"{voice}.vin"), str(d / f"{voice}8.vdb"),
         str(d / f"{voice}.vcf"), text, wav],
        capture_output=True, text=True, env=env, timeout=300)
    rows = []
    if p.returncode != 0:
        print((p.stderr or p.stdout)[:400], file=sys.stderr)
    else:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            for line in f:
                line = line.strip()
                if line.startswith("{"):
                    try:
                        rows.append(json.loads(line))
                    except ValueError:
                        pass
    os.unlink(path)
    return rows


def load(voice):
    d = L.VOICES[voice]
    vin = V.Riff(V.read_encoded(d / f"{voice}.vin"))
    vdb = V.Riff(V.read_encoded(d / f"{voice}8.vdb"))
    ver, udata = V.unit_version(vin)
    stride = V.UNIT_LAYOUT[ver]["size"]
    n = len(udata) // stride
    raw = np.frombuffer(udata, dtype=np.uint8,
                        count=n * stride).reshape(n, stride)
    off = dict((f[0], f[1]) for f in V.UNIT_FIELDS[ver])

    def u16(name):
        return (raw[:, off[name]].astype(np.int64)
                | (raw[:, off[name] + 1].astype(np.int64) << 8))

    idx = read_indx(vdb)
    names = [nm for _o, nm in idx[:-1]]
    base = {}
    for o, nm in idx[:-1]:
        base.setdefault(nm.split("~")[0], o)
    # chunk start, in ms, relative to the recording's own first byte
    chunk_ms = [(o - base[nm.split("~")[0]]) // BPMS for o, nm in idx[:-1]]
    f2n = {v: k for k, v in phone_index(vin.get(b"feat")).items()}
    return {"fi": u16("file_idx"), "lp": u16("local_pos"),
            "dl": u16("dur_like"),
            "pc": raw[:, off["phone_center"]].astype(np.int64),
            "names": names, "chunk_ms": chunk_ms,
            "l2f": P.labl_to_feat(vin), "f2n": f2n}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("voice", nargs="?", default="donnasfix")
    ap.add_argument("--text", default=None)
    ap.add_argument("--hard", type=int, default=None)
    ap.add_argument("--phone", default=None,
                    help="only slots whose REQUESTED phone is this")
    ap.add_argument("--tg", default=None)
    ap.add_argument("--cut", default=None,
                    help="write one wav per FE word here, and report each "
                         "word's REALISED extent and level")
    a = ap.parse_args()

    text = a.text or (L.HARD[a.hard - 1] if a.hard else None)
    if not text:
        print("give --text or --hard N", file=sys.stderr)
        return 1
    tgdir = (a.tg and __import__("pathlib").Path(a.tg)) \
        or TGDIR.get(a.voice, CORPUS / "audio_tg")

    wav = os.path.join(tempfile.gettempdir(), "vb_slotsrc.wav")
    rows = dump(a.voice, text, wav)
    if not rows:
        return 1
    U = load(a.voice)

    req, pick, emit = {}, {}, {}
    for j in rows:
        k = (j.get("phrase"), j.get("slot"))
        t = j.get("t")
        if t == "cands":
            req[k] = j.get("phone")
        elif t == "pick":
            pick[k] = j.get("uid")
        elif t == "emit":
            emit[k] = j

    # Name each slot with the FE word it belongs to, by walking the FE's own
    # phone sequence alongside the requested phones. pau slots are unclaimed.
    wordof = {}
    try:
        body = vb_fe.synth_bodies([text], L.VOICES[a.voice], a.voice)[0]
        flat = [(w, ph) for w, prons in vb_fe.parse_word_prons(body)
                for _st, ph in prons for _side in (0, 1)]
    except Exception as e:                     # noqa: BLE001
        print(f"(FE words unavailable: {e})")
        flat = []
    fp = 0
    for k in sorted(pick, key=lambda x: (x[0] or 0, x[1] or 0)):
        rq = req.get(k)
        nm = U["f2n"].get(rq >> 1, "?") if rq is not None else "?"
        if nm == "pau":
            continue
        if fp < len(flat) and flat[fp][1] == nm:
            wordof[k] = flat[fp][0]
            fp += 1
        else:                                   # resync on the next agreement
            for j in range(fp, min(fp + 6, len(flat))):
                if flat[j][1] == nm:
                    wordof[k] = flat[j][0]
                    fp = j + 1
                    break

    tgcache = {}
    print(f"{a.voice}: {text!r}")
    print(f"TextGrids: {tgdir}\n")
    print(f"{'word':>10s} {'slot':>4s} {'req':>5s} {'uid':>8s} {'ms':>5s} "
          f"{'src ph':>6s} {'src ms':>6s}  {'src word':<14s} recording")
    bad = Counter()
    for k in sorted(pick, key=lambda x: (x[0] or 0, x[1] or 0)):
        uid = pick[k]
        rq = req.get(k)
        rq_nm = U["f2n"].get(rq >> 1, "?") if rq is not None else "?"
        if a.phone and rq_nm != a.phone:
            continue
        fi = int(U["fi"][uid])
        nm = U["names"][fi] if 0 <= fi < len(U["names"]) else f"?{fi}"
        stem = nm.split("~")[0]
        ams = int(U["lp"][uid]) + (U["chunk_ms"][fi]
                                   if 0 <= fi < len(U["chunk_ms"]) else 0)
        dl = int(U["dl"][uid])
        if stem not in tgcache:
            tgcache[stem] = tg_tiers(tgdir / f"{stem}.TextGrid")
        tg = tgcache[stem]
        t = (ams + dl / 2.0) / 1000.0
        sph, pa, pb = at(tg.get("phones", []), t)
        sw, _wa, _wb = at(tg.get("words", []), t)
        sph_n = sph.strip().lower().rstrip("0123456789")
        if (sph_n and rq_nm and sph_n != rq_nm
                and (rq_nm, sph_n) not in SAME):
            bad[f"{rq_nm}->{sph_n}"] += 1
        print(f"{wordof.get(k, ''):>10s} {k[1]:4d} {rq_nm:>5s} {uid:8d} "
              f"{dl:5d} {sph_n or '-':>6s} {(pb - pa) * 1000:6.0f}  "
              f"{(sw or '-'):<14s} {stem} @{ams}")
    if bad:
        print("\n⚠ ADDRESS ARITHMETIC IS WRONG (this control cannot fail "
              "legitimately):")
        for kk, c in bad.most_common(10):
            print(f"    {kk}  x{c}")
    else:
        print("\naddress control: every unit lands inside its own phone "
              "interval")

    if a.cut:
        cut_words(a.cut, a.voice, wav, pick, emit, wordof)
    print(f"\nwav: {wav}")
    return 0


def cut_words(dirname, voice, wav, pick, emit, wordof):
    """One wav per FE word, from the emit records' own sample offsets.

    ⚠ REALISED extent, not the sum of dur_like. A run plays
    [first.local_pos, last.local_pos + last.dur_like), so a word split across
    two runs is not the same length as its units add up to, and a defect that
    is audible as "too short" has to be read off the output.
    """
    import pathlib
    import wave as _w
    out = pathlib.Path(dirname)
    out.mkdir(parents=True, exist_ok=True)
    with _w.open(wav, "rb") as w:
        sr, sw, ch = w.getframerate(), w.getsampwidth(), w.getnchannels()
        pcm = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2")

    order = sorted(pick, key=lambda x: (x[0] or 0, x[1] or 0))
    spans, cur, first = [], None, None
    for k in order:
        wd = wordof.get(k)
        e = emit.get(k)
        if e is None:
            continue
        if wd != cur:
            if cur is not None and first is not None:
                spans.append((cur, first, int(e["out"])))
            cur, first = wd, int(e["out"])
    if cur is not None and first is not None:
        spans.append((cur, first, len(pcm)))

    print(f"\nrealised per word -> {out}")
    print(f"{'word':>12s} {'ms':>6s} {'peak':>7s} {'rms':>7s} {'dip':>6s}")
    n = 0
    for wd, s, e in spans:
        seg = pcm[s:e].astype(np.float64)
        if seg.size < 8:
            continue
        ms = 1000.0 * seg.size / sr
        pk = 20 * np.log10(np.abs(seg).max() / 32768.0 + 1e-12)
        rms = 20 * np.log10(np.sqrt((seg * seg).mean()) / 32768.0 + 1e-12)
        # a "doubled" vowel is two energy peaks with a trough between them:
        # measure the deepest interior dip relative to the quieter peak
        nf = seg.size // 80
        dip = 0.0
        if nf >= 5:
            fr = seg[:nf * 80].reshape(nf, 80)
            env = 20 * np.log10(np.sqrt((fr * fr).mean(axis=1)) / 32768.0
                                + 1e-12)
            for i in range(1, nf - 1):
                lo = env[:i].max(), env[i:].max()
                dip = max(dip, min(lo) - env[i])
        n += 1
        tag = "  <<< two peaks" if dip > 9 else ""
        nm = (wd or "pau").replace("/", "_")
        with _w.open(str(out / f"{n:02d}_{nm}_{voice}.wav"), "wb") as o:
            o.setnchannels(ch)
            o.setsampwidth(sw)
            o.setframerate(sr)
            o.writeframes(pcm[s:e].tobytes())
        print(f"{nm:>12s} {ms:6.0f} {pk:7.1f} {rms:7.1f} {dip:6.1f}{tag}")


if __name__ == "__main__":
    sys.exit(main())
