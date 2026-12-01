#!/usr/bin/env python3
"""Render the same text through two arms, side by side, FOR LISTENING.

⭐ THE EAR IS THE ARBITER. `vb_selcompact.py` can prove the DP chose the same
units and `probe_bytes` can prove the VDB hands the decoder the same samples --
neither can say whether what came out sounds better. When audio moves, this is
what decides it.

Writes, per text:

    NN_a_<arm1>.wav
    NN_b_<arm2>.wav
    NN_ab.wav          the two spliced with 600 ms between   <- play this one
    reel_ab.wav        every pair end to end
    index.txt          which number is which sentence, and whether the two
                       renders are byte-identical

    py vb_ab.py --a donnaf0u --b donnaf0uc --probe eared
    py vb_ab.py --a donnaf0u --b donnaf0uc --file "examples/wisconsin cdw.txt"
"""
import argparse
import hashlib
import os
import subprocess
import sys
import wave
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, HERE)

from paths import DATA, REPO, SCRATCH, SYNTH_EXE   # noqa: E402
import vb_listen as L                              # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

PROBES = {"eared": "vb_eared_probe.txt", "general": "vb_general_probe.txt",
          "defect": "vb_defect_probe.txt"}


def vdir(v):
    if v not in L.VOICES:
        L.VOICES = L.discover()
    return L.VOICES[v]


def render(voice, text, out, extra=None):
    d = vdir(voice)
    env = {k: x for k, x in os.environ.items() if not k.startswith("SPFY_")}
    env.update(extra or {})
    pr = subprocess.run(
        [str(SYNTH_EXE), str(d / f"{voice}.vin"), str(d / f"{voice}8.vdb"),
         str(d / f"{voice}.vcf"), text, str(out)],
        capture_output=True, env=env, timeout=1800)
    if not os.path.isfile(out) or os.path.getsize(out) < 64:
        tail = pr.stderr.decode("utf-8", "replace").strip().splitlines()[-2:]
        raise SystemExit(f"{voice}: no audio -- " + " | ".join(tail))
    return out


def read_wav(p):
    with wave.open(str(p), "rb") as w:
        return w.getparams(), w.readframes(w.getnframes())


def write_wav(p, params, frames):
    with wave.open(str(p), "wb") as w:
        w.setparams(params)
        w.writeframes(frames)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--a", required=True)
    ap.add_argument("--b", required=True)
    ap.add_argument("--probe", default="eared", help="|".join(PROBES))
    ap.add_argument("--file", action="append", default=None,
                    help="a whole text file rendered as ONE item; repeatable")
    ap.add_argument("--out", default=None)
    ap.add_argument("--env-a", action="append", default=None,
                    help="KEY=VALUE for the A render only")
    ap.add_argument("--env-b", action="append", default=None,
                    help="⭐ KEY=VALUE for the B render only -- lets you A/B a "
                         "KNOB against itself on ONE voice, e.g. "
                         "--b <same voice> --env-b SPFY_JOIN_W_APPLY=1 "
                         "--env-b SPFY_JOIN_W=6 --env-b SPFY_JOIN_OFF=0")
    ap.add_argument("--gap-ms", type=int, default=600)
    ap.add_argument("--workers", type=int, default=min(12, os.cpu_count() or 8))
    a = ap.parse_args()

    items = []
    if a.file:
        for f in a.file:
            p = f if os.path.isabs(f) else str(REPO / f)
            txt = " ".join(open(p, encoding="utf-8", errors="replace")
                           .read().split())
            items.append((os.path.splitext(os.path.basename(p))[0], txt))
    else:
        p = DATA / PROBES.get(a.probe, a.probe)
        for i, line in enumerate(x.strip() for x in
                                 open(p, encoding="utf-8") if x.strip()):
            items.append((f"{i:02d}", line))

    out = a.out or str(SCRATCH / f"ab_{a.a}_vs_{a.b}")
    os.makedirs(out, exist_ok=True)
    print(f"{a.a}  vs  {a.b}   {len(items)} items -> {out}\n")

    ea = dict(kv.partition("=")[::2] for kv in (a.env_a or []))
    eb = dict(kv.partition("=")[::2] for kv in (a.env_b or []))
    if ea or eb:
        print(f"  env A {ea}\n  env B {eb}\n")

    def one(k):
        name, text = items[k]
        pa = os.path.join(out, f"{name}_a_{a.a}.wav")
        pb = os.path.join(out, f"{name}_b_{a.b}.wav")
        render(a.a, text, pa, ea)
        render(a.b, text, pb, eb)
        (par, fa), (_pb, fb) = read_wav(pa), read_wav(pb)
        sil = b"\x00" * (a.gap_ms * par.framerate // 1000 * par.sampwidth
                         * par.nchannels)
        write_wav(os.path.join(out, f"{name}_ab.wav"), par, fa + sil + fb)
        same = hashlib.md5(fa).hexdigest() == hashlib.md5(fb).hexdigest()
        return name, text, same, par, fa + sil + fb

    with ThreadPoolExecutor(max_workers=a.workers) as ex:
        rows = list(ex.map(one, range(len(items))))

    params = rows[0][3]
    reel = b""
    gap = b"\x00" * (1200 * params.framerate // 1000 * params.sampwidth)
    with open(os.path.join(out, "index.txt"), "w", encoding="utf-8") as f:
        f.write(f"a = {a.a}\nb = {a.b}\n\n")
        for name, text, same, _p, blob in rows:
            mark = "identical" if same else "DIFFERS  "
            f.write(f"{name}  {mark}  {text}\n")
            print(f"  {name}  {mark}  {text[:78]}")
            reel += blob + gap
    write_wav(os.path.join(out, "reel_ab.wav"), params, reel)
    n_diff = sum(1 for r in rows if not r[2])
    print(f"\n  {len(rows)-n_diff}/{len(rows)} byte-identical, "
          f"{n_diff} differ -- play {os.path.join(out, 'reel_ab.wav')}")
    print("  each pair is A then B with a 600 ms gap; pairs are 1.2 s apart.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
