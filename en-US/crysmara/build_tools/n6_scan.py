"""Bulk outlier scan of a native Mara voice over real NWS text (Donna cues in /mnt/d/__crs/corpus.db, read-only).
Thresholds are Donna's own: the 99.5th percentile, over every interior phone boundary of the Wayback clips (MFA
TextGrids), of the F0 jump (40 ms each side, both voiced) and the energy jump (20 ms each side), and per phone label
of the phone duration. The voice is measured on the same population (its interior phone boundaries and phones), so
its exceed rate compares directly with Donna's 0.5%. The worst sentences go to an ear page with the flagged words.
  python n6_scan.py VOICE_DIR OUT_DIR [--env K=V ...] [--n 2000] [--limit N] [--worst 30] [--label NAME]"""
import html
import json
import math
import os
import random
import re
import sqlite3
import subprocess
import sys
import tempfile
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import soundfile as sf

sys.path.insert(0, str(Path(__file__).resolve().parent))
from n6_agree import CANON, DONNA, SYNTH, arg  # noqa: E402
from n6_score import f0_track  # noqa: E402

DB = "file:/mnt/d/__crs/corpus.db?mode=ro"
Q = 99.5
W_F0, W_E = 0.04, 0.02


def canon(p):
    p = re.sub(r"\d", "", p.lower())
    return CANON.get(p, p)


def rms_db(x, sr, a, b):
    i, j = max(0, int(a * sr)), max(0, int(b * sr))
    seg = x[i:j]
    return 10 * math.log10(float(np.mean(seg ** 2)) + 1e-10) if len(seg) > 8 else None


def win_f0(track, a, b):
    t, f = track
    v = f[(t >= a) & (t < b) & (f > 0)]
    return float(np.median(v)) if len(v) >= 2 else None


def boundary_feats(x, sr, track, phones):
    """phones = [(start, end, label)] contiguous non-silence; jumps at each interior boundary"""
    out = []
    for (a0, b0, l0), (a1, b1, l1) in zip(phones, phones[1:]):
        if abs(a1 - b0) > 0.005:
            continue
        t = b0
        fa, fb = win_f0(track, t - W_F0, t), win_f0(track, t, t + W_F0)
        ea, eb = rms_db(x, sr, t - W_E, t), rms_db(x, sr, t, t + W_E)
        out.append((t, abs(12 * math.log2(fb / fa)) if fa and fb else None,
                    abs(eb - ea) if ea is not None and eb is not None else None))
    return out


def donna_phones(tg):
    t = tg.read_text(encoding="utf-8", errors="replace")
    m = re.search(r'name = "phones".*?(?=item \[|\Z)', t, re.S)
    ivs = [(float(a), float(b), c) for a, b, c in
           re.findall(r'xmin = ([\d.]+)\s+xmax = ([\d.]+)\s+text = "(.*?)"', m.group(0))]
    return [(a, b, canon(c)) for a, b, c in ivs if c.strip() and c.lower() not in ("sil", "sp", "spn")]


def donna_stats():
    def one(tg):
        x, sr = sf.read(str(tg.with_suffix(".wav")))
        if x.ndim > 1:
            x = x.mean(axis=1)
        ph = donna_phones(tg)
        return boundary_feats(x, sr, f0_track(x, sr), ph), [(l, b - a) for a, b, l in ph]
    tgs = sorted(DONNA.glob("*.TextGrid"))
    with ThreadPoolExecutor(22) as ex:
        res = list(ex.map(one, tgs))
    f0 = [j for b, _ in res for _, j, _ in b if j is not None]
    en = [e for b, _ in res for _, _, e in b if e is not None]
    dur = defaultdict(list)
    for _, d in res:
        for l, v in d:
            dur[l].append(v)
    return {"f0": float(np.percentile(f0, Q)), "en": float(np.percentile(en, Q)),
            "dur": {l: float(np.percentile(v, Q)) for l, v in dur.items() if len(v) >= 30},
            "n_bound": len(f0), "clips": len(tgs)}


