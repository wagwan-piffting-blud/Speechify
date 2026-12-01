"""SPIKE: recover units by SEARCHING THE VDB, not by segmenting the target.

THE REFRAME
-----------
Every unit-recovery attempt so far was "segment, then classify": find slot
boundaries in the target audio, then ask which unit sits there. The ground-truth
test priced that route exactly -- exact positions 83.5%, positions from a DTW
map 47.8%, plus channel 47.2%. **The channel costs 0.6 points, the map costs 36**
([[reference_uid_recovery_ceiling_is_the_map]]).

But a Speechify render does not merely RESEMBLE the VDB, it is COPIED FROM it.
Measured on our own clean render against the spans the engine says it used:

    unit-level NCC  median 1.0000,  62.6% at >= 0.999 (bit-exact)
    offset          bounded in [-80, 0] samples, median -38

That offset is the WSOLA lag search, which is bounded BY DESIGN -- it is not
drift. So a unit is a verbatim excerpt sitting at a known, small, bounded
displacement. That makes this NEAR-DUPLICATE RETRIEVAL, not phonetic
similarity, and it means we never have to find a boundary in the target at all:
search the VDB for the audio, then read the unit id off the VDB side, where the
boundaries are EXACT (`vdb_uid.uid_at_sample`).

⚠ PROBE AT UNIT SCALE. An earlier version of this file probed 100 ms runs and
measured badly. Per-unit lag accumulates across a run, so a long probe is NOT
verbatim end-to-end (run-level NCC median falls to 0.9836, only 8.3% bit-exact).
The verbatim property lives at the UNIT, so that is what gets probed.

FOUR ARMS, which decompose the answer the same way the ceiling test did:

    orig / clean      our normal render, no channel
    orig / channel    + the S4 mp3 chain          <- channel cost
    sub  / clean      every decidable slot forced to a DIFFERENT pool member
    sub  / channel    + channel                   <- the realistic S4 analogue

`sub` is the foreign-engine simulation: it is what `uid_groundtruth.py` scored
47.2% on, so `sub/channel` is the directly comparable number.

⚠ A NULL IS INCLUDED AND MUST COME OUT NEAR ZERO. Probe-to-truth pairings are
shuffled and re-scored; if that also scores well, the metric is measuring the
corpus rather than the match ([[feedback_test_must_be_able_to_fail]]).

PRE-REGISTERED, before the first probe:

    PASS   sub/channel top-1 uid >= 70%      (the ceiling test's own bar)
    FAIL   < 50%
    INCONCLUSIVE in between, reported as such and not renarrated

    python provenance_spike.py
    python provenance_spike.py --stems NWS_Warning --limit 200
"""
import argparse
import json
import os
import subprocess
import sys
import tempfile
import wave
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))

import vin_units                                            # noqa: E402
import vdb_uid                                              # noqa: E402
import vdb_fast                                             # noqa: E402

TOM = Path(r"/home/wags/Documents/Speechify/en-US/tom")
VIN, VDB, VCF = TOM / "tom.vin", TOM / "tom8.vdb", TOM / "tom.vcf"
EXE = Path(r"/home/wags/ctmp/spfy_build_linux32/src/cli/spfy_synth")
REFDIR = Path(r"/home/wags/ctmp/extra_refs")
WORK = Path(r"/home/wags/ctmp/provenance_spike")
SR = 8000
STEMS = ("NWS_Warning", "CYSHWRRKS", "INDHWONW1", "doppler_radar")

PLEN = 320      # 40 ms probe
LEAD = 96       # 12 ms into the unit: strictly past the [-80,0] lag range
NEED = LEAD + PLEN


def load_wav(p):
    with wave.open(str(p), "rb") as f:
        raw = f.readframes(f.getnframes())
    return np.frombuffer(raw, dtype="<i2").astype(np.float32)


def render(text, out_wav, dump=None, override=None):
    env = dict(os.environ)
    if dump:
        env["SPFY_UID_DUMP"] = str(dump)
    if override:
        env["SPFY_UID_OVERRIDE"] = str(override)
    subprocess.run([str(EXE), str(VIN), str(VDB), str(VCF), text,
                    str(out_wav)], capture_output=True, check=False,
                   env=env, timeout=900)
    return out_wav


