"""Re-test every testable project claim through the VALIDATED instruments.

Memory holds ~50 claims accumulated over months, each measured with whatever
ad-hoc script existed that day. Several have already been retracted one per
session. This runs them all through `spfy4m` in ONE pass and publishes:

    SURVIVES / DIES / CHANGED / UNTESTED / NEEDS-EAR

Every claim declares the memory entry it came from, so a DIES verdict names
exactly which file to correct.

Parallel by default with a live progress bar (renders are subprocesses, so
threads scale); nothing here runs silently.

    python rebaseline.py [--workers N] [--only substring]
"""
import argparse
import hashlib
import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from spfy4m import core
from spfy4m.parallel import pmap, default_workers, gpu_available, tqdm
from spfy4m.fe_tags import fe_tags
from tobi_map import TOM, EXE

REFDIR = Path(r"/home/wags/ctmp/extra_refs")
REFS = ["doppler_radar", "NWS_Warning", "INDHWONW1"]
VOICE = (EXE, TOM / "tom.vin", TOM / "tom8.vdb", TOM / "tom.vcf")
PM = str(TOM / "tom8")
FRAME = {"SPFY_PROSODY_STAGE": "1", "SPFY_PROSODY_ZEROMEAN": "0",
         "SPFY_PROSODY_PM": PM}
OUT = Path(__file__).resolve().parents[2] / "data" / "rebaseline"

CLAIMS = []


def claim(cid, memory, statement, category="measurement"):
    def deco(fn):
        CLAIMS.append({"id": cid, "memory": memory, "statement": statement,
                       "category": category, "fn": fn})
        return fn
    return deco


def _txt(stem):
    return (REFDIR / f"{stem}.crs.txt").read_text(encoding="utf-8")


def _words(stem):
    return json.loads((REFDIR / f"{stem}.crs.words.json").read_text())


def _render(stem, env=None):
    e = dict(FRAME)
    e.update(env or {})
    return core.render(_txt(stem), *VOICE, env_extra=e,
                       out=Path(rf"/home/wags/ctmp/_rb_{stem}_"
                                f"{hashlib.md5(str(sorted((env or {}).items())).encode()).hexdigest()[:6]}.wav"))


# ---------------------------------------------------------------- claims ---
@claim("audit", "feedback_no_git_commits",
       "the parity gate reports BYTE-IDENTICAL on the whole corpus",
       "engine")
def c_audit(_):
    """⚠ This claim reported DIES for a stale reason, twice over: it invoked
    `master_compare2.py` (renamed to `master_spfy_parity.py` on 2026-08-07) and
    asserted `226/226`, which became 235/235 when the audit's coverage hole was
    closed. A missing script yields empty stdout, so the string test failed and
    the harness printed a red line about an engine that was in fact green.

    Now keyed on the gate's own contract -- exit 0 only when every stage
    matches -- rather than on counts that legitimately change.
    """
    r = subprocess.run(
        [r"/home/wags/.venvs/speechify/bin/python",
         "spfy/test/oracle/master_spfy_parity.py",
         "--exe", "/home/wags/ctmp/spfy_build_linux32/src/cli/spfy_synth"],
        cwd=r"/home/wags/Documents/Speechify",
        capture_output=True, text=True, check=False)
    line = next((l.strip() for l in r.stdout.splitlines()
                 if "BYTE-IDENTICAL" in l), "")
    ok = r.returncode == 0 and bool(line)
    return ("SURVIVES" if ok else "DIES",
            line or f"gate exit={r.returncode}, no BYTE-IDENTICAL line")


@claim("missing_join_inert", "reference_join_levers_exhausted",
       "MISSING_JOIN_COST is INERT (bit-identical over a 100x range)")
def c_missing_join(_):
    shas = [_render("doppler_radar", {"SPFY_MISSING_JOIN": v})[4]
            for v in ("20", "1000", "2000")]
    ok = len(set(shas)) == 1
    return ("SURVIVES" if ok else "DIES",
            f"sha at 20/1000/2000 = {', '.join(shas)}")


