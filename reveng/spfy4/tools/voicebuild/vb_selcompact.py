#!/usr/bin/env python3
"""Compact a voice and PROVE the DP still picks the same units.

⛔⛔ COMPACTION IS NOT SELECTION-NEUTRAL, and assuming it was cost a session.
`donnabals` and `donnaf0h` -- the same corpus, compacted -- both render
"clearing" as "fearing", while their uncompacted parent gets it right, and the
f0 patch that stood between them changes nothing. Removing a unit from a pool
changes `best`, the histogram's cumulative counts and the running-min bound for
every candidate scored after it, so the units that SURVIVE can be pruned
differently and the DP goes elsewhere. Survival does not imply stability.

So do not reason about it -- measure it. This renders a probe through the
parent and through the compacted arm with `SPFY_UID_DUMP`, which emits one
record per half-phone slot for the DP's winner and one for the whole
preselection pool it chose from, and joins them on (phrase, slot). Every slot
whose pick moved is then classified:

    DROPPED    the parent's unit is not in the arm.  Unavoidable: that is what
               a cut IS, and the only question is whether the replacement is
               good enough
    ⛔ MOVED    the parent's unit SURVIVED and the DP passed it over anyway.
               An artefact of the rewrite, not of the cut

and the repair follows from the mechanism: a MOVED slot means its POOL changed,
so every member of that pool gets protected and the cut is taken again. The
protect set only ever grows, so this converges; what it costs is size, and only
where a pick actually moved.

    py vb_selcompact.py --voice donnaf0u --name donnaf0uc \\
        --keep-silence-ms 700000 --drop-unreachable --rounds 4 --apply

    py vb_selcompact.py --verify donnabals --against donnabal   # diff only

⚠ THE PROBE IS THE WARRANTY. A slot no probe text exercises is not covered by
any of this. Use real prose (`data/vb_general_probe.txt`), not carrier frames.
"""
import argparse
import hashlib
import json
import os
import subprocess
import sys
import tempfile
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, HERE)

from paths import DATA, SYNTH_EXE      # noqa: E402
import vb_listen as L                  # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

MIB = 1024.0 * 1024.0


def vdir(voice):
    """⚠ `vb_listen.VOICES` is built once at import and the arm we are about to
    compact does not exist yet, so re-discover rather than KeyError."""
    if voice not in L.VOICES:
        L.VOICES = L.discover()
    return L.VOICES[voice]


def sizes(voice):
    d = vdir(voice)
    vin = (d / f"{voice}.vin").stat().st_size
    vdb = (d / f"{voice}8.vdb").stat().st_size
    return vin, vdb


def prov(voice):
    p = vdir(voice) / f"{voice}.prov.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.is_file() else None


EXTRA_ENV = {}


def render_one(voice, ti, text, want_pools):
    """One text -> ({(ti,phrase,slot): uid}, {(ti,phrase,slot): (uids,)})."""
    d = vdir(voice)
    fd, dump = tempfile.mkstemp(suffix=".ndjson")
    os.close(fd)
    fd, wav = tempfile.mkstemp(suffix=".wav")
    os.close(fd)
    env = {k: v for k, v in os.environ.items() if not k.startswith("SPFY_")}
    env.update(EXTRA_ENV)
    env["SPFY_UID_DUMP"] = dump
    pr = subprocess.run(
        [str(SYNTH_EXE), str(d / f"{voice}.vin"), str(d / f"{voice}8.vdb"),
         str(d / f"{voice}.vcf"), text, wav],
        capture_output=True, env=env, timeout=1800)
    picks, pools = {}, {}
    try:
        wav_md5 = hashlib.md5(open(wav, "rb").read()).hexdigest() \
            if os.path.isfile(wav) else ""
        with open(dump, encoding="utf-8", errors="replace") as f:
            for line in f:
                if '"t":"' not in line:
                    continue
                try:
                    j = json.loads(line)
                except ValueError:
                    continue
                k = (ti, j.get("phrase"), j.get("slot"))
                if j.get("t") == "pick":
                    picks[k] = int(j["uid"])
                elif want_pools and j.get("t") == "cands":
                    pools[k] = tuple(j.get("uids") or ())
    finally:
        for x in (dump, wav):
            try:
                os.unlink(x)
            except OSError:
                pass
    if not picks:
        tail = pr.stderr.decode("utf-8", "replace").strip().splitlines()[-3:]
        raise SystemExit(f"{voice}: no picks for text {ti} -- " + " | ".join(tail))
    return picks, pools, {ti: wav_md5}