def s4_channel(src, dst):
    mp3 = Path(str(dst) + ".mp3")
    subprocess.run(["ffmpeg", "-y", "-v", "quiet", "-i", str(src),
                    "-ac", "2", "-ar", "44100", "-b:a", "128k", str(mp3)],
                   check=False)
    subprocess.run(["ffmpeg", "-y", "-v", "quiet", "-i", str(mp3),
                    "-ac", "1", "-ar", str(SR), str(dst)], check=False)
    return dst


def read_dump(path):
    """-> (emits, picks, cands). Keyed by (phrase, slot) throughout: slot
    alone collides across phrases and would silently mispair the override."""
    emits, picks, cands = [], {}, {}
    for line in Path(path).read_text(encoding="utf-8",
                                     errors="replace").splitlines():
        try:
            r = json.loads(line)
        except Exception:
            continue
        t = r.get("t")
        key = (int(r.get("phrase", 0)), int(r.get("slot", -1)))
        if t == "emit":
            emits.append((key, int(r["uid"]), int(r["out"])))
        elif t == "pick":
            picks[key] = int(r["uid"])
        elif t == "cands":
            cands[key] = r["uids"]
    return emits, picks, cands


def make_override(picks, cands, path, seed=11):
    """Force a DIFFERENT pool member in every decidable slot.

    ⚠ The engine matches the LITERAL bytes `"t":"pick"` with strstr
    (spfy_synth.c uid_override_load). json.dumps' default separators emit
    `"t": "pick"` WITH A SPACE, which does not match, and the engine then
    reports "0 substitutions loaded" while the run looks perfectly healthy.
    Hence separators=(",", ":"). This cost a full spike run.
    """
    rng = np.random.default_rng(seed)
    n = 0
    with open(path, "w", encoding="utf-8") as f:
        for key, pool in cands.items():
            cur = picks.get(key)
            alt = [int(u) for u in pool if u != cur]
            if not alt:
                continue
            f.write(json.dumps({"t": "pick", "phrase": key[0],
                                "slot": key[1],
                                "uid": int(rng.choice(alt))},
                               separators=(",", ":")) + "\n")
            n += 1
    return n


def run_length(emits, i, units):
    """How many emits from i stay contiguous in the VDB."""
    uid = emits[i][1]
    if uid >= len(units):
        return 1
    r = units[uid]
    fi, lp_end = int(r["file_idx"]), int(r["local_pos"]) + int(r["dur_like"])
    j = i
    while j + 1 < len(emits):
        u2 = emits[j + 1][1]
        if u2 >= len(units):
            break
        r2 = units[u2]
        if int(r2["file_idx"]) != fi or int(r2["local_pos"]) != lp_end:
            break
        lp_end += int(r2["dur_like"])
        j += 1
    return j - i + 1


def chain_ok(alt, L, units):
    """Is alt .. alt+L-1 a real contiguous run in the VDB?

    89% of consecutive uids are contiguous (same recording, adjacent
    local_pos), so this usually succeeds -- but it is CHECKED, never assumed.
    """
    if alt < 0 or alt + L > len(units):
        return False
    for k in range(L - 1):
        a, b = units[alt + k], units[alt + k + 1]
        if int(a["file_idx"]) != int(b["file_idx"]):
            return False
        if int(a["local_pos"]) + int(a["dur_like"]) != int(b["local_pos"]):
            return False
    return True


def make_override_runs(emits, picks, cands, units, path, seed=11):
    """Substitute WHOLE RUNS, so the result still looks like an engine.

    ⚠ WHY THIS EXISTS. `uid_groundtruth.py` substitutes every decidable slot
    independently, which destroys contiguity everywhere -- the resulting
    render is 35 ms confetti with no runs at all. No unit-selection engine
    emits that: S4 has join costs too and would produce ~94 ms runs like ours
    (measured median 94 ms, 76.5% of audio in runs >= 100 ms). Scoring any
    recovery method on confetti measures the wrong thing.

    So: replace a run's FIRST unit with a pool alternative and follow its
    successors, which is exactly what a selector does -- and what the engine's
    own note describes ("substituting a uid+1 run reproduces the engine's own
    single-push behaviour naturally").
    """
    rng = np.random.default_rng(seed)
    truth, n_runs, n_done, n_slots = {}, 0, 0, 0
    i = 0
    while i < len(emits):
        L = run_length(emits, i, units)
        n_runs += 1
        key0, uid0, _out = emits[i]
        pool = cands.get(key0) or []
        alts = [int(u) for u in pool if int(u) != int(uid0)]
        rng.shuffle(alts)
        for alt in alts:
            if chain_ok(alt, L, units):
                for k in range(L):
                    truth[emits[i + k][0]] = alt + k
                n_done += 1
                n_slots += L
                break
        i += L
    with open(path, "w", encoding="utf-8") as f:
        for (ph, sl), uid in truth.items():
            f.write(json.dumps({"t": "pick", "phrase": ph, "slot": sl,
                                "uid": int(uid)},
                               separators=(",", ":")) + "\n")
    return truth, n_runs, n_done, n_slots


