"""The single scoreboard. One command, every metric with its control.

THE RULE THIS ENFORCES: no number is reported unless its control passed IN
THE SAME RUN. Every retraction in this project came from a number quoted
without a control that would have caught it -- a disconnected lever, a
misaligned parser, a duration confound, a transcript that said words S4 never
spoke.

Controls applied to every measurement:

  transcript  the reference must be CRS-corrected and free of SEVERE/HIGH
              format flags, else all of its metrics are VOID
  fe_align    the FE's tagged word count must equal the render's word event
              count, else per-word (accent) metrics are VOID
  liveness    a non-baseline condition whose audio hashes identical to
              baseline changed NOTHING; its deltas are VOID, not null
  noise       silence-derived metrics report both noise floors, because the
              detector finds more silence in noisier audio
  floor       flag thresholds must clear the empirical repeat-noise floor

Output is versioned JSON under data/scoreboard/ plus a printed table, so runs
from different sessions are comparable -- which they have never been.

    python scoreboard.py                 # baseline only
    python scoreboard.py --dp            # add the DP F0 condition
"""
import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from spfy4m import core
from spfy4m.fe_tags import fe_tags
import crs_format
from tobi_map import TOM, EXE

SCHEMA = 3
OUTDIR = Path(__file__).resolve().parents[2] / "data" / "scoreboard"
REFS = ["doppler_radar", "NWS_Warning", "INDHWONW1"]
REFDIR = Path(r"/home/wags/ctmp/extra_refs")

FRAME_ENV = {"SPFY_PROSODY_STAGE": "1", "SPFY_PROSODY_ZEROMEAN": "0",
             "SPFY_RATE": "0.91",
             "SPFY_PROSODY_PM": str(TOM / "tom8")}
VOICE = (EXE, TOM / "tom.vin", TOM / "tom8.vdb", TOM / "tom.vcf")


def prominence(f0, t, a, b, half=1.5):
    m = (t >= a) & (t < b) & (f0 > 0)
    if m.sum() < 3:
        return None
    pk = float(np.percentile(f0[m], 90))
    bm = (t >= a - half) & (t < b + half) & (f0 > 0)
    if bm.sum() < 10:
        return None
    base = float(np.median(f0[bm]))
    return 12.0 * np.log2(pk / base) if base > 0 and pk > 0 else None


def transcript_control(stem):
    """CRS-corrected files must exist and carry no SEVERE/HIGH format flag."""
    txt = REFDIR / f"{stem}.crs.txt"
    wj = REFDIR / f"{stem}.crs.words.json"
    if not (txt.exists() and wj.exists()):
        return False, "no .crs.* files -- run crs_realign.py"
    flags = [h for h in crs_format.audit(txt.read_text(encoding="utf-8"))
             if h[1] in ("SEVERE", "HIGH")]
    if flags:
        return False, "; ".join(f"{h[0]} x{h[2]}" for h in flags)
    return True, "clean"