def render_all(voice, texts, workers, want_pools=False, label=""):
    picks, pools, wavs = {}, {}, {}
    with ThreadPoolExecutor(max_workers=workers) as ex:
        futs = [ex.submit(render_one, voice, i, t, want_pools)
                for i, t in enumerate(texts)]
        for f in futs:
            p, q, w = f.result()
            picks.update(p)
            pools.update(q)
            wavs.update(w)
    print(f"    {label or voice}: {len(picks):,} slots over {len(texts)} texts")
    return picks, pools, wavs


def compact(parent, name, a, keep_path):
    cmd = [sys.executable, os.path.join(HERE, "vb_compact.py"),
           "--voice", parent, "--name", name, "--apply",
           "--pad-ms", str(a.pad_ms), "--anchor-halo", a.anchor_halo]
    if a.audio_only:
        cmd.append("--audio-only")
    if a.sort_prsl:
        cmd.append("--sort-prsl")
    if a.strict_abut:
        cmd.append("--strict-abut")
    if a.drop_unreachable:
        cmd.append("--drop-unreachable")
    if a.drop_rvc:
        cmd.append("--drop-rvc")
    if a.drop_uids:
        cmd += ["--drop-uids", a.drop_uids]
    if a.keep_silence_ms:
        cmd += ["--keep-silence-ms", str(a.keep_silence_ms)]
    if keep_path:
        cmd += ["--keep-uids", keep_path]
    pr = subprocess.run(cmd, capture_output=True)
    out = pr.stdout.decode("utf-8", "replace")
    if pr.returncode != 0:
        print(out)
        print(pr.stderr.decode("utf-8", "replace")[-2000:], file=sys.stderr)
        raise SystemExit(f"vb_compact failed ({pr.returncode})")
    for line in out.splitlines():
        s = line.strip()
        if s and not s.startswith("->") and "MB" not in s[:3]:
            print("      " + s)
    return out


def diff(parent_picks, arm_picks, to_parent, parent_pools, arm_pools=None):
    """-> (n_same, dropped, moved, pools_to_protect)

    ⭐ THE POOLS TO REPAIR ARE NOT THE MOVED SLOTS' POOLS. The DP is a Viterbi
    over the whole phrase: one slot whose candidate set changed re-prices every
    path through it, and the picks that move can be anywhere downstream. In the
    first run of this tool 1,672 slots moved, NONE of them had a changed pool,
    and protecting all 1,672 pools (82,613 units, a third of the voice) fixed
    nothing. So the scan is over EVERY slot, moved or not, and what gets
    protected is every pool that actually changed.

    ⚠⚠ AND A POOL CAN CHANGE WHEN NO PRESELECTION GROUP DID. `--drop-unreachable`
    removes only units that are in no `prsl` group at all, yet 11 of 64 DAG
    slots came out with a different candidate set: those slots fall through the
    prsl chain to the HP BUCKET (spfy_synth.c:3796), which the engine builds
    from the unit table at load and which therefore contains exactly the units
    "unreachable" was supposed to mean nobody could reach. Verified against
    everything else being identical -- unit records byte-for-byte, `mean`,
    `ccos`, `durt`, `f0tr`, both anchor chunks, and every surviving hash pair
    at the same cost.
    """
    survived = set(int(x) for x in to_parent) if to_parent is not None else None

    def back(u):
        if to_parent is None or u is None or u < 0 or u >= len(to_parent):
            return u
        return int(to_parent[u])

    # every slot whose POOL changed, whether or not its pick did
    changed = set()
    protect = set()
    if arm_pools is not None:
        for k, ppool in parent_pools.items():
            apool = arm_pools.get(k)
            if apool is None or tuple(back(x) for x in apool) != tuple(ppool):
                changed.add(k)
                protect.update(ppool)

    same = 0
    dropped, moved = [], []
    for k, pu in sorted(parent_picks.items()):
        au = arm_picks.get(k)
        if au is None:
            continue
        if back(au) == pu:
            same += 1
            continue
        if survived is not None and pu >= 0 and pu not in survived:
            dropped.append((k, pu, back(au)))
            continue
        moved.append((k, pu, back(au), k in changed,
                      len(parent_pools.get(k) or ())))
    return same, dropped, moved, protect, len(changed)


def audio_report(pw, aw):
    """⭐ THE PICKS ARE NOT THE WHOLE VOICE. An identical uid path can still
    render different bytes -- the run-pad truncation cost 100 bytes once with a
    byte-identical path, i.e. the selection was fine and the AUDIO was wrong.
    So hash the renders too."""
    both = [t for t in pw if t in aw and pw[t] and aw[t]]
    same = sum(1 for t in both if pw[t] == aw[t])
    print(f"    audio: {same:,}/{len(both):,} renders BYTE-IDENTICAL"
          + ("" if same == len(both) else
             f"   ⚠ {len(both)-same:,} differ: "
             f"{[t for t in both if pw[t] != aw[t]][:8]}"))
    return same == len(both)


