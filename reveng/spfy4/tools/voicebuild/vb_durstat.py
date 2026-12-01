#!/usr/bin/env python3
"""How long does each half-phone actually PLAY, word by word, ours vs a reference.

The ear says "some half-phones are too short". Nothing measured that: every
duration number on record is an INVENTORY statistic, and
`project_realized_not_inventory` says an inventory stat cannot be compared to
synthesis. This measures the realized thing -- how many milliseconds of output
each selected half-phone occupies -- straight out of the engine.

    SPFY_UID_DUMP        one {"t":"emit",...,"out":N} per emitted half-phone;
                         `out` is the OUTPUT sample offset, so consecutive
                         deltas are the realized durations exactly
    SPFY_WORD_EVENTS_FILE  "<sample_offset>\\t<word_idx>" per FE word
    SPFY_ETAGS_DUMP      the tagged line, which names the FE's words

⭐ REALIZED == STORED for speech units. Verified on every render here: a run
with `dur=140` comes out `nom=1120` samples = 140 ms at 8 kHz. The engine does
NOT time-scale a unit toward a duration target; only `pau` is resized. So the
`--dur-floor-pct` admission gate, which thresholds the unit table's `dur_like`,
is a DIRECT control on output half-phone length -- which is why calibrating it
against a reference voice's realized durations is meaningful at all.

⚠ THE WORD COLUMN COMES FROM THE FE, NOT FROM text.split(). The word-event
records count FE words, and the FE splits "3:04" into three and "10" into one
whose spelling is "ten". Indexing a text.split() list with an FE word counter
drifts by one more word after every number and is what made `vb_whyword.py`
report every word built out of some other word.

    py vb_durstat.py --voice /home/wags/ctmp/crsmara_drop_f0 --ref jill \\
        ..\\..\\..\\..\\examples\\*.txt
    py vb_durstat.py --voice /home/wags/ctmp/crsmara_ac_p10 --ref /home/wags/ctmp/crsmara_ac_p5 \\
        --words-out /home/wags/ctmp/durwork  examples\\nws_warning.txt
"""
import argparse
import json
import os
import struct
import subprocess
import sys
import wave
from bisect import bisect_right
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, HERE)

from paths import SYNTH_EXE                  # noqa: E402
import vb_vin as V                           # noqa: E402
import vb_prsl as P                          # noqa: E402
import vb_build1                             # noqa: E402
import vb_fe                                 # noqa: E402
import vb_listen as L                        # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

SR = 8000.0
MIN_N = 200          # SPFY_VB_DUR_PCT_MIN_N -- the builder's own quorum


class Voice:
    """A voice resolved from a registry name or from a build directory."""

    def __init__(self, spec):
        d = L.VOICES.get(spec)
        if d is None:
            d = Path(spec)
            if not d.is_dir():
                raise SystemExit(f"not a voice name or directory: {spec!r}")
            vins = sorted(d.glob("*.vin"))
            if len(vins) != 1:
                raise SystemExit(f"{d}: expected exactly one .vin, "
                                 f"found {len(vins)}")
            stem = vins[0].stem
        else:
            stem = spec
        self.label = spec if L.VOICES.get(spec) else Path(spec).name
        self.dir, self.stem = Path(d), stem
        self.vin = self.dir / f"{stem}.vin"
        self.vdb = self.dir / f"{stem}8.vdb"
        self.vcf = self.dir / f"{stem}.vcf"
        for f in (self.vin, self.vdb, self.vcf):
            if not f.is_file():
                raise SystemExit(f"missing {f}")

        riff = V.Riff(V.read_encoded(self.vin))
        idx = vb_build1.phone_index(riff.get(b"feat"))
        f2n = {i: nm for nm, i in idx.items()}
        # phone_center is in LABL space; prsl/feat ids are not the same
        # permutation on tom-derived voices (vb_uidsrc.Src says why).
        l2f = P.labl_to_feat(riff)
        self.names = ({l: f2n.get(f, f"?{f}") for l, f in l2f.items()}
                      if l2f else f2n)
        ver, ud = V.unit_version(riff)
        stride = V.UNIT_LAYOUT[ver]["size"]
        n = len(ud) // stride
        raw = np.frombuffer(ud, dtype=np.uint8,
                            count=n * stride).reshape(n, stride)
        off = dict((f[0], f[1]) for f in V.UNIT_FIELDS[ver])
        self.n = n
        self.pc = raw[:, off["phone_center"]].astype(np.int32)
        self.dur = (raw[:, off["dur_like"]].astype(np.int64)
                    | (raw[:, off["dur_like"] + 1].astype(np.int64) << 8))

    def inventory(self):
        """{phone name: sorted np array of stored durations, ms}."""
        out = {}
        for lab in np.unique(self.pc):
            nm = self.names.get(int(lab))
            if nm is None:
                continue
            d = self.dur[self.pc == lab]
            d = d[d > 0]                 # the builder skips zero-length rows
            if d.size:
                out.setdefault(nm, []).append(d)
        return {k: np.sort(np.concatenate(v)) for k, v in out.items()}