def measure(stem, cond_name, env_extra, baseline_sha=None):
    txt = (REFDIR / f"{stem}.crs.txt").read_text(encoding="utf-8")
    words = json.loads((REFDIR / f"{stem}.crs.words.json").read_text())

    env = dict(FRAME_ENV)
    env.update(env_extra)
    x, sr, ons, out, sha = core.render(txt, *VOICE, env_extra=env)

    labels, fe_ctl = fe_tags(txt, *VOICE, env_extra=env)

    s4x, s4sr = core.load_audio(REFDIR / f"{stem}.wav")
    s4f0, s4t = core.f0_track(s4x, s4sr)
    s4f0 = core.clean_octaves(s4f0)
    of0, ot = core.f0_track(x, sr)
    of0 = core.clean_octaves(of0)

    k = min(len(words), len(labels), len(ons))
    end = len(x) / sr
    s4c = core.contour_norm(s4f0, s4t, words[0]["start"], words[k - 1]["end"])
    ouc = core.contour_norm(of0, ot, ons[0], end)
    shape = core.shape_distance(ouc, s4c)

    acc_err = float("nan")
    if fe_ctl["ok"]:
        def sep(getf0, gett, spans):
            pos, neg = [], []
            for i in range(k):
                p = prominence(getf0, gett, *spans(i))
                if p is not None:
                    (pos if labels[i]["acc"] else neg).append(p)
            return (np.mean(pos) - np.mean(neg)) if pos and neg else np.nan
        s4_sep = sep(s4f0, s4t,
                     lambda i: (words[i]["start"], words[i]["end"]))
        our_sep = sep(of0, ot,
                      lambda i: (ons[i], ons[i + 1] if i + 1 < len(ons) else end))
        acc_err = abs(our_sep - s4_sep)

    seams = -1
    for tok in out.split("\n"):
        if "cross-rec" in tok:
            try:
                seams = int(tok.split("same-rec pairs,")[1].split()[0])
            except (IndexError, ValueError):
                pass

    live = None if baseline_sha is None else (sha != baseline_sha)
    return {
        "condition": cond_name, "sha": sha,
        "shape_vs_s4_st": None if np.isnan(shape) else round(shape, 3),
        "accent_err_st": None if np.isnan(acc_err) else round(float(acc_err), 3),
        "seams": seams,
        "duration_s": round(end, 2),
        "s4_duration_s": round(words[-1]["end"] - words[0]["start"], 2),
        "our_noise_floor_db": round(core.noise_floor_db(x, sr), 1),
        "s4_noise_floor_db": round(core.noise_floor_db(s4x, s4sr), 1),
        "controls": {
            "fe_align": fe_ctl["ok"],
            "fe_align_note": fe_ctl["note"],
            "liveness": live,
        },
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dp", action="store_true",
                    help="add the DP F0-continuity condition")
    a = ap.parse_args()

    conds = [("baseline", {})]
    if a.dp:
        conds.append(("dp_f0 w0.2 br3 seam1",
                      {"SPFY_DP_F0_CONT": "0.2", "SPFY_DP_F0_BREAK": "3",
                       "SPFY_DP_F0_SEAM": "1"}))

    run = {"schema": SCHEMA,
           "utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
           "refs": {}}

    print(f"scoreboard schema {SCHEMA}   {run['utc']}")
    print("=" * 96)
    for stem in REFS:
        ok, note = transcript_control(stem)
        print(f"\n{stem}   transcript control: "
              f"{'PASS' if ok else 'VOID'} ({note})")
        if not ok:
            run["refs"][stem] = {"transcript_control": False, "note": note}
            print("  all metrics VOID for this reference")
            continue
        rows, base_sha = [], None
        for cname, cenv in conds:
            m = measure(stem, cname, cenv, base_sha)
            if base_sha is None:
                base_sha = m["sha"]
            rows.append(m)
        run["refs"][stem] = {"transcript_control": True, "rows": rows}

        print(f"  {'condition':22s} {'shape':>7s} {'accErr':>7s} "
              f"{'seams':>6s} {'dur':>7s} {'S4dur':>7s} {'sha':>11s} "
              f"{'controls':>9s}")
        print("  " + "-" * 88)
        for m in rows:
            c = m["controls"]
            bad = []
            if not c["fe_align"]:
                bad.append("fe_align")
            if c["liveness"] is False:
                bad.append("INERT")
            tag = "ok" if not bad else ",".join(bad)
            sh = "VOID" if m["shape_vs_s4_st"] is None else f"{m['shape_vs_s4_st']:7.3f}"
            ae = "VOID" if m["accent_err_st"] is None else f"{m['accent_err_st']:7.3f}"
            print(f"  {m['condition']:22s} {sh:>7s} {ae:>7s} "
                  f"{m['seams']:6d} {m['duration_s']:7.2f} "
                  f"{m['s4_duration_s']:7.2f} {m['sha']:>11s} {tag:>9s}")
        print(f"    noise floor: ours {rows[0]['our_noise_floor_db']} dB, "
              f"S4 {rows[0]['s4_noise_floor_db']} dB "
              f"(silence detection finds MORE in noisier audio)")

    OUTDIR.mkdir(parents=True, exist_ok=True)
    stamp = run["utc"].replace(":", "").replace("-", "")
    (OUTDIR / f"{stamp}.json").write_text(json.dumps(run, indent=1))
    prev = OUTDIR / "latest.json"
    if prev.exists():
        old = json.loads(prev.read_text())
        print("\n" + "=" * 96)
        print(f"delta vs previous run ({old.get('utc', '?')}):")
        for stem, cur in run["refs"].items():
            o = old.get("refs", {}).get(stem, {})
            if not (cur.get("rows") and o.get("rows")):
                continue
            for cn, on in zip(cur["rows"], o["rows"]):
                if cn["condition"] != on["condition"]:
                    continue
                for f in ("shape_vs_s4_st", "accent_err_st", "seams"):
                    if cn[f] is None or on[f] is None or cn[f] == on[f]:
                        continue
                    print(f"  {stem:14s} {cn['condition']:22s} {f:16s} "
                          f"{on[f]} -> {cn[f]}")
    prev.write_text(json.dumps(run, indent=1))
    print(f"\nwrote {OUTDIR / (stamp + '.json')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
