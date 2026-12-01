"""Worst-word scorecard of a native Mara voice against 2.x Donna on held-out Wayback clips. Per FE word: duration
ratio and median-F0 difference (semitones, after removing each clip's register offset) against the Donna word in
the clip's MFA TextGrid, same-unit agreement with Donna's traced units, and seams (uid != previous + 1) inside the
word and at its start. Writes OUT_DIR/score.json and an ear page of the worst words (Donna | voice snippets).
  python n6_score.py VOICE_DIR MAP.json OUT_DIR [--env K=V ...] [--set test] [--worst 40] [--label NAME]"""
import difflib
import html
import json
import math
import os
import re
import subprocess
import sys
import tempfile
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import parselmouth
import soundfile as sf

sys.path.insert(0, str(Path(__file__).resolve().parent))
from n6_agree import CANON, DONNA, ROWS, SYNTH, arg, donna_rows, norm  # noqa: E402

SR = 8000
PAD = 0.15


def render(vd, text, env, wav):
    base = {k: v for k, v in os.environ.items() if not k.startswith("SPFY_")}
    with tempfile.TemporaryDirectory() as td:
        tf = Path(td) / "t.txt"
        tf.write_text(text, encoding="utf-8")
        dump = Path(td) / "d.ndjson"
        r = subprocess.run([SYNTH, "-s", "--no-update-check", "-f", str(tf), str(vd), str(wav)],
                           capture_output=True, text=True, encoding="utf-8", errors="replace",
                           env={**base, **env, "SPFY_UID_DUMP": str(dump), "SPFY_FE_RAW_DUMP": "1"})
        ev = [json.loads(ln) for ln in dump.read_text().splitlines()] if dump.exists() else []
    raw = " ".join(ln for ln in r.stderr.splitlines() if ln.startswith("[fe-raw]"))
    words = [(w.lower(), re.findall(r"([a-z]+)\(p", body))
             for w, body in re.findall(r"<([^\s>]+) \([^)]*\)[^\[]*\[(.*?)\] >", raw)]
    first_out = {}
    for e in ev:
        if e["t"] == "emit":
            k = (e["phrase"], e["slot"])
            first_out[k] = min(first_out.get(k, e["out"]), e["out"])
    centre = {(e["phrase"], e["slot"]): e["phone"] for e in ev if e["t"] == "cands"}
    picks = sorted((e for e in ev if e["t"] == "pick"), key=lambda e: (e["phrase"], e["slot"]))
    slots = [{"uid": p["uid"], "c": centre.get((p["phrase"], p["slot"]), -1),
              "out": first_out.get((p["phrase"], p["slot"]))} for p in picks]
    return words, slots


def tg_words(path):
    t = path.read_text(encoding="utf-8", errors="replace")
    m = re.search(r'name = "words".*?(?=item \[|\Z)', t, re.S)
    if not m:
        return []
    return [(float(a), float(b), c.lower()) for a, b, c in
            re.findall(r'xmin = ([\d.]+)\s+xmax = ([\d.]+)\s+text = "(.*?)"', m.group(0)) if c.strip()]


def f0_track(x, sr):
    p = parselmouth.Sound(x.astype(np.float64), sampling_frequency=sr).to_pitch(time_step=0.01, pitch_floor=85,
                                                                                pitch_ceiling=330)
    return p.xs(), p.selected_array["frequency"]


def med_f0(track, a, b):
    t, f = track
    v = f[(t >= a) & (t < b) & (f > 0)]
    return float(np.median(v)) if len(v) >= 3 else None