def pct_linear(sorted_vals, pct):
    """The builder's own percentile (vb_corpus.c:pct_linear) = numpy 'linear'."""
    n = sorted_vals.size
    if n == 0:
        return 0.0
    if pct <= 0.0:
        return float(sorted_vals[0])
    if pct >= 100.0:
        return float(sorted_vals[-1])
    pos = (pct / 100.0) * (n - 1)
    lo = int(pos)
    if lo + 1 >= n:
        return float(sorted_vals[-1])
    return float(sorted_vals[lo]
                 + (sorted_vals[lo + 1] - sorted_vals[lo]) * (pos - lo))


def render(voice, text, work, tag):
    """One render with every dump on. Returns per-unit and per-word rows."""
    work = Path(work)
    work.mkdir(parents=True, exist_ok=True)
    uid = work / f"{tag}.uid.jsonl"
    wev = work / f"{tag}.wev"
    wav = work / f"{tag}.wav"
    # Stripping SPFY_* keeps an ambient variable from silently contaminating a
    # render, which is right. But it also made every env-gated experiment
    # UNMEASURABLE through this harness: SPFY_W_F0_MISS=0 was set in the shell,
    # vb_pitchcmp reported the accent at +4.40, and the number described a
    # configuration that was never rendered. SPFY_KEEP_ENV names the variables
    # this run means to pass through, so the exception is explicit and appears
    # in the command line rather than being inherited by accident.
    keep = {k.strip() for k in os.environ.get("SPFY_KEEP_ENV", "").split(",")
            if k.strip()}
    env = {k: v for k, v in os.environ.items()
           if not k.startswith("SPFY_") or k in keep}
    if keep:
        print(f"  [render] passing through: {', '.join(sorted(keep))}",
              file=sys.stderr)
    env["SPFY_UID_DUMP"] = str(uid)
    env["SPFY_WORD_EVENTS_FILE"] = str(wev)
    env["SPFY_ETAGS_DUMP"] = "1"
    # ⛔⛔ RENDER THE WAY THE DEMOS ARE RENDERED: `-f <file>`, NOT text on the
    # command line. The two are NOT equivalent -- the same nws_warning.txt came
    # out 906,036 bytes through `-f` and 900,912 as an argv string, a 320 ms
    # difference, because the argv form loses the file's line structure and the
    # FE phrases it differently. Measuring one while shipping the other is how
    # this tool "found" a 6 st pitch difference in audio nobody was listening
    # to. Any instrument here must drive the engine exactly as production does.
    src = work / f"{tag}.in.txt"
    src.write_text(text, encoding="utf-8")
    r = subprocess.run(
        [str(SYNTH_EXE), str(voice.vin), str(voice.vdb), str(voice.vcf),
         "-f", str(src), str(wav)],
        capture_output=True, env=env, timeout=1800)
    err = r.stderr.decode("utf-8", "replace")
    if r.returncode != 0:
        raise SystemExit(f"{voice.label}: synth rc={r.returncode}\n"
                         + err[-2000:])

    tagged = ""
    for line in err.splitlines():
        if "tagged output" in line:
            tagged += line.split(":", 1)[1]
    fe_words = [w for w, _p in vb_fe.parse_word_prons(tagged)]

    emits = []
    for line in uid.read_text(encoding="utf-8", errors="replace").splitlines():
        if not line.startswith('{"t":"emit"'):
            continue
        j = json.loads(line)
        emits.append((j["phrase"], j["slot"], j["uid"], j["out"],
                      j["run"], j["k"]))
    emits.sort()
    with wave.open(str(wav), "rb") as w:
        total = w.getnframes()

    marks = []
    for line in wev.read_text(encoding="utf-8", errors="replace").splitlines():
        f = line.split()
        if len(f) == 2:
            marks.append(int(f[0]))

    # ⛔ THE PER-UNIT `out` IS NOT ALWAYS USABLE, THE RUN START ALWAYS IS.
    # uid_dump_emit() places unit k of a run at out_start + (lp_k - lp_first),
    # and guards that with `lp_k >= lp_first`. A run that crosses an indx
    # split has local_pos restart from zero, so those units all collapse onto
    # out_start and the naive next-minus-this delta goes NEGATIVE -- it
    # reported an `ix` in "emergency" at -110 ms, and put jill's mean
    # |realized - stored| at 31 ms when the true figure is a rounding error.
    # Runs starts are monotonic, so take the run TOTAL from them and split it
    # by the units' own stored extents.
    runs, i = [], 0
    while i < len(emits):
        n_run = max(1, emits[i][4])
        runs.append(emits[i:i + n_run])
        i += n_run
    units, n_scaled = [], 0
    for ri, grp in enumerate(runs):
        start = grp[0][3]
        end = runs[ri + 1][0][3] if ri + 1 < len(runs) else total
        run_ms = max(0.0, (end - start) * 1000.0 / SR)
        st = [float(voice.dur[u]) if u < voice.n else 0.0
              for _p, _s, u, _o, _r, _k in grp]
        # 0xFFFF is a hole in the reference's own table, not a duration.
        tot = sum(x for x in st if 0.0 < x < 1000.0)
        if tot > 0.0 and all(0.0 < x < 1000.0 for x in st):
            if abs(tot - run_ms) <= 0.2:
                share = st
            else:
                share = [x * run_ms / tot for x in st]   # pau resize
                n_scaled += 1
        else:
            share = [run_ms / len(grp)] * len(grp)
            n_scaled += 1
        for (_p, _s, u, out, _r, _k), ms in zip(grp, share):
            nm = voice.names.get(int(voice.pc[u])) if u < voice.n else None
            stored = float(voice.dur[u]) if u < voice.n else 0.0
            wi = bisect_right(marks, out) - 1
            units.append({"uid": u, "out": out, "ms": ms, "phone": nm or "?",
                          "stored": stored, "run": len(grp),
                          "word": fe_words[wi] if 0 <= wi < len(fe_words)
                          else "", "widx": wi})

    words = []
    for wi, w in enumerate(fe_words):
        uu = [x for x in units if x["widx"] == wi]
        if not uu:
            continue
        speech = [x for x in uu if x["phone"] != "pau"]
        words.append({"idx": wi, "word": w, "units": uu, "speech": speech,
                      "ms": sum(x["ms"] for x in uu),
                      "sms": sum(x["ms"] for x in speech)})
    return {"units": units, "words": words, "total_ms": total * 1000.0 / SR,
            "fe_words": fe_words, "n_runs": len(runs), "n_scaled": n_scaled}