@claim("scope2_inert", "project_f0_continuity_dp_2026_08_05",
       "SPFY_DP_F0_SCOPE=2 is inert (hashes identical across weights)")
def c_scope2(_):
    base = _render("doppler_radar")[4]
    shas = [_render("doppler_radar",
                    {"SPFY_DP_F0_CONT": w, "SPFY_DP_F0_BREAK": "3",
                     "SPFY_DP_F0_SCOPE": "2"})[4]
            for w in ("0.35", "1", "3")]
    ok = len(set(shas)) == 1 and shas[0] == base
    return ("SURVIVES" if ok else "CHANGED",
            f"base {base}; scope2 at 0.35/1/3 = {', '.join(shas)}")


@claim("fe_host_noops", "reference_fe_host_toggles_are_noops",
       "SPFY_FE_HOST_* toggles do nothing on the DLL path")
def c_fe_host(_):
    base = _render("doppler_radar")[4]
    shas = {v: _render("doppler_radar", {v: "1"})[4] for v in
            ("SPFY_FE_HOST_NO_PHONEME_REFINE",
             "SPFY_FE_HOST_NO_LEXICAL_OVERRIDE",
             "SPFY_FE_HOST_NO_EL_COLLAPSE")}
    inert = [k for k, v in shas.items() if v == base]
    return ("SURVIVES" if len(inert) == 3 else "CHANGED",
            f"{len(inert)}/3 inert vs base {base}")


@claim("rate_091", "reference_spfy_rate_lever",
       "SPFY_RATE=0.91 matches S4's duration")
def c_rate(_):
    rows = []
    for s in REFS:
        w = _words(s)
        s4 = w[-1]["end"] - w[0]["start"]
        x, sr, _o, _out, _sha = _render(s, {"SPFY_RATE": "0.91"})
        rows.append((s, s4 / (len(x) / sr)))
    worst = max(abs(r - 1.0) for _s, r in rows)
    return ("SURVIVES" if worst < 0.05 else "CHANGED",
            "; ".join(f"{s} S4/ours={r:.3f}" for s, r in rows))


@claim("s4_slower", "reference_s4_is_8_to_11pct_slower",
       "S4 articulates 8-11% slower than us for identical text")
def c_slower(_):
    out = []
    for s in ("NWS_Warning", "INDHWONW1"):
        w = _words(s)
        sents, cur = [], []
        for x in w:
            cur.append(x)
            if str(x["word"]).rstrip()[-1:] in ".!?":
                sents.append(cur)
                cur = []
        sents = [t for t in sents if len(t) >= 2
                 and not any(ch.isdigit() for ch in " ".join(z["word"] for z in t))]
        # Isolated renders are safe HERE because we take an ONSET SPAN, not a
        # file duration -- spans exclude the FE's lead-in/lead-out padding.
        # Using durations instead fits k ~8% wrong (selftest:
        # padding_bias_is_real) and once reversed this very conclusion.
        def _span(t, _s=s):
            txt = " ".join(z["word"] for z in t)
            o2 = core.render(txt, *VOICE, env_extra=FRAME,
                             out=Path(rf"/home/wags/ctmp/_rb_sent_{_s}_"
                                      f"{abs(hash(txt)) % 99999}.wav"))[2]
            if len(o2) < 2:
                return None
            return (core.span_from_onsets(o2, 0, len(o2) - 1),
                    t[-1]["start"] - t[0]["start"])
        raw = pmap(_span, sents, desc=f"  spans {s}", unit="sent")
        # pmap returns the tuple, None, or ('__error__', repr) per item.
        pairs = [p for p in raw
                 if isinstance(p, tuple) and len(p) == 2
                 and not isinstance(p[0], str)]
        ours = [p[0] for p in pairs]
        theirs = [p[1] for p in pairs]
        k = core.fit_rate(ours, theirs)
        out.append((s, k))
    lo, hi = min(k for _s, k in out), max(k for _s, k in out)
    ok = 1.06 <= lo and hi <= 1.14
    return ("SURVIVES" if ok else "CHANGED",
            "; ".join(f"{s} k={k:.4f} (+{100*(k-1):.1f}%)" for s, k in out))