def contiguous_avail(emits, i, units):
    """Samples of contiguous VDB material from emit i onward, within its run."""
    key, uid, _out = emits[i]
    if uid >= len(units):
        return 0
    r = units[uid]
    fi, lp_end = int(r["file_idx"]), int(r["local_pos"]) + int(r["dur_like"])
    ms = int(r["dur_like"])
    j = i
    while j + 1 < len(emits):
        u2 = emits[j + 1][1]
        if u2 >= len(units):
            break
        r2 = units[u2]
        if int(r2["file_idx"]) != fi or int(r2["local_pos"]) != lp_end:
            break
        ms += int(r2["dur_like"])
        lp_end += int(r2["dur_like"])
        j += 1
    return ms * 8


def build_probes(emits, y, units, res, limit):
    """-> (probes, truth_uid, truth_pos, n_testable, n_total).

    ⚠ COVERAGE IS PART OF THE RESULT, not a footnote. A probe needs
    LEAD+PLEN = 52 ms of CONTIGUOUS material, so units in short runs are not
    testable at all. Accuracy quoted without coverage would be conditioned on
    the easy cases and would overstate what is recoverable.
    """
    P, U, T = [], [], []
    n_testable, n_total = 0, 0
    for i in range(len(emits)):
        _key, uid, out = emits[i]
        if uid >= len(units):
            continue
        n_total += 1
        if contiguous_avail(emits, i, units) < NEED:
            continue
        n_testable += 1
        if len(P) >= limit:
            continue
        r = units[uid]
        base = res.off.get(str(res.names[int(r["file_idx"])]))
        if base is None:
            continue
        t0 = base + int(r["local_pos"]) * 8 + LEAD
        a0 = out + LEAD
        if a0 < 0 or a0 + PLEN > len(y) or t0 + PLEN > len(res.full):
            continue
        P.append(y[a0:a0 + PLEN].astype(np.float32))
        U.append(uid)
        T.append(t0)
    return P, U, T, n_testable, n_total