def texts(n, seed=7):
    c = sqlite3.connect(DB, uri=True)
    rows = c.execute("select distinct text from cues where lower(speaker) like '%donna%' or lower(speaker) like "
                     "'%mara%'").fetchall()
    ts = sorted({re.sub(r"\s+", " ", r[0]).strip() for r in rows if r[0] and 40 <= len(r[0].strip()) <= 260})
    random.Random(seed).shuffle(ts)
    return ts[:n], len(ts)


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
    first = {}
    for e in ev:
        if e["t"] == "emit":
            k = (e["phrase"], e["slot"])
            first[k] = min(first.get(k, e["out"]), e["out"])
    centre = {(e["phrase"], e["slot"]): e["phone"] for e in ev if e["t"] == "cands"}
    picks = sorted((e for e in ev if e["t"] == "pick"), key=lambda e: (e["phrase"], e["slot"]))
    return words, [(p["uid"], centre.get((p["phrase"], p["slot"]), -1), first.get((p["phrase"], p["slot"])))
                   for p in picks]


def scan_one(vd, env, text, i, out, th):
    wav = out / "wav" / f"t{i:04d}.wav"
    words, slots = render(vd, text, env, wav)
    if not slots:
        return None
    x, sr = sf.read(str(wav))
    nxt, after = [len(x)] * len(slots), len(x)
    for k in range(len(slots) - 1, -1, -1):
        nxt[k] = after
        if slots[k][2] is not None:
            after = slots[k][2]
    pau = {slots[0][1] & ~1, slots[0][1] | 1}
    idx = [k for k, s in enumerate(slots) if s[1] not in pau]
    if sum(2 * len(p) for _, p in words) != len(idx):
        return None
    phones, k = [], 0
    for wi, (w, ph) in enumerate(words):
        for pi, p in enumerate(ph):
            h1, h2 = idx[k], idx[k + 1]
            k += 2
            s = slots[h1][2] if slots[h1][2] is not None else slots[h2][2]
            if s is None:
                continue
            seam = slots[h1][0] >= 0 and k > 2 and slots[idx[k - 3]][0] >= 0 and slots[h1][0] != slots[idx[k - 3]][0] + 1
            phones.append((s / sr, nxt[h2] / sr, canon(p), wi, seam))
    track = f0_track(x, sr)
    bf = boundary_feats(x, sr, track, [(a, b, l) for a, b, l, _, _ in phones])
    at = {round(t, 4): (j, e) for t, j, e in bf}
    flags = []
    n_b = n_wb = n_wj = 0
    for (a0, b0, l0, w0, _), (a1, b1, l1, w1, seam) in zip(phones, phones[1:]):
        v = at.get(round(b0, 4))
        if v is None:
            continue
        n_b += 1
        j, e = v
        if w1 != w0 and j is not None:
            n_wb += 1
            n_wj += j > 3.0
        if j is not None and j > th["f0"]:
            flags.append({"kind": "pitch jump", "t": b0, "val": j, "x": j / th["f0"], "word": words[w1][0],
                          "seam": seam})
        if e is not None and e > th["en"]:
            flags.append({"kind": "energy jump", "t": b0, "val": e, "x": e / th["en"], "word": words[w1][0],
                          "seam": seam})
    n_p = 0
    for a, b, l, wi, _ in phones:
        lim = th["dur"].get(l)
        if lim:
            n_p += 1
            if b - a > lim:
                flags.append({"kind": f"long {l}", "t": a, "val": b - a, "x": (b - a) / lim, "word": words[wi][0],
                              "seam": False})
    return {"i": i, "text": text, "flags": flags, "n_bound": n_b, "n_phone": n_p, "n_wb": n_wb, "n_wj": n_wj,
            "score": sum(f["x"] for f in flags), "dur": len(x) / sr}


