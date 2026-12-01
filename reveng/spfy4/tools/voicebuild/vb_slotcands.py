#!/usr/bin/env python3
"""What was in the candidate pool at this half-phone, and what did each cost?

The question this answers is "the unit I wanted was free and adjacent -- was it
even OFFERED?", which is the one a path dump cannot answer. `SPFY_HP_COMP_DUMP`
emits a component breakdown per scored candidate (sp / flag / ccos / d / f0)
and `spfy_synth.c` emits a `hp_comp_slot` header before each slot's pool, so
the two interleaved give the full pool per slot with costs.

⚠ THE HEADER GOES TO stderr AND THE CANDIDATE LINES GO TO THE DUMP STREAM.
Point `SPFY_HP_COMP_DUMP` at a FILE and they land in different places with no
way to associate them; this tool therefore sets it to "-" (stderr) so both
interleave. That is the unbuffered path and it is slower, but a per-candidate
dump is thousands of lines, not the millions a per-DP-edge join dump produces.

⚠ TARGET COST IS NOT THE DECISION. The DP adds join costs between slots, and a
missing join is worth ~1000 against target costs around 30 -- i.e. one free
join outweighs ~33 units of target cost. Use this to establish what was
AVAILABLE; use the join arithmetic to explain what won.

    py vb_slotcands.py --voice crsmara2 --line 3 --hp 50 --hp 52 --mark 92060
"""
import argparse
import json
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, HERE)

from paths import SCRATCH, SYNTH_EXE  # noqa: E402
import vb_listen as L                 # noqa: E402
from vb_joinpath import held_out      # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

RE_SLOT = re.compile(r'\{"hp_comp_slot":1,"hp":(\d+),"post":(\d+),'
                     r'"pool_n":(\d+)\}')
RE_HP = re.compile(r"^\s*hp\s+(\d+): uid=(\d+)\s*$")
RE_SYLKEY = re.compile(r"PSA\[SYL\s*\] key=(\S+)\s+hit=(-?\d+) "
                       r"n_postings=(\d+) first_hp=(\d+) last_hp=(\d+)")


def hp_phones(err):
    """hp index -> phone name, from the FE's own syllable keys.

    `PSA[SYL ]` prints the syllable's phone sequence and its half-phone span,
    and a syllable of k phones covers 2k half-phones in order, so the two give
    a phone per half-phone without re-running the front end.
    """
    out = {}
    for m in RE_SYLKEY.finditer(err):
        phs = m.group(1).split("_")
        first, last = int(m.group(4)), int(m.group(5))
        if last - first + 1 != 2 * len(phs):
            continue
        for i, ph in enumerate(phs):
            out[first + 2 * i] = f"{ph}.0"
            out[first + 2 * i + 1] = f"{ph}.1"
    return out


def render(voice, text, out):
    d = L.VOICES[voice]
    cmd = [str(SYNTH_EXE), str(d / f"{voice}.vin"), str(d / f"{voice}8.vdb"),
           str(d / f"{voice}.vcf"), text, str(out)]
    env = {k: v for k, v in os.environ.items() if not k.startswith("SPFY_")}
    env["SPFY_HP_COMP_DUMP"] = "-"      # stderr, so headers interleave
    env["SPFY_DUMP_PATH"] = "1"
    env["SPFY_PSA_DEBUG"] = "1"         # SYL keys -> a phone name per hp
    p = subprocess.run(cmd, capture_output=True, env=env, timeout=3600)
    return (p.stdout.decode("utf-8", "replace"),
            p.stderr.decode("utf-8", "replace"))