def score_clip(vd, stem, rows, lab, cmap, env, out):
    text = (DONNA / f"{stem}.txt").read_text(encoding="utf-8", errors="replace")
    wav = out / "wav" / f"{stem}.wav"
    words, allslots = render(vd, text, env, wav)
    y, sr = sf.read(str(wav))
    assert sr == SR
    if not allslots:
        return []
    nxt, after = [len(y)] * len(allslots), len(y)
    for i in range(len(allslots) - 1, -1, -1):
        nxt[i] = after
        if allslots[i]["out"] is not None:
            after = allslots[i]["out"]
    pau = {allslots[0]["c"] & ~1, allslots[0]["c"] | 1}
    idx = [i for i, s in enumerate(allslots) if s["c"] not in pau]
    k = 0
    spans = []
    for w, ph in words:
        spans.append(idx[k:k + 2 * len(ph)])
        k += 2 * len(ph)
    if k != len(idx):
        return []
    x, dsr = sf.read(str(DONNA / f"{stem}.wav"))
    if x.ndim > 1:
        x = x.mean(axis=1)
    tw = tg_words(DONNA / f"{stem}.TextGrid")
    trk_r, trk_d = f0_track(y, SR), f0_track(x, dsr)
    rk = defaultdict(list)
    for r in rows:
        rk[(r["wi"], r["word"])].append(r)
    rkeys = sorted(rk)
    sm_rows = difflib.SequenceMatcher(None, [norm(w) for _, w in rkeys], [norm(w) for w, _ in words], autojunk=False)
    rows_at = {}
    for tag, i1, i2, j1, j2 in sm_rows.get_opcodes():
        if tag == "equal":
            for a, b in zip(range(i1, i2), range(j1, j2)):
                rows_at[b] = rk[rkeys[a]]
    sm = difflib.SequenceMatcher(None, [norm(c) for _, _, c in tw], [norm(w) for w, _ in words], autojunk=False)
    res = []
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag != "equal":
            continue
        for a, b in zip(range(i1, i2), range(j1, j2)):
            seg = spans[b]
            starts = [allslots[i]["out"] for i in seg if allslots[i]["out"] is not None]
            if not seg or not starts:
                continue
            ra, rb = starts[0] / SR, nxt[seg[-1]] / SR
            seg = [allslots[i] for i in seg]
            da, db = tw[a][0], tw[a][1]
            if rb - ra < 0.02 or db - da < 0.02:
                continue
            uids = [e["uid"] for e in seg]
            prev = [allslots[i]["uid"] for i in spans[b - 1] if allslots[i]["uid"] >= 0][-1:] if b > 0 else []
            run = prev + [u for u in uids if u >= 0]
            seams = sum(1 for p, q in zip(run, run[1:]) if q != p + 1)
            n_rows = n_same = 0
            ph = words[b][1]
            for r in rows_at.get(b, []):
                if r["k"] >= len(ph) or CANON.get(ph[r["k"]], ph[r["k"]]) != CANON.get(r["phone"], r["phone"]):
                    continue
                want = cmap.get(str(r["unit"]))
                if want is None or want < 0:
                    continue
                n_rows += 1
                n_same += uids[2 * r["k"] + r["half"] - 1] == want
            res.append({"stem": stem, "fe": b, "word": words[b][0], "r": [ra, rb], "d": [da, db],
                        "f0r": med_f0(trk_r, ra, rb), "f0d": med_f0(trk_d, da, db),
                        "dur": (rb - ra) / max(db - da, 1e-3), "seams": seams, "rows": n_rows, "same": n_same,
                        "ctx": " ".join(w for w, _ in words[max(0, b - 2):b + 3])})
    st = [12 * math.log2(r["f0r"] / r["f0d"]) for r in res if r["f0r"] and r["f0d"]]
    off = float(np.median(st)) if st else 0.0
    for r in res:
        r["reg"] = off
        r["dst"] = 12 * math.log2(r["f0r"] / r["f0d"]) - off if r["f0r"] and r["f0d"] else None
        r["bad"] = (abs(r["dst"]) / 2 if r["dst"] is not None else 0) + 3 * abs(math.log2(max(r["dur"], 1e-3))) \
            + (1.5 * (1 - r["same"] / r["rows"]) if r["rows"] else 0) + 0.5 * r["seams"]
    return res


def snip(src, sr, a, b, dst):
    i, j = max(0, int((a - PAD) * sr)), int((b + PAD) * sr)
    x, _ = sf.read(str(src))
    sf.write(str(dst), x[i:j], sr)