def word_table(res, fh):
    hdr = (f"  {'#':>4s} {'word':<18s} {'hp':>3s} {'total ms':>9s} "
           f"{'ms/hp':>7s} {'min hp':>7s}  shortest")
    print(hdr, file=fh)
    print("  " + "-" * 78, file=fh)
    for w in res["words"]:
        sp = w["speech"]
        if sp:
            lo = min(sp, key=lambda x: x["ms"])
            short = f"{lo['phone']} {lo['ms']:.1f}"
            per = w["sms"] / len(sp)
            lom = lo["ms"]
        else:
            short, per, lom = "(pau only)", 0.0, 0.0
        print(f"  {w['idx']:>4d} {w['word'][:18]:<18s} {len(sp):>3d} "
              f"{w['ms']:>9.1f} {per:>7.1f} {lom:>7.1f}  {short}", file=fh)


def summarise(name, res_list):
    ms = np.array([u["ms"] for r in res_list for u in r["units"]
                   if u["phone"] != "pau"])
    st = np.array([u["stored"] for r in res_list for u in r["units"]
                   if u["phone"] != "pau"])
    return {"name": name, "n": ms.size, "ms": ms, "stored": st,
            "mean": float(ms.mean()) if ms.size else 0.0,
            "median": float(np.median(ms)) if ms.size else 0.0,
            "p10": float(np.percentile(ms, 10)) if ms.size else 0.0,
            "p05": float(np.percentile(ms, 5)) if ms.size else 0.0}


