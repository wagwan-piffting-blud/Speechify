#!/usr/bin/env python3
"""One sentence, one slot per line: what was asked for, and what was played.

For chasing a SPECIFIC audible defect back to a specific unit. "Boaters should
exercise caution" coming out as "boaters should xwavesize caution" is a claim
about a handful of slots, and every layer that could produce it leaves a
different signature here:

    request     the phone the FE asked for, from the `cands` record's ctx5[2]
    pool        how many candidates preselection offered -- 9,603 means the
                (92,c,92) last resort fired and there was no context constraint
                at all, 0 means the slot had nothing
    pick        the uid the DP chose, and the phone THAT unit carries
    source      which recording and offset the audio comes from, so a wrong
                word can be traced to the recording that mislabelled it
    run         units emitted as one contiguous read; a run break is a join

⚠ REQUEST vs PICK IS THE FIRST QUESTION AND IT IS USUALLY NOT THE ANSWER.
Selection carries the requested phone in essentially every slot on this voice,
so a mismatch column of all-zeros is expected and means the fault is in what
the LABEL describes, not in what was chosen.

    python vb_whyslot.py donnadrop --text "Thanks."
    python vb_whyslot.py donnadrop --hard 12 --context 3
"""
import argparse
import json
import os
import subprocess
import sys
import tempfile
from collections import Counter

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, HERE)

from paths import BUILD  # noqa: E402
import vb_vin as V  # noqa: E402
import vb_prsl as P  # noqa: E402
import vb_listen as L  # noqa: E402
import vb_fe  # noqa: E402
from vb_addrcheck import read_indx  # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

SYNTH = BUILD / "src" / "cli" / "spfy_synth.exe"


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
    if p.returncode != 0:
        print((p.stderr or p.stdout)[:400], file=sys.stderr)
        return None
    rows = []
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


def load_units(voice):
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

    names = [nm for _o, nm in read_indx(vdb)[:-1]]
    return {"fi": u16("file_idx"), "lp": u16("local_pos"),
            "dl": u16("dur_like"),
            "pc": raw[:, off["phone_center"]].astype(np.int64),
            "names": names, "l2f": P.labl_to_feat(vin),
            "phones": V.phone_names(vin) if hasattr(V, "phone_names") else None}


def phone_table(voice):
    """feat id -> name, from the template's feat['name'] block."""
    d = L.VOICES[voice]
    vin = V.Riff(V.read_encoded(d / f"{voice}.vin"))
    feat = vin.get(b"feat")
    try:
        from vb_build1 import phone_index
        return {v: k for k, v in phone_index(feat).items()}
    except Exception:                       # noqa: BLE001 -- names are cosmetic
        return {}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("voice", nargs="?", default="donnadrop")
    ap.add_argument("--text", default=None)
    ap.add_argument("--hard", type=int, default=None,
                    help="1-based index into vb_listen.HARD")
    ap.add_argument("--wav", default=None)
    a = ap.parse_args()

    text = a.text
    if a.hard:
        text = L.HARD[a.hard - 1]
    if not text:
        print("give --text or --hard N", file=sys.stderr)
        return 1

    wav = a.wav or os.path.join(tempfile.gettempdir(), "vb_whyslot.wav")
    rows = dump(a.voice, text, wav)
    if rows is None:
        return 1
    U = load_units(a.voice)
    PN = phone_table(a.voice)

    req, pool, pick, emit = {}, {}, {}, {}
    for j in rows:
        t = j.get("t")
        k = (j.get("phrase"), j.get("slot"))
        if t == "cands":
            req[k] = j.get("phone")
            pool[k] = len(j.get("uids") or [])
        elif t == "pick":
            pick[k] = j.get("uid")
        elif t == "emit":
            emit[k] = j

    # The FE's own words, so a slot can be named rather than counted.
    words = []
    try:
        body = vb_fe.synth_bodies([text], L.VOICES[a.voice], a.voice)[0]
        words = [w for w, _p in vb_fe.parse_word_prons(body)]
    except Exception as e:                  # noqa: BLE001
        print(f"(word labels unavailable: {e})")

    print(f"{a.voice}: {text!r}")
    if words:
        print(f"FE says: {' '.join(words)}")
    print(f"{len(pick)} slots, {len(set(U['fi'][u] for u in pick.values() if u is not None))} "
          f"source recordings\n")
    print(f"{'slot':>5s} {'req':>5s} {'pool':>6s} {'uid':>8s} {'got':>5s} "
          f"{'ok':>3s} {'lp':>7s} {'dur':>5s} {'k/run':>7s}  recording")
    prev_fi = prev_lp = None
    mism = 0
    runs = 0
    for k in sorted(pick, key=lambda x: (x[0] or 0, x[1] or 0)):
        uid = pick[k]
        rq = req.get(k)
        rq_ph = None if rq is None else rq >> 1
        side = None if rq is None else rq & 1
        got = int(U["l2f"].get(int(U["pc"][uid]), -1)) if uid is not None else -1
        ok = "" if rq_ph is None else ("ok" if got == rq_ph else "NO")
        if ok == "NO":
            mism += 1
        fi = int(U["fi"][uid])
        lp = int(U["lp"][uid])
        dl = int(U["dl"][uid])
        e = emit.get(k, {})
        run = f"{e.get('k','')}/{e.get('run','')}"
        if e.get("k") == 0:
            runs += 1
        name = U["names"][fi] if 0 <= fi < len(U["names"]) else f"?{fi}"
        rq_nm = PN.get(rq_ph, rq_ph)
        got_nm = PN.get(got, got)
        cont = "" if (prev_fi == fi and prev_lp is not None
                      and abs(lp - prev_lp) < 200) else "  <- new source"
        print(f"{k[1]:5d} {str(rq_nm) + ('.' + str(side) if side is not None else ''):>5s} "
              f"{pool.get(k, 0):6d} {uid:8d} {str(got_nm):>5s} {ok:>3s} "
              f"{lp:7d} {dl:5d} {run:>7s}  {name}{cont}")
        prev_fi, prev_lp = fi, lp

    print(f"\n{mism} slot(s) where the pick does NOT carry the requested phone")
    print(f"{runs} contiguous runs over {len(pick)} slots "
          f"= {runs - 1} joins")
    src = Counter(U["names"][int(U["fi"][u])] for u in pick.values()
                  if u is not None)
    print("\nunits per source recording:")
    for nm, c in src.most_common(12):
        print(f"  {c:4d}  {nm}")
    print(f"\nwav: {wav}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