@claim("sentence_pause", "reference_timing_residual_instrument",
       "S4 pauses ~320ms at sentence ends; we pause 40-80ms")
def c_pause(_):
    res = []
    for s in ("NWS_Warning", "INDHWONW1"):
        s4x, s4sr = core.load_audio(REFDIR / f"{s}.wav")
        x, sr, _o, _out, _sha = _render(s, {"SPFY_RATE": "1.0"})
        a = core.silences(s4x, s4sr)
        b = core.silences(x, sr)
        # sentence-scale rests only: >=150 ms
        la = [d for _t0, _t1 in a for d in [_t1 - _t0] if d >= 0.15]
        lb = [d for _t0, _t1 in b for d in [_t1 - _t0] if d >= 0.15]
        res.append((s, np.median(la) if la else 0, np.median(lb) if lb else 0,
                    core.noise_floor_db(s4x, s4sr), core.noise_floor_db(x, sr)))
    ok = all(a > b for _s, a, b, _f1, _f2 in res)
    return ("SURVIVES" if ok else "CHANGED",
            "; ".join(f"{s} S4 med {1000*a:.0f}ms vs ours {1000*b:.0f}ms "
                      f"(floors {f1:.0f}/{f2:.0f} dB)"
                      for s, a, b, f1, f2 in res))


@claim("dp_f0_accent", "project_f0_continuity_dp_2026_08_05",
       "the DP F0 term improves accent error on all 3 refs")
def c_dp(_):
    """Run under BOTH prosody frames (RATE on and off).

    With the old duration-confounded prominence window the verdict flipped
    between frames on identical engine behaviour. Using the word-relative
    window the two frames must now agree -- if they still disagree, the
    metric is not yet trustworthy and the claim stays CHANGED.
    """
    dp = {"SPFY_DP_F0_CONT": "0.2", "SPFY_DP_F0_BREAK": "3",
          "SPFY_DP_F0_SEAM": "1"}
    verdicts, detail = {}, []
    for fname, fextra in (("rate1.0", {"SPFY_RATE": "1.0"}),
                          ("rate0.91", {"SPFY_RATE": "0.91"})):
        better = 0
        for s in REFS:
            w = _words(s)
            lab, ctl = fe_tags(_txt(s), *VOICE, env_extra=FRAME)
            if not ctl["ok"]:
                return ("UNTESTED", f"{s}: fe_align control failed")
            s4x, s4sr = core.load_audio(REFDIR / f"{s}.wav")
            s4f0, s4t = core.f0_track(s4x, s4sr)
            s4f0 = core.clean_octaves(s4f0)
            k = min(len(w), len(lab))
            acc = [lab[i]["acc"] for i in range(k)]
            s4sep = core.accent_separation(
                s4f0, s4t, [(w[i]["start"], w[i]["end"]) for i in range(k)],
                acc)
            errs = {}
            for name, env in (("base", {}), ("dp", dp)):
                e = dict(fextra)
                e.update(env)
                x, sr, ons, _o, _sha = _render(s, e)
                f0, t = core.f0_track(x, sr)
                f0 = core.clean_octaves(f0)
                kk = min(k, len(ons))
                end = len(x) / sr
                spans = [(ons[i], ons[i + 1] if i + 1 < len(ons) else end)
                         for i in range(kk)]
                errs[name] = abs(core.accent_separation(f0, t, spans,
                                                        acc[:kk]) - s4sep)
            if errs["dp"] < errs["base"]:
                better += 1
            detail.append(f"{fname}/{s} {errs['base']:.3f}->{errs['dp']:.3f}")
        verdicts[fname] = better
    agree = verdicts["rate1.0"] == verdicts["rate0.91"]
    v = ("SURVIVES" if (agree and verdicts["rate1.0"] == 3)
         else "CHANGED")
    return (v, "; ".join(detail)
            + f"  | improved {verdicts['rate1.0']}/3 at rate1.0, "
              f"{verdicts['rate0.91']}/3 at rate0.91, "
              f"frames {'AGREE' if agree else 'DISAGREE'}")