def main():
    vd, out = Path(sys.argv[1]), Path(sys.argv[2])
    (out / "wav").mkdir(parents=True, exist_ok=True)
    env = dict(e.split("=", 1) for i, e in enumerate(sys.argv) if i and sys.argv[i - 1] == "--env")
    thp = out.parent / "n6_scan_donna_thresholds.json"
    if thp.exists():
        th = json.loads(thp.read_text())
    else:
        th = donna_stats()
        thp.write_text(json.dumps(th, indent=1))
    print(f"Donna thresholds (p{Q} over {th['n_bound']} boundaries, {th['clips']} clips): pitch jump "
          f"{th['f0']:.2f} st, energy jump {th['en']:.1f} dB, {len(th['dur'])} phone-duration limits", flush=True)
    ts, total = texts(int(arg("--n", "2000")))
    if arg("--limit"):
        ts = ts[:int(arg("--limit"))]
    print(f"{len(ts)} of {total} distinct Donna cue texts", flush=True)
    with ThreadPoolExecutor(22) as ex:
        res = [r for r in ex.map(lambda a: scan_one(vd, env, a[1], a[0], out, th), enumerate(ts)) if r]
    (out / "scan.json").write_text(json.dumps(res), encoding="utf-8")
    nb = sum(r["n_bound"] for r in res)
    npn = sum(r["n_phone"] for r in res)
    fj = sum(1 for r in res for f in r["flags"] if f["kind"] == "pitch jump")
    fe = sum(1 for r in res for f in r["flags"] if f["kind"] == "energy jump")
    fd = sum(1 for r in res for f in r["flags"] if f["kind"].startswith("long"))
    seam_j = sum(1 for r in res for f in r["flags"] if f["kind"] == "pitch jump" and f["seam"])
    print(f"{arg('--label', vd.name)}: {len(res)} sentences scanned, {nb} boundaries, {npn} phones; "
          f"pitch-jump flags {fj / max(nb, 1):.2%} ({seam_j} at unit seams), energy-jump {fe / max(nb, 1):.2%}, "
          f"long phones {fd / max(npn, 1):.2%}  (Donna: 0.50% each by construction); word-boundary jumps >3 st "
          f"{sum(r['n_wj'] for r in res) / max(sum(r['n_wb'] for r in res), 1):.1%} (Donna ~3.5% on Wayback); "
          f"sentences with no flag {sum(1 for r in res if not r['flags']) / max(len(res), 1):.0%}")
    worst = sorted(res, key=lambda r: -r["score"])[:int(arg("--worst", "30"))]
    cells = []
    for r in worst:
        fl = "; ".join(f"{f['kind']} at \u201c{f['word']}\u201d ({f['t']:.2f} s, "
                       f"{f['val']:.2f}{' st' if 'pitch' in f['kind'] else ' dB' if 'energy' in f['kind'] else ' s'}"
                       f"{', unit seam' if f['seam'] else ''})" for f in sorted(r["flags"], key=lambda f: -f["x"])[:6])
        cells.append(f'<section><p class="src">{html.escape(r["text"])}</p><p class="src">{html.escape(fl)}</p>'
                     f'<div class="row"><figure><figcaption>{html.escape(arg("--label", vd.name))} (8 kHz)'
                     f'</figcaption><audio controls preload="none" src="wav/t{r["i"]:04d}.wav?v=1"></audio>'
                     f'</figure></div></section>')
    for p in (r"/home/wags/Documents/ATTTomMara/tools/ear", r"/home/wags/Documents/ATTTomMara/tools/archive",
              r"/home/wags/Documents/ATTTomMara"):
        sys.path.insert(0, p)
    from arch_ear import PAGE
    note = (f"Worst {len(worst)} of {len(res)} real Donna NWS cue texts rendered by {arg('--label', vd.name)}. "
            f"A flag = a pitch jump, energy jump or phone length beyond what Donna herself does at 99.5% of her own "
            f"phone boundaries ({th['f0']:.1f} st, {th['en']:.0f} dB, per-phone limits). Flags are listed with the "
            f"time in the clip.")
    tpl = PAGE[:PAGE.index('<p class="note">')] + f'<p class="note">{html.escape(note)}</p>\n{{cells}}\n</body></html>\n'
    (out / "index.html").write_text(tpl.format(title=out.name, cells="".join(cells)), encoding="utf-8")
    print(f"http://192.168.1.3:8796/{out.name}/")


if __name__ == "__main__":
    main()