def parse(err):
    """-> {hp: {"pool_n": n, "cands": [ {uid,total,sp,flag,ccos,d,f0} ]}}"""
    slots, cur = {}, None
    for line in err.splitlines():
        m = RE_SLOT.search(line)
        if m:
            cur = {"post": int(m.group(2)), "pool_n": int(m.group(3)),
                   "cands": []}
            slots[int(m.group(1))] = cur
            continue
        i = line.find('{"hp_comp":1')
        if i >= 0 and cur is not None:
            try:
                cur["cands"].append(json.loads(line[i:line.rindex("}") + 1]))
            except ValueError:
                pass
    return slots


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--voice", default="crsmara2")
    ap.add_argument("--line", type=int, default=None)
    ap.add_argument("--text", default=None)
    ap.add_argument("--hp", type=int, action="append", default=[])
    ap.add_argument("--map", action="store_true",
                    help="one line per half-phone: phone, POOL DEPTH, chosen "
                         "uid. Use this to find WHICH slot is starved before "
                         "asking for its candidate list.")
    ap.add_argument("--phone", default=None,
                    help="with --map, show only slots of this phone")
    ap.add_argument("--mark", type=int, action="append", default=[],
                    help="uid to call out wherever it appears; repeatable")
    ap.add_argument("--top", type=int, default=10)
    ap.add_argument("--out", default=str(SCRATCH / "vb_slotcands"))
    a = ap.parse_args()

    text = a.text or held_out(60)[a.line - 1]
    os.makedirs(a.out, exist_ok=True)
    print(f"line : {text}\nvoice: {a.voice}\n")
    sout, serr = render(a.voice, text, os.path.join(a.out, f"{a.voice}.wav"))
    open(os.path.join(a.out, "hpcomp.txt"), "w", encoding="utf-8").write(serr)
    slots = parse(serr)
    chosen = {}
    for line in sout.splitlines():
        m = RE_HP.match(line)
        if m:
            chosen.setdefault(int(m.group(1)), int(m.group(2)))
    if not slots:
        print("no hp_comp output -- see hpcomp.txt")
        return 2
    print(f"{len(slots)} slots dumped, {len(chosen)} slots on the path\n")

    if a.map:
        ph = hp_phones(serr)
        print(f"  {'hp':>4s} {'phone':<8s} {'pool':>6s}  {'chose':>8s}  "
              f"{'cheapest':>9s}")
        print("  " + "-" * 44)
        thin = []
        for h in sorted(slots):
            name = ph.get(h, "?")
            if a.phone and not name.startswith(a.phone + "."):
                continue
            s = slots[h]
            cs = s["cands"]
            best = min((c["total"] for c in cs), default=float("nan"))
            n = s["pool_n"]
            flag = "   ⛔ starved" if n <= 5 else ("   ⚠ thin" if n <= 20
                                                  else "")
            if n <= 20:
                thin.append((h, name, n))
            print(f"  {h:>4d} {name:<8s} {n:>6d}  {chosen.get(h, -1):>8d}  "
                  f"{best:>9.3f}{flag}")
        if thin:
            print(f"\n  {len(thin)} slot(s) with a pool of 20 or fewer:")
            for h, name, n in thin:
                print(f"    hp {h:<4d} {name:<8s} pool {n}")
        return 0

    marks = set(a.mark)
    for h in a.hp:
        s = slots.get(h)
        print("=" * 74)
        if not s:
            print(f"HP SLOT {h}: not in the dump (anchor-only or out of range)")
            continue
        cs = s["cands"]
        pick = chosen.get(h)
        print(f"HP SLOT {h}   pool_n={s['pool_n']}  scored={len(cs)}  "
              f"-> chose uid {pick}")
        by = {c["uid"]: c for c in cs}
        rank = {c["uid"]: i for i, c in
                enumerate(sorted(cs, key=lambda z: z["total"]))}
        for m in sorted(marks):
            c = by.get(m)
            if c:
                print(f"  ⭐ uid {m} IS in the pool: total={c['total']:.3f} "
                      f"(rank {rank[m] + 1}/{len(cs)})  "
                      f"sp={c['sp']:.2f} flag={c['flag']:.2f} "
                      f"ccos={c['ccos']:.2f} d={c['d']:.2f} f0={c['f0']:.2f}")
            else:
                print(f"  ⛔ uid {m} IS NOT IN THE POOL at hp {h} — "
                      f"preselection never offered it")
        print(f"  cheapest {min(a.top, len(cs))} by target cost:")
        for c in sorted(cs, key=lambda z: z["total"])[:a.top]:
            tag = "  <- CHOSEN" if c["uid"] == pick else ""
            if c["uid"] in marks:
                tag += "  <- marked"
            print(f"    uid {c['uid']:<8d} total={c['total']:9.3f}  "
                  f"sp={c['sp']:7.2f} flag={c['flag']:6.2f} "
                  f"ccos={c['ccos']:7.2f} d={c['d']:6.2f} "
                  f"f0={c['f0']:6.2f}{tag}")
        if pick is not None and pick in by:
            c = by[pick]
            print(f"  chosen uid {pick}: total={c['total']:.3f} "
                  f"(rank {rank[pick] + 1}/{len(cs)} on target cost alone)")
        elif pick is not None:
            print(f"  ⚠ chosen uid {pick} was NOT scored at this slot — "
                  f"it came from an ANCHOR run, not preselection")
    print("\ndump: " + os.path.join(a.out, "hpcomp.txt"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