@claim("fe_verbalises_punct", "feedback_verify_transcript_before_measuring",
       "the FE VERBALISES stray punctuation ('a .m.' -> spoken 'a dot')")
def c_verbalise(_):
    bad, _c1 = fe_tags("At 3 .04 a .m. Eastern Standard Time.", *VOICE)
    good, _c2 = fe_tags("At 3:04 AM Eastern Standard Time.", *VOICE)
    words = [w["word"] for w in bad]
    ok = ("dot" in words or "point" in words) and len(bad) > len(good)
    return ("SURVIVES" if ok else "DIES",
            f"broken -> {len(bad)} words {words[:6]}; "
            f"clean -> {len(good)} words")


UNTESTED = [
    ("s4_different_units", "reference_s4_selects_different_units",
     "S4 renders from our VDB but picks different units",
     "needs the GPU VDB search (tools/vdb_fast.py) over every reference; "
     "not wired into spfy4m yet"),
    ("fe_blob_directory", "reference_fe_blob_is_a_directory",
     "fe_phoneme_blob.bin is a 553-entry table directory",
     "static-file proof, independent of the measurement layer; no re-test "
     "needed"),
    ("instrument_selfagree_55", "reference_instrument_selfagreement_55pct",
     "unit recovery self-agrees only ~55% on real-channel audio",
     "needs two real-channel captures of one text; the capture rig is not "
     "part of this harness"),
    ("zeromean0_ear", "reference_tobi_sweep_zeromean0",
     "SPFY_PROSODY_ZEROMEAN=0 lands accent realization on S4",
     "NEEDS-EAR: confirmed by listening, not by a metric"),
]


# ------------------------------------------------------------------ main ---
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--workers", type=int, default=default_workers())
    ap.add_argument("--only", default="")
    a = ap.parse_args()

    todo = [c for c in CLAIMS if a.only.lower() in c["id"].lower()]
    print(f"re-baseline: {len(todo)} testable claim(s), "
          f"{len(UNTESTED)} not testable here")
    print(f"workers={a.workers}  cpu={default_workers(0)}  "
          f"gpu={'yes' if gpu_available() else 'no (pyworld is CPU-only)'}")
    print("=" * 92)

    def run(c):
        try:
            v, d = c["fn"](None)
        except Exception as e:                        # noqa: BLE001
            v, d = "ERROR", f"{type(e).__name__}: {e}"
        return {**{k: c[k] for k in ("id", "memory", "statement", "category")},
                "verdict": v, "detail": d}

    results = pmap(run, todo, workers=a.workers,
                   desc="re-baselining claims", unit="claim")

    order = {"DIES": 0, "CHANGED": 1, "ERROR": 2, "SURVIVES": 3}
    results.sort(key=lambda r: order.get(r["verdict"], 9))

    print(f"\n{'verdict':9s} {'claim':22s} {'memory entry':46s}")
    print("-" * 92)
    for r in results:
        print(f"{r['verdict']:9s} {r['id']:22s} {r['memory'][:46]:46s}")
        print(f"          {r['statement']}")
        print(f"          -> {r['detail']}")
    print("\nNOT TESTED HERE")
    print("-" * 92)
    for cid, mem, st, why in UNTESTED:
        print(f"{'UNTESTED':9s} {cid:22s} {mem[:46]:46s}\n"
              f"          {st}\n          -> {why}")

    n = {v: sum(1 for r in results if r["verdict"] == v)
         for v in ("SURVIVES", "CHANGED", "DIES", "ERROR")}
    print("\n" + "=" * 92)
    print(f"SURVIVES {n['SURVIVES']}   CHANGED {n['CHANGED']}   "
          f"DIES {n['DIES']}   ERROR {n['ERROR']}   "
          f"UNTESTED {len(UNTESTED)}")

    OUT.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
    (OUT / f"{stamp.replace(':','').replace('-','')}.json").write_text(
        json.dumps({"utc": stamp, "results": results,
                    "untested": UNTESTED}, indent=1))
    print(f"wrote {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