def report(same, dropped, moved, n_changed, n_slots, n_show):
    tot = same + len(dropped) + len(moved)
    reached = [m for m in moved if m[3]]
    print(f"    {same:,}/{tot:,} slots identical ({100.0*same/max(tot,1):.2f}%)"
          f"   dropped {len(dropped):,}   ⛔ MOVED {len(moved):,}"
          f"  ({len(reached):,} on a changed pool, "
          f"{len(moved)-len(reached):,} cascade)")
    print(f"    POOLS CHANGED on {n_changed:,} of {n_slots:,} slots"
          + ("   <-- the repairable cause" if n_changed else
             "   <-- nothing left to keep"))
    for k, pu, au, r, np_ in moved[:n_show]:
        print(f"      {'POOL' if r else 'casc'}  text {k[0]:>3d} phrase {k[1]} "
              f"slot {k[2]:>4d}: {pu} -> {au}   pool {np_}")
    return n_changed


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--voice", default=None, help="the parent to compact")
    ap.add_argument("--name", default=None, help="the compacted arm's name")
    ap.add_argument("--verify", default=None,
                    help="diff an EXISTING arm instead of compacting")
    ap.add_argument("--against", default=None,
                    help="the parent to diff --verify against; defaults to the "
                         "arm's own prov `parent`")
    ap.add_argument("--probe", default=None,
                    help="text file, one line per render. Default: the general "
                         "prose probe plus the ear-labelled lines")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--rounds", type=int, default=4)
    ap.add_argument("--workers", type=int, default=min(24, (os.cpu_count() or 8)))
    ap.add_argument("--target-mib", type=float, default=80.0,
                    help="VDB ceiling; reported, never enforced silently")
    # pass-through cut rules
    ap.add_argument("--drop-unreachable", action="store_true")
    ap.add_argument("--drop-rvc", action="store_true")
    ap.add_argument("--drop-uids", default=None)
    ap.add_argument("--keep-silence-ms", type=int, default=0)
    ap.add_argument("--pad-ms", type=int, default=20,
                    help="the engine's WSOLA over-read is 2W = 20 ms at 8 kHz")
    ap.add_argument("--anchor-halo", default="0,0",
                    help="passed to vb_compact; see its help -- necessary but "
                         "not sufficient, and only relevant when renumbering")
    ap.add_argument("--audio-only", action="store_true",
                    help="⭐ keep every unit record and drop only audio -- "
                         "selection is unchanged by construction and the only "
                         "question left is whether a pick lands on a dead unit")
    ap.add_argument("--sort-prsl", action="store_true",
                    help="⛔ reproduce the old pool re-ordering, to prove this "
                         "harness can fail")
    ap.add_argument("--strict-abut", action="store_true",
                    help="⛔ reproduce the old flag_b abutment test")
    ap.add_argument("--no-protect-path", action="store_true",
                    help="do NOT protect the units the parent chose; use it to "
                         "measure how much of a cut lands on the path")
    ap.add_argument("--synth-env", action="append", default=None,
                    help="KEY=VALUE passed to BOTH renders. Use it to take a "
                         "mechanism out of the picture, e.g. "
                         "--synth-env SPFY_NO_PSA=1 to answer 'is it anchors?'")
    ap.add_argument("--keep-out", default=None,
                    help="where to leave the accumulated protect set")
    ap.add_argument("--apply", action="store_true",
                    help="without it the arm is still built (there is nothing "
                         "to measure otherwise) but the summary says so")
    a = ap.parse_args()

    for kv in (a.synth_env or []):
        k, _, v = kv.partition("=")
        EXTRA_ENV[k.strip()] = v
    if EXTRA_ENV:
        print(f"synth env: {EXTRA_ENV}")

    if a.probe:
        texts = [x.strip() for x in open(a.probe, encoding="utf-8") if x.strip()]
    else:
        texts = []
        for nm in ("vb_general_probe.txt", "vb_eared_probe.txt"):
            p = DATA / nm
            if p.is_file():
                texts += [x.strip() for x in open(p, encoding="utf-8")
                          if x.strip()]
    if a.limit:
        texts = texts[:a.limit]
    if not texts:
        raise SystemExit("empty probe")

    # ---- verify-only: two arms already on disk
    if a.verify:
        pj = prov(a.verify)
        parent = a.against or (pj or {}).get("parent")
        if not parent:
            raise SystemExit(f"{a.verify}: no prov sidecar, pass --against")
        print(f"probe: {len(texts)} texts   {parent} -> {a.verify}\n")
        pp, pl, pw = render_all(parent, texts, a.workers, True, parent)
        ap_, al, aw = render_all(a.verify, texts, a.workers, True, a.verify)
        audio_report(pw, aw)
        tp = (pj or {}).get("to_parent") if pj and pj.get("parent") == parent \
            else None
        if tp is None and pj:
            print("  ⚠ prov parent is "
                  f"{pj.get('parent')!r}, diffing against {parent!r} without a "
                  f"uid map -- uids are compared RAW and will all differ")
        same, dropped, moved, _, nch = diff(pp, ap_, tp, pl, al)
        report(same, dropped, moved, nch, len(pl), 25)
        return 0

    if not (a.voice and a.name):
        raise SystemExit("pass --voice and --name (or --verify)")

    print(f"probe: {len(texts)} texts, {a.workers} workers\n")
    vin0, vdb0 = sizes(a.voice)
    print(f"parent {a.voice}: vin {vin0/MIB:.1f} MiB  vdb {vdb0/MIB:.1f} MiB")
    print("  rendering the parent (picks + pools)")
    ppicks, ppools, pwavs = render_all(a.voice, texts, a.workers, True, a.voice)
    npool = sum(len(v) for v in ppools.values())
    print(f"    pools: {npool:,} candidate slots, median "
          f"{sorted(len(v) for v in ppools.values())[len(ppools)//2]}")

    # ⭐ SEED THE PROTECT SET WITH THE PARENT'S OWN PATH. A cut that deletes the
    # unit the DP was going to choose is not an artefact -- but it is still a
    # changed voice, and there is no reason to pay for it: the units on the
    # path are a few thousand out of a quarter million. Protecting them turns
    # every remaining difference into a MOVED slot, which is the one this tool
    # can actually explain and repair.
    protect = set(u for u in ppicks.values() if u >= 0) \
        if not a.no_protect_path else set()
    if protect:
        print(f"  protecting the parent's own path: {len(protect):,} uids")
    keep_path = a.keep_out or os.path.join(
        tempfile.gettempdir(), f"{a.name}_keep.json")
    ok = False
    for rnd in range(1, a.rounds + 1):
        print(f"\n=== round {rnd}: compacting {a.voice} -> {a.name}"
              f"  (protecting {len(protect):,} uids)")
        if protect:
            with open(keep_path, "w", encoding="utf-8") as f:
                json.dump(sorted(protect), f)
        compact(a.voice, a.name, a, keep_path if protect else None)
        vin1, vdb1 = sizes(a.name)
        pj = prov(a.name)
        if not pj:
            raise SystemExit(f"{a.name}: vb_compact wrote no prov sidecar")
        to_parent = pj["to_parent"]
        print(f"    {a.name}: vin {vin1/MIB:.1f} MiB  vdb {vdb1/MIB:.1f} MiB"
              f"   ({vdb1/MIB - a.target_mib:+.1f} vs the "
              f"{a.target_mib:.0f} MiB line)")
        print("    rendering the arm")
        apicks, apools, awavs = render_all(a.name, texts, a.workers, True,
                                           a.name)
        audio_report(pwavs, awavs)
        same, dropped, moved, newprot, nch = diff(ppicks, apicks, to_parent,
                                                  ppools, apools)
        report(same, dropped, moved, nch, len(ppools), 12)
        if not moved:
            ok = True
            for k, pu, au in dropped[:12]:
                print(f"      dropped: text {k[0]} slot {k[2]}: {pu} -> {au}")
            break
        if not nch:
            print("    ⛔ NO POOL CHANGED and picks still moved. Keeping units "
                  "cannot fix this;\n       look at the join side: "
                  "`vb_compact` clears flag_b, drops hash pairs and\n"
                  "       splits ckls runs, and any of the three re-prices an "
                  "edge.")
            break
        before = len(protect)
        protect |= newprot
        print(f"    protect {before:,} -> {len(protect):,} "
              f"(+{len(protect)-before:,} from {len(moved):,} moved slots)")
        if len(protect) == before:
            print("    ⛔ no new units to protect -- the moved slots are not "
                  "explained by their pools.\n       Look at ckls/cklx anchors "
                  "and the hash pairs, not preselection.")
            break

    vin1, vdb1 = sizes(a.name)
    print(f"\n{'✅' if ok else '⚠ '} {a.name}: "
          f"vin {vin1/MIB:.1f} MiB  vdb {vdb1/MIB:.1f} MiB "
          f"(parent {vdb0/MIB:.1f}, target {a.target_mib:.0f})")
    if ok:
        print("   every slot the probe exercises either kept its unit or lost "
              "it to the cut.")
    else:
        print("   ⛔ picks MOVED on units the cut kept. Do not ship this arm; "
              "raise --rounds or take a smaller cut.")
    if protect:
        print(f"   protect set: {keep_path} ({len(protect):,} uids)")
    if not a.apply:
        print("   (--apply not given: the arm on disk is still the last round "
              "built, since a diff needs one)")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