def main():
    vd, m, out = Path(sys.argv[1]), json.loads(Path(sys.argv[2]).read_text(encoding="utf-8")), Path(sys.argv[3])
    (out / "wav").mkdir(parents=True, exist_ok=True)
    (out / "snip").mkdir(parents=True, exist_ok=True)
    env = dict(e.split("=", 1) for i, e in enumerate(sys.argv) if i and sys.argv[i - 1] == "--env")
    cmap, lab = m["map"], m["n6_label"]
    stems = sorted({r["stem"] for r in json.loads(ROWS.read_text())})
    which = arg("--set", "test")
    keep = set(stems[1::2]) if which == "test" else set(stems[0::2]) if which == "train" else set(stems)
    by = defaultdict(list)
    for r in donna_rows():
        if r["stem"] in keep:
            by[r["stem"]].append(r)
    todo = sorted(s for s in keep if (DONNA / f"{s}.TextGrid").exists())
    with ThreadPoolExecutor(22) as ex:
        res = [w for ws in ex.map(lambda s: score_clip(vd, s, by[s], lab, cmap, env, out), todo) for w in ws]
    (out / "score.json").write_text(json.dumps(res), encoding="utf-8")
    dst = [abs(r["dst"]) for r in res if r["dst"] is not None]
    lr = [abs(math.log2(r["dur"])) for r in res]
    rows_n = sum(r["rows"] for r in res)
    print(f"{out.name}: {len(res)} words in {len(todo)} clips; |dF0| median {np.median(dst):.2f} st; "
          f"|log2 dur| median {np.median(lr):.3f}; agreement {sum(r['same'] for r in res) / max(rows_n, 1):.1%}; "
          f"seams/word {np.mean([r['seams'] for r in res]):.2f}")
    worst = sorted(res, key=lambda r: -r["bad"])[:int(arg("--worst", "40"))]
    cells = []
    for i, r in enumerate(worst):
        snip(DONNA / f"{r['stem']}.wav", sf.info(str(DONNA / f"{r['stem']}.wav")).samplerate, *r["d"],
             out / "snip" / f"w{i}_ref.wav")
        snip(out / "wav" / f"{r['stem']}.wav", SR, *r["r"], out / "snip" / f"w{i}_v.wav")
        dtxt = f"{r['dst']:+.1f} st" if r["dst"] is not None else "n/a"
        agr = f"{r['same']}/{r['rows']}" if r["rows"] else "n/a"
        head = (f"#{i + 1} \u201c{r['word']}\u201d in \u2026{r['ctx']}\u2026 ({r['stem']}): pitch {dtxt} vs Donna, "
                f"duration x{r['dur']:.2f}, Donna units {agr}, seams {r['seams']}")
        figs = [("2.1.5 Donna", f"snip/w{i}_ref.wav"), (arg("--label", vd.name), f"snip/w{i}_v.wav")]
        pl = "".join(f'<figure><figcaption>{html.escape(c)}</figcaption><audio controls preload="none" '
                     f'src="{f}?v=1"></audio></figure>' for c, f in figs)
        cells.append(f'<section><p class="src">{html.escape(head)}</p><div class="row">{pl}</div></section>')
    for p in (r"/home/wags/Documents/ATTTomMara/tools/ear", r"/home/wags/Documents/ATTTomMara/tools/archive",
              r"/home/wags/Documents/ATTTomMara"):
        sys.path.insert(0, p)
    from arch_ear import PAGE
    note = (f"Worst words of {arg('--label', vd.name)} against 2.1.5 Donna on held-out Wayback clips (8 kHz "
            f"snippets, 150 ms padding). Rank = |pitch diff|/2 + 3*|log2 duration ratio| + 1.5*(1 - unit agreement) "
            f"+ 0.5*seams. Pitch diff is after removing each clip's overall register offset.")
    tpl = PAGE[:PAGE.index('<p class="note">')] + f'<p class="note">{html.escape(note)}</p>\n{{cells}}\n</body></html>\n'
    (out / "index.html").write_text(tpl.format(title=out.name, cells="".join(cells)), encoding="utf-8")
    print(f"http://192.168.1.3:8796/{out.name}/")


if __name__ == "__main__":
    main()