def score(searcher, res, P, U, T, tag, cov=None, null=False):
    if not P:
        print(f"  {tag}: no probes")
        return None
    _v, pos = searcher.search(np.asarray(P), progress=False)
    if null:
        rng = np.random.default_rng(3)
        idx = rng.permutation(len(U))
        U = [U[k] for k in idx]
        T = [T[k] for k in idx]
    ok, err = 0, []
    for i in range(len(P)):
        p = int(pos[i])
        got = res.uid_at_sample(p)
        if got is not None and int(got) == int(U[i]):
            ok += 1
        err.append(abs(p - T[i]))
    err = np.array(err, float)
    acc = 100.0 * ok / len(P)
    cs = ""
    if cov:
        pct = 100.0 * cov[0] / max(1, cov[1])
        cs = (f"  cover {pct:5.1f}% ({cov[0]}/{cov[1]})"
              f"  net {acc * pct / 100.0:5.1f}%")
    print(f"  {tag:>16s}  n={len(P):4d}  top-1 uid {acc:5.1f}%   "
          f"|err| p50 {np.median(err):7.1f}  <=5ms {100*(err<=40).mean():5.1f}%"
          f"{cs}")
    return acc, (cov or (0, 1))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--stems", default=",".join(STEMS))
    ap.add_argument("--limit", type=int, default=250)
    ap.add_argument("--per-slot", dest="preserve_runs", action="store_false",
                    default=True,
                    help="substitute every slot independently (the old, "
                         "run-destroying scheme) instead of whole runs")
    a = ap.parse_args()

    WORK.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix="prov_", dir=str(WORK)))
    units, _n = vin_units.load_units(VIN)
    res = vdb_uid.UidResolver(VIN, VDB)
    print(f"VDB {len(res.full)} samples; probe {PLEN} @ lead {LEAD}")
    searcher = vdb_fast.VdbSearcher(str(VDB), probe_len=PLEN, verbose=True)

    stems = [s for s in a.stems.split(",")
             if (REFDIR / f"{s}.crs.txt").exists()]
    agg = {}
    for stem in stems:
        text = (REFDIR / f"{stem}.crs.txt").read_text(
            encoding="utf-8").strip()
        print(f"\n=== {stem} ===")
        d0 = tmp / f"{stem}.o.jsonl"
        render(text, tmp / f"{stem}.o.wav", dump=d0)
        em0, picks, cands = read_dump(d0)

        ovr = WORK / f"ovr_{stem}_{'runs' if a.preserve_runs else 'slots'}.jsonl"
        if a.preserve_runs:
            _t, nr, nd, nsub = make_override_runs(em0, picks, cands, units,
                                                  ovr)
            print(f"  override: RUN-PRESERVING — {nd}/{nr} runs substituted, "
                  f"{nsub} slots")
        else:
            nsub = make_override(picks, cands, ovr)
            print(f"  override: per-slot — {nsub} slots")
        d1 = tmp / f"{stem}.s.jsonl"
        render(text, tmp / f"{stem}.s.wav", dump=d1, override=ovr)
        em1, _p, _c = read_dump(d1)
        changed = sum(1 for (k, u, _o) in em1
                      if picks.get(k) is not None and u != picks[k])
        print(f"  {changed}/{len(em1)} emitted units differ from the "
              f"original pick;  override -> {ovr}")
        if changed == 0:
            print("  *** substitution had NO effect -- the `sub` arms would")
            print("  *** be duplicates of `orig`. Aborting.")
            return 1

        for kind, wav, em in (("orig", tmp / f"{stem}.o.wav", em0),
                              ("sub", tmp / f"{stem}.s.wav", em1)):
            clean = load_wav(wav)
            ch = load_wav(s4_channel(wav, tmp / f"{stem}.{kind}.ch.wav"))
            n = min(len(clean), len(ch))
            for chan, y in (("clean", clean), ("channel", ch[:n])):
                P, U, T, nt, ntot = build_probes(em, y, units, res, a.limit)
                r = score(searcher, res, P, U, T, f"{kind}/{chan}",
                          cov=(nt, ntot))
                if r is not None:
                    agg.setdefault(f"{kind}/{chan}", []).append(r)
            if kind == "sub":
                P, U, T, nt, ntot = build_probes(em, ch[:n], units, res,
                                                 a.limit)
                r = score(searcher, res, P, U, T, "NULL(shuffled)",
                          cov=(nt, ntot), null=True)
                if r is not None:
                    agg.setdefault("NULL", []).append(r)

    print("\n" + "=" * 78)
    print("TOP-1 UID RECOVERY, mean over references")
    print("  accuracy = of units that ARE testable")
    print("  coverage = share of emitted units with >=52 ms contiguous "
          "material")
    print("  net      = accuracy x coverage: share of ALL units recovered")
    print("=" * 78)
    for k in ("orig/clean", "orig/channel", "sub/clean", "sub/channel",
              "NULL"):
        if k not in agg:
            continue
        accs = [x[0] for x in agg[k]]
        cov = 100.0 * sum(c[0] for c in (x[1] for x in agg[k])) \
            / max(1, sum(c[1] for c in (x[1] for x in agg[k])))
        m = float(np.mean(accs))
        print(f"  {k:>16s}  acc {m:5.1f}%   cover {cov:5.1f}%   "
              f"net {m*cov/100.0:5.1f}%   "
              f"({', '.join(f'{v:.0f}' for v in accs)})")
    print("\nPRE-REGISTERED on sub/channel: PASS >=70%, FAIL <50%")
    if "sub/channel" in agg:
        m = float(np.mean([x[0] for x in agg["sub/channel"]]))
        v = "PASS" if m >= 70 else ("FAIL" if m < 50 else "INCONCLUSIVE")
        print(f"  sub/channel accuracy = {m:.1f}%  =>  {v}")
        print("  (segment-then-classify scored 47.2%, but at 100% coverage --")
        print("   compare NET against that, not accuracy)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