def per_phone(res_list):
    out = {}
    for r in res_list:
        for u in r["units"]:
            if u["phone"] != "pau":
                out.setdefault(u["phone"], []).append(u["ms"])
    return {k: np.array(v) for k, v in out.items()}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("texts", nargs="+")
    ap.add_argument("--voice", required=True,
                    help="registry name or build directory")
    ap.add_argument("--ref", default="jill",
                    help="reference voice, rendered on the SAME text")
    ap.add_argument("--also", action="append", default=[],
                    help="extra arm(s) to measure, e.g. a p5 control")
    ap.add_argument("--work", default=r"/home/wags/ctmp/durwork")
    ap.add_argument("--words-out", default=None,
                    help="write the full per-word table per voice here")
    ap.add_argument("--sweep", default="2,5,10,15,20,25,30,35,40",
                    help="floor percentiles to evaluate")
    ap.add_argument("--ceil-sweep", default="97,98,99,99.5,100")
    ap.add_argument("--short", type=float, default=20.0,
                    help="list every emitted half-phone under this many ms")
    ap.add_argument("--detail", default=None,
                    help="comma-separated FE words to dump half-phone by "
                         "half-phone for every arm. For a defect the ear can "
                         "name (\"melBERNE\") the word total says nothing -- "
                         "the shape inside it is the whole question")
    a = ap.parse_args()

    texts = []
    for t in a.texts:
        p = Path(t)
        texts.append((p.stem, p.read_text(encoding="utf-8", errors="replace")))

    specs = [a.voice, a.ref] + list(a.also)
    voices = {}
    for s in specs:
        if s not in voices:
            voices[s] = Voice(s)

    jobs = [(s, stem, txt) for s in voices for stem, txt in texts]
    print(f"rendering {len(jobs)} (voice x text) pairs "
          f"through {SYNTH_EXE}\n")
    with ThreadPoolExecutor(max_workers=min(24, len(jobs))) as ex:
        futs = {ex.submit(render, voices[s], txt, a.work,
                          f"{voices[s].label}_{stem}"): (s, stem)
                for s, stem, txt in jobs}
        got = {}
        for f in futs:
            s, stem = futs[f]
            got[(s, stem)] = f.result()

    # -- per-word tables -----------------------------------------------------
    if a.words_out:
        od = Path(a.words_out)
        od.mkdir(parents=True, exist_ok=True)
    for s in specs:
        v = voices[s]
        fh = None
        if a.words_out:
            fh = open(Path(a.words_out) / f"words_{v.label}.txt", "w",
                      encoding="utf-8")
        for stem, _txt in texts:
            r = got[(s, stem)]
            head = (f"\n=== {v.label} :: {stem} === "
                    f"{r['total_ms']/1000.0:.2f} s, "
                    f"{len(r['fe_words'])} FE words, "
                    f"{len(r['units'])} half-phones")
            if fh:
                print(head, file=fh)
                word_table(r, fh)
        if fh:
            fh.close()

    # -- a named word, half-phone by half-phone -------------------------------
    if a.detail:
        want = [w.strip().lower() for w in a.detail.split(",") if w.strip()]
        for stem, _txt in texts:
            for target in want:
                hits = [(s, w) for s in specs
                        for w in got[(s, stem)]["words"]
                        if w["word"].lower() == target]
                if not hits:
                    continue
                print(f"\n=== {target!r} in {stem} ===")
                for s in specs:
                    for w in got[(s, stem)]["words"]:
                        if w["word"].lower() != target:
                            continue
                        sp = w["speech"]
                        # A run of consecutive uids is ONE recording played
                        # through; a break is a concatenation the ear may hear.
                        seq = []
                        for i, u in enumerate(sp):
                            j = "" if (i and u["uid"] == sp[i - 1]["uid"] + 1) \
                                else "|"
                            seq.append(f"{j}{u['phone']}:{u['ms']:.0f}")
                        print(f"  {voices[s].label:<20s} #{w['idx']:<4d} "
                              f"{w['ms']:>7.1f} ms  {len(sp)} hp")
                        print("      " + " ".join(seq))
        print()

    # -- run structure and the half split ------------------------------------
    # `--detail melbourne` showed ours breaking at EVERY phone boundary while
    # jill plays six half-phones from one recording, and every one of our
    # phones splitting into two IDENTICAL halves where hers differ. Both are
    # claims about the whole render, so both get counted over the whole render.
    print("RUN STRUCTURE -- consecutive uids play as one recording, no join")
    print(f"  {'arm':<22s} {'runs':>7s} {'hp/run':>8s} {'runs>=4':>8s} "
          f"{'joins/s':>9s}")
    for s in specs:
        uu = [u for stem, _t in texts for u in got[(s, stem)]["units"]
              if u["phone"] != "pau"]
        secs = sum(u["ms"] for u in uu) / 1000.0
        runs, cur = [], 1
        for i in range(1, len(uu)):
            if uu[i]["uid"] == uu[i - 1]["uid"] + 1:
                cur += 1
            else:
                runs.append(cur)
                cur = 1
        runs.append(cur)
        long_r = 100.0 * sum(1 for r in runs if r >= 4) / max(len(runs), 1)
        print(f"  {voices[s].label:<22s} {len(runs):>7d} "
              f"{len(uu)/max(len(runs),1):>8.2f} {long_r:>7.1f}% "
              f"{(len(runs)-1)/max(secs,1e-9):>9.2f}")

    print("\nHALF SPLIT -- do a phone's two halves have DIFFERENT durations?")
    print("  a midpoint cut on a 10 ms grid gives identical halves and throws "
          "away\n  the cue that distinguishes an onset from a coda")
    print(f"  {'arm':<22s} {'pairs':>7s} {'identical':>10s} "
          f"{'med |L-R|':>10s}")
    for s in specs:
        uu = [u for stem, _t in texts for u in got[(s, stem)]["units"]
              if u["phone"] != "pau"]
        d, i = [], 0
        while i + 1 < len(uu):
            if uu[i]["phone"] == uu[i + 1]["phone"]:
                d.append(abs(uu[i]["ms"] - uu[i + 1]["ms"]))
                i += 2
            else:
                i += 1
        if not d:
            continue
        dd = np.array(d)
        print(f"  {voices[s].label:<22s} {dd.size:>7d} "
              f"{100.0*float((dd < 0.5).mean()):>9.1f}% "
              f"{float(np.median(dd)):>10.1f}")

    print()
    # -- the numbers ---------------------------------------------------------
    print("REALIZED HALF-PHONE DURATION (pau excluded), all texts pooled")
    print(f"  {'arm':<22s} {'n':>7s} {'mean':>7s} {'median':>7s} "
          f"{'p5':>6s} {'p10':>6s} {'<20ms':>7s} {'<15ms':>7s} {'<10ms':>7s}")
    S = {}
    for s in specs:
        rl = [got[(s, stem)] for stem, _t in texts]
        S[s] = summarise(voices[s].label, rl)
        m = S[s]["ms"]
        print(f"  {voices[s].label:<22s} {m.size:>7d} {m.mean():>7.1f} "
              f"{np.median(m):>7.1f} {np.percentile(m,5):>6.1f} "
              f"{np.percentile(m,10):>6.1f} "
              f"{100.0*(m<20).mean():>6.1f}% {100.0*(m<15).mean():>6.1f}% "
              f"{100.0*(m<10).mean():>6.1f}%")

    # realized == stored is the assumption the whole calibration rests on
    print("\nREALIZED vs STORED (the gate thresholds STORED; they must agree)")
    for s in specs:
        rl = [got[(s, stem)] for stem, _t in texts]
        uu = [u for r in rl for u in r["units"] if u["phone"] != "pau"]
        d = np.array([u["ms"] - u["stored"] for u in uu])
        bad = sorted(uu, key=lambda u: -abs(u["ms"] - u["stored"]))[:3]
        nr = sum(r["n_runs"] for r in rl)
        ns = sum(r["n_scaled"] for r in rl)
        # ⚠ MEDIAN, not mean. jill has a single unit carrying 0xFFFF in
        # dur_like -- a hole in the vendor's own table -- and that one row
        # alone puts the mean at 31 ms and reads as a broken instrument.
        nsent = sum(1 for u in uu if u["stored"] >= 1000.0)
        print(f"  {voices[s].label:<22s} within 1 ms on "
              f"{100.0*(np.abs(d)<1.0).mean():>5.1f}% of units, "
              f"median |delta| {np.median(np.abs(d)):.3f} ms, "
              f"mean {np.abs(d).mean():.2f} "
              f"[{ns}/{nr} runs rescaled, {nsent} sentinel dur rows]")
        for u in bad:
            if abs(u["ms"] - u["stored"]) > 1.0:
                print(f"      worst: uid {u['uid']:>7d} {u['phone']:<4s} "
                      f"word={u['word'][:14]!r:<16s} realized {u['ms']:.0f} "
                      f"stored {u['stored']:.0f}")

    ours, ref = S[a.voice], S[a.ref]
    print(f"\nGAP  {voices[a.voice].label} vs {voices[a.ref].label}: "
          f"mean {ours['mean']:.1f} vs {ref['mean']:.1f} ms "
          f"({100.0*(ours['mean']/ref['mean']-1.0):+.1f}%), "
          f"median {ours['median']:.1f} vs {ref['median']:.1f} ms")

    # -- PAIRED, slot by slot ------------------------------------------------
    # Both arms render the SAME FE phone string, so the k-th non-pau
    # half-phone is the same slot in both. A pooled mean hides a defect that
    # moves half the slots in opposite directions; this does not.
    def seq(s):
        return [u for stem, _t in texts
                for u in got[(s, stem)]["units"] if u["phone"] != "pau"]
    so, sr = seq(a.voice), seq(a.ref)
    paired = len(so) == len(sr) and all(x["phone"] == y["phone"]
                                        for x, y in zip(so, sr))
    print(f"\nPAIRED slot-by-slot vs {voices[a.ref].label}: "
          f"{len(so)} vs {len(sr)} half-phones, phone strings "
          f"{'IDENTICAL' if paired else 'DIFFER -- pairing refused'}")
    if paired:
        do = np.array([x["ms"] for x in so])
        dr = np.array([y["ms"] for y in sr])
        d = do - dr
        # ⚠ a control that can fail: pairing shifted by one slot must look
        # clearly worse than the true pairing, or the pairing proves nothing.
        sh = np.abs(do[1:] - dr[:-1]).mean()
        print(f"  ours-minus-ref  mean {d.mean():+.2f} ms   "
              f"median {np.median(d):+.1f} ms   |diff| {np.abs(d).mean():.1f} ms"
              f"   [shift-by-1 control {sh:.1f} ms — must be larger]")
        print(f"  ours SHORTER on {100.0*(d<0).mean():.1f}% of slots, "
              f"by >10 ms on {100.0*(d<-10).mean():.1f}%, "
              f">20 ms on {100.0*(d<-20).mean():.1f}%")
        print(f"  ours LONGER  on {100.0*(d>0).mean():.1f}% of slots, "
              f"by >10 ms on {100.0*(d>10).mean():.1f}%, "
              f">20 ms on {100.0*(d>20).mean():.1f}%")
        worst = np.argsort(d)[:15]
        print("  the 15 slots where ours is shortest relative to the "
              "reference:")
        for i in worst:
            print(f"    {so[i]['phone']:<4s} word={so[i]['word'][:16]:<16s} "
                  f"ours {do[i]:>5.0f}  ref {dr[i]:>5.0f}   {d[i]:>+6.0f} ms")

    # -- phrase-final lengthening -------------------------------------------
    # Every big shortfall in the per-word table sits at the end of a phrase
    # ("near...", "villages...", "degrees,"). Split the paired deltas by
    # whether the word is followed by a pau: if the gap is concentrated
    # there, no per-phone floor can reach it, because the same phone is
    # correct elsewhere in the same render.
    if paired:
        fin_o, fin_r, mid_o, mid_r = [], [], [], []
        for stem, _t in texts:
            ro, rr = got[(a.voice, stem)], got[(a.ref, stem)]
            uo = ro["units"]
            final = set()
            for i, u in enumerate(uo):
                if u["phone"] == "pau" and i:
                    prev = uo[i - 1]
                    if prev["phone"] != "pau":
                        final.add(prev["widx"])
            if uo:
                final.add(uo[-1]["widx"])
            for x, y in zip([u for u in uo if u["phone"] != "pau"],
                            [u for u in rr["units"] if u["phone"] != "pau"]):
                if x["widx"] in final:
                    fin_o.append(x["ms"]); fin_r.append(y["ms"])
                else:
                    mid_o.append(x["ms"]); mid_r.append(y["ms"])
        fo, fr = np.array(fin_o), np.array(fin_r)
        mo, mr = np.array(mid_o), np.array(mid_r)
        print("\nPHRASE-FINAL vs PHRASE-MEDIAL (half-phones, ours vs ref)")
        print(f"  phrase-final  n={fo.size:<5d} ours {fo.mean():>6.1f}  "
              f"ref {fr.mean():>6.1f}   {fo.mean()-fr.mean():>+6.1f} ms/hp "
              f"({100.0*(fo.mean()/fr.mean()-1.0):+.1f}%)")
        print(f"  phrase-medial n={mo.size:<5d} ours {mo.mean():>6.1f}  "
              f"ref {mr.mean():>6.1f}   {mo.mean()-mr.mean():>+6.1f} ms/hp "
              f"({100.0*(mo.mean()/mr.mean()-1.0):+.1f}%)")
        print(f"  ref lengthens phrase-final by "
              f"{100.0*(fr.mean()/mr.mean()-1.0):+.1f}%, "
              f"we lengthen by {100.0*(fo.mean()/mo.mean()-1.0):+.1f}%")

    # -- per phone -----------------------------------------------------------
    pp_o = per_phone([got[(a.voice, stem)] for stem, _t in texts])
    pp_r = per_phone([got[(a.ref, stem)] for stem, _t in texts])
    rows = []
    for ph in sorted(set(pp_o) & set(pp_r)):
        o, r = pp_o[ph], pp_r[ph]
        if o.size < 8 or r.size < 8:
            continue
        rows.append((o.mean() - r.mean(), ph, o.size, o.mean(), r.mean()))
    rows.sort()
    print(f"\nPER PHONE, ours minus {voices[a.ref].label} (mean ms, "
          f">=8 tokens each). 12 shortest, 6 longest:")
    for d, ph, n, om, rm in rows[:12] + [(None, None, None, None, None)] \
            + rows[-6:]:
        if ph is None:
            print("   ...")
            continue
        print(f"   {ph:<5s} n={n:<4d} ours {om:>6.1f}  ref {rm:>6.1f}   "
              f"{d:>+6.1f}")

    # -- per word, worst paired shortfalls -----------------------------------
    if paired:
        wo = {}
        for x, y in zip(so, sr):
            wo.setdefault((x["widx"], x["word"]), []).append(x["ms"] - y["ms"])
        wr = sorted(((float(np.sum(v)), k[1], len(v)) for k, v in wo.items()))
        print("\nPER WORD, total ms ours minus ref. 12 shortest, 6 longest:")
        for t, w, n in wr[:12] + [(None, None, None)] + wr[-6:]:
            if w is None:
                print("   ...")
                continue
            print(f"   {w[:20]:<20s} {n:>3d} hp   {t:>+7.0f} ms")

    # -- what is actually short, in absolute ms ------------------------------
    # The relative table answers "shorter than the reference". The ear does
    # not hear a ratio; it hears a clipped consonant. These are the units a
    # floor could still reach, with what the reference did in the same slot.
    print(f"\nEVERY EMITTED HALF-PHONE UNDER {a.short:.0f} ms "
          f"(the ones a floor could still remove)")
    if paired:
        cand = [(x["ms"], x["phone"], x["word"], y["ms"])
                for x, y in zip(so, sr) if x["ms"] < a.short]
    else:
        cand = [(x["ms"], x["phone"], x["word"], float("nan")) for x in so
                if x["ms"] < a.short]
    cand.sort()
    print(f"  {len(cand)} of {len(so)} ({100.0*len(cand)/len(so):.2f}%)")
    for ms, ph, w, rms in cand[:30]:
        print(f"    {ms:>5.1f} ms  {ph:<5s} {w[:22]:<22s} "
              f"ref {rms:>5.1f} ms")
    if len(cand) > 30:
        print(f"    ... and {len(cand)-30} more")
    byph = {}
    for ms, ph, _w, _r in cand:
        byph[ph] = byph.get(ph, 0) + 1
    print("  by phone: " + "  ".join(f"{k}:{v}" for k, v in
                                     sorted(byph.items(), key=lambda x: -x[1])))

    # -- the floor calibration ----------------------------------------------
    ovin = voices[a.voice].inventory()
    rvin = voices[a.ref].inventory()

    # ⭐ THE CONTROL THAT DECIDES WHAT THE GAP MEANS. The reference is a
    # DIFFERENT SPEAKER, so "shorter than jill" can just be how she talks. Our
    # own inventory is her own corpus (each unit is half an aligned phone), so
    # comparing our RENDER against OUR INVENTORY asks the separable question:
    # is selection picking the short tail of what we have?
    #   render << our inventory  -> selection bias, fixable in the build
    #   render ~= our inventory  -> faithful to her; the gap to jill is style
    print("\nIS IT SELECTION OR IS IT HER?  render mean vs OUR OWN inventory "
          f"mean vs {voices[a.ref].label}'s render")
    print(f"  {'phone':<6s} {'n':>4s} {'ours':>7s} {'our inv':>8s} "
          f"{'sel bias':>9s} {'ref rend':>9s} {'ref inv':>8s} "
          f"{'inv gap':>8s}")
    trouble = []
    for _d, ph, n, om, rm in rows:
        oi = ovin.get(ph)
        ri = rvin.get(ph)
        if oi is None or ri is None:
            continue
        bias = om - float(oi.mean())
        invgap = float(oi.mean()) - float(ri.mean())
        trouble.append((bias, ph, n, om, float(oi.mean()), rm,
                        float(ri.mean()), invgap))
    trouble.sort()
    for bias, ph, n, om, oim, rm, rim, invgap in trouble[:10]:
        print(f"  {ph:<6s} {n:>4d} {om:>7.1f} {oim:>8.1f} {bias:>+9.1f} "
              f"{rm:>9.1f} {rim:>8.1f} {invgap:>+8.1f}")
    print("   ...")
    for bias, ph, n, om, oim, rm, rim, invgap in trouble[-4:]:
        print(f"  {ph:<6s} {n:>4d} {om:>7.1f} {oim:>8.1f} {bias:>+9.1f} "
              f"{rm:>9.1f} {rim:>8.1f} {invgap:>+8.1f}")
    ab = np.array([t[0] for t in trouble])
    print(f"  selection bias over {len(trouble)} phones: mean {ab.mean():+.2f} "
          f"ms, median {np.median(ab):+.2f} ms  "
          f"(0 = the render is a fair draw from our own inventory)")
    print(f"\nFLOOR CALIBRATION -- thresholds read off "
          f"{voices[a.ref].label}'s inventory, exactly as the builder does")
    print(f"  {'p':>6s} {'thr dx/ih/s (ms)':>20s} {'emitted below':>14s} "
          f"{'predicted mean':>15s} {'vs ref':>8s}")
    # ⚠ STORED, not realized. The gate thresholds the unit table's dur_like;
    # scoring it against the realized value charges it for WSOLA jitter and
    # reports units "below the floor" that the floor did admit correctly.
    emitted = [(u["phone"], u["stored"])
               for stem, _t in texts for u in got[(a.voice, stem)]["units"]
               if u["phone"] != "pau" and 0.0 < u["stored"] < 1000.0]
    for pct in [float(x) for x in a.sweep.split(",")]:
        thr = {ph: pct_linear(v, pct) for ph, v in rvin.items()
               if v.size >= MIN_N}
        # a unit under the floor is withheld; its replacement is unknown, so
        # charge it the mean of what WOULD still be admissible for its phone
        repl = {}
        for ph, t in thr.items():
            adm = ovin.get(ph)
            if adm is None:
                continue
            adm = adm[adm >= t]
            repl[ph] = float(adm.mean()) if adm.size else None
        vals, nbelow = [], 0
        for ph, ms in emitted:
            t = thr.get(ph)
            if t is not None and ms < t and repl.get(ph):
                vals.append(repl[ph])
                nbelow += 1
            else:
                vals.append(ms)
        pm = float(np.mean(vals))
        show = "/".join(f"{thr.get(p, float('nan')):.0f}"
                        for p in ("dx", "ih", "s"))
        print(f"  {pct:>6.1f} {show:>20s} {100.0*nbelow/len(emitted):>13.1f}% "
              f"{pm:>15.1f} {100.0*(pm/ref['mean']-1.0):>+7.1f}%")

    print(f"\nCEILING -- {voices[a.ref].label} p99 is the current setting; "
          f"how much of ours it would cut")
    for pct in [float(x) for x in a.ceil_sweep.split(",")]:
        thr = {ph: pct_linear(v, pct) for ph, v in rvin.items()
               if v.size >= MIN_N}
        above = sum(1 for ph, ms in emitted
                    if thr.get(ph) is not None and ms > thr[ph])
        inv_above = sum(int((v > thr[ph]).sum())
                        for ph, v in ovin.items() if ph in thr)
        inv_tot = sum(int(v.size) for ph, v in ovin.items() if ph in thr)
        print(f"  p{pct:<6g} emitted above {100.0*above/len(emitted):>5.1f}%   "
              f"inventory above {100.0*inv_above/max(inv_tot,1):>5.1f}%")
    return 0


if __name__ == "__main__":
    sys.exit(main())
