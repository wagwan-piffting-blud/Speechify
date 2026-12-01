"""Which picks change between two SPFY_* arms of one render (s2m 16 kHz by default), with the word, phone and the
emit time of each changed slot (word mapping as in spfy/test/oracle/slot_words.py).
  python pick_diff.py VOICE_DIR TEXT_FILE "K=V,K=V" [--plain]   (arm B = the given env, arm A = none)"""
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

SYNTH = "/home/wags/ctmp/spfy_build_linux32/src/cli/spfy_synth"


def run(vd, tf, env, plain, td, tag):
    dump = Path(td) / f"{tag}.ndjson"
    flags = ["--no-s2m"] if plain else ["--s2m", "--16k"]
    base = {k: v for k, v in os.environ.items() if not k.startswith("SPFY_")}
    r = subprocess.run([SYNTH, "-s", "--no-update-check", *flags, "-f", tf, vd, str(Path(td) / f"{tag}.wav")],
                       capture_output=True, text=True,
                       env={**base, **env, "SPFY_UID_DUMP": str(dump), "SPFY_FE_RAW_DUMP": "1"})
    ev = [json.loads(ln) for ln in dump.read_text().splitlines()]
    raw = " ".join(ln for ln in r.stderr.splitlines() if ln.startswith("[fe-raw]"))
    return ev, raw


def word_of(ev, raw):
    words = [(w, re.findall(r"([a-z]+)\(p", body))
             for w, body in re.findall(r"<([^\s>]+) \([^)]*\)[^\[]*\[(.*?)\] >", raw)]
    picks = sorted((e for e in ev if e["t"] == "pick"), key=lambda e: (e["phrase"], e["slot"]))
    centre = {(e["phrase"], e["slot"]): e["phone"] for e in ev if e["t"] == "cands"}
    pau, sp = None, []
    for p in picks:
        c = centre.get((p["phrase"], p["slot"]), -1)
        if pau is None:
            pau = {c & ~1, c | 1}
        if c not in pau:
            sp.append(p)
    out, k = {}, 0
    for w, ph in words:
        for q in ph:
            for h in "12":
                if k < len(sp):
                    out[(sp[k]["phrase"], sp[k]["slot"])] = (w, q + h)
                k += 1
    return out


def main():
    vd, tf = sys.argv[1], sys.argv[2]
    env = dict(x.split("=", 1) for x in sys.argv[3].split(",") if x)
    plain = "--plain" in sys.argv
    with tempfile.TemporaryDirectory() as td:
        ea, raw = run(vd, tf, {}, plain, td, "a")
        eb, _ = run(vd, tf, env, plain, td, "b")
    words = word_of(ea, raw)
    sr = 8000 if plain else 16000
    pa = {(e["phrase"], e["slot"]): e["uid"] for e in ea if e["t"] == "pick"}
    pb = {(e["phrase"], e["slot"]): e["uid"] for e in eb if e["t"] == "pick"}
    tb = {}
    for e in ea:
        if e["t"] == "emit":
            k = (e["phrase"], e["slot"])
            tb[k] = min(tb.get(k, e["out"]), e["out"])
    ch = [k for k in sorted(pa) if pa[k] != pb.get(k)]
    print(f"{Path(tf).stem}: {len(ch)} of {len(pa)} picks change (arm A uid -> arm B uid)")
    for k in ch:
        w, ph = words.get(k, ("(pause)", "pau"))
        t = tb.get(k)
        print(f"  {'%.2fs' % (t / sr) if t is not None else '   -  '}  {w:14s} {ph:5s} {pa[k]:7d} -> {pb.get(k)}")


if __name__ == "__main__":
    main()
