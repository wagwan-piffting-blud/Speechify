"""CRS Archive speaker turns as clips the Wayback pipeline takes (swi_fe_dump.py -> wb_dense.py -> retrain_voice.sh).
The archive (/mnt/d/__crs, read only) holds off-air recordings; each has a transcript sidecar: speaker turns ->
sentences -> words with times (WhisperX), and a speaker name per sentence.

  python archive_clips.py cut SPEAKER OUT_DIR [--max N] [--secs 30]
      every turn of SPEAKER, cut at sentence ends into clips of about --secs seconds: OUT_DIR/<stem>.wav (8 kHz mono),
      <stem>.txt (the transcript), <stem>.words.json (word times inside the clip, source, speaker confidence).
      --max N keeps an even spread of N clips over the recordings.
  python archive_clips.py grids OUT_DIR FE_DIR
      OUT_DIR/<stem>.TextGrid for the decoder: one interval per word of the front end's output (FE_DIR/<stem>.fe).
      A front-end word the transcript has too takes the transcript's times; a stretch the two write differently
      ("63%" against "sixty three percent") shares the stretch's time by number of sounds."""
import difflib
import json
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import soundfile as sf

CRS = Path("/mnt/d/__crs")
PAD = 0.25


def arg(name, default):
    return sys.argv[sys.argv.index(name) + 1] if name in sys.argv else default


def norm(w):
    return re.sub(r"[^a-z']", "", w.lower())


def turns(speaker, secs):
    for side in sorted((CRS / "sidecars").glob("*/*.json")):
        d = json.loads(side.read_text(encoding="utf-8"))
        rel = d.get("source", {}).get("rel")
        if not rel or not (CRS / "synced" / rel).exists():
            continue
        base = re.sub(r"[^A-Za-z0-9]+", "_", side.parent.name.split("(")[-1].strip(")") + "_" + side.stem).strip("_")
        k = 0
        for cy in d.get("cycles", []):
            for para in cy.get("paragraphs", []):
                cur = []
                for s in para.get("sentences", []) + [None]:
                    ok = s is not None and s.get("speaker") == speaker and s.get("words")
                    timed = [w for w in s["words"] if "start_s" in w and w.get("start_s") is not None] if ok else []
                    if ok and timed:
                        cur.append(s)
                    full = cur and sum(x["end_s"] - x["start_s"] for x in cur) >= secs
                    if cur and (not ok or not timed or full):
                        yield f"{base}_{k:03d}", rel, cur
                        k += 1
                        cur = []


def cut(job):
    stem, rel, sents, out = job
    wav = out / f"{stem}.wav"
    if wav.exists() and (out / f"{stem}.words.json").exists():
        return True
    words = [w for s in sents for w in s["words"]]
    st = [w["start_s"] for w in words if w.get("start_s") is not None]
    en = [w["end_s"] for w in words if w.get("end_s") is not None]
    a = max(0.0, min(st) - PAD)
    b = max(en) + PAD
    r = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{a:.3f}", "-t", f"{b - a:.3f}", "-i", str(CRS / "synced" / rel),
                        "-ac", "1", "-ar", "8000", "-f", "f32le", "-"], capture_output=True)
    x = np.frombuffer(r.stdout, np.float32)
    if r.returncode or len(x) < 4000:
        return False
    sf.write(wav, x, 8000, subtype="PCM_16")
    (out / f"{stem}.txt").write_text(" ".join(s["text"].strip() for s in sents) + "\n", encoding="utf-8")
    (out / f"{stem}.words.json").write_text(json.dumps({
        "source": rel, "start_s": a, "dur_s": len(x) / 8000.0,
        "speaker_confidence": [s.get("speaker_confidence") for s in sents], "logprob": [s.get("logprob") for s in sents],
        "words": [[w["w"], None if w.get("start_s") is None else w["start_s"] - a,
                   None if w.get("end_s") is None else w["end_s"] - a] for w in words]}), encoding="utf-8")
    return True


def fe_words(path):
    out = []
    for tok in re.findall(r"<[^>]*>", path.read_text(encoding="utf-8", errors="replace")):
        body = tok[tok.find("[") + 1:tok.rfind("]")] if "[" in tok else ""
        n = sum("(p" in t for t in body.split())
        if n:
            out.append((tok[1:].split()[0], n))
    return out


def grid(stem, out, fe_dir):
    meta = json.loads((out / f"{stem}.words.json").read_text(encoding="utf-8"))
    fw = fe_words(fe_dir / f"{stem}.fe")
    ws = meta["words"]
    ivs = []
    sm = difflib.SequenceMatcher(None, [norm(w) for w, _ in fw], [norm(w[0]) for w in ws], autojunk=False)
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            for i, j in zip(range(i1, i2), range(j1, j2)):
                if ws[j][1] is not None and ws[j][2] is not None and ws[j][2] > ws[j][1]:
                    ivs.append((fw[i][0], ws[j][1], ws[j][2]))
            continue
        if i2 == i1 or j2 == j1:
            continue
        st = [w[1] for w in ws[j1:j2] if w[1] is not None]
        en = [w[2] for w in ws[j1:j2] if w[2] is not None]
        a = min(st) if st else next((w[2] for w in reversed(ws[:j1]) if w[2] is not None), None)
        b = max(en) if en else next((w[1] for w in ws[j2:] if w[1] is not None), None)
        if a is None or b is None or b - a < 0.05 * (i2 - i1):
            continue
        n = np.array([fw[i][1] for i in range(i1, i2)], float)
        edges = a + (b - a) * np.r_[0.0, np.cumsum(n) / n.sum()]
        ivs += [(fw[i][0], float(edges[k]), float(edges[k + 1])) for k, i in enumerate(range(i1, i2))]
    ivs = [iv for k, iv in enumerate(ivs) if k == 0 or iv[1] >= ivs[k - 1][1]]
    rows, t = [], 0.0
    for w, a, b in ivs:
        a = max(a, t)
        if b <= a:
            continue
        if a > t:
            rows.append(("", t, a))
        rows.append((w, a, b))
        t = b
    end = max(meta["dur_s"], t)
    if end > t:
        rows.append(("", t, end))
    L = ['File type = "ooTextFile"', 'Object class = "TextGrid"', "", "xmin = 0", f"xmax = {end:.4f}", "tiers? <exists>",
         "size = 1", "item []:", "    item [1]:", '        class = "IntervalTier"', '        name = "words"', "        xmin = 0",
         f"        xmax = {end:.4f}", f"        intervals: size = {len(rows)}"]
    for k, (w, a, b) in enumerate(rows, 1):
        L += [f"        intervals [{k}]:", f"            xmin = {a:.4f}", f"            xmax = {b:.4f}", f'            text = "{w}"']
    (out / f"{stem}.TextGrid").write_text("\n".join(L) + "\n", encoding="utf-8")
    return len(ivs), len(fw)


def main():
    mode = sys.argv[1]
    if mode == "cut":
        speaker, out = sys.argv[2], Path(sys.argv[3])
        out.mkdir(parents=True, exist_ok=True)
        jobs = [(stem, rel, sents, out) for stem, rel, sents in turns(speaker, float(arg("--secs", 30)))]
        total = sum(s["end_s"] - s["start_s"] for j in jobs for s in j[2])
        print(f"{speaker}: {len(jobs)} clips, {total / 3600:.2f} h in {len({j[1] for j in jobs})} recordings", flush=True)
        mx = int(arg("--max", 0))
        if mx and len(jobs) > mx:
            jobs = [jobs[int(i * len(jobs) / mx)] for i in range(mx)]
        with ThreadPoolExecutor(12) as ex:
            ok = sum(ex.map(cut, jobs))
        print(f"{ok} of {len(jobs)} clips cut to {out}")
    elif mode == "grids":
        out, fe_dir = Path(sys.argv[2]), Path(sys.argv[3])
        got = tot = n = 0
        for p in sorted(out.glob("*.words.json")):
            stem = p.name[:-len(".words.json")]
            if (fe_dir / f"{stem}.fe").exists():
                a, b = grid(stem, out, fe_dir)
                got += a
                tot += b
                n += 1
        print(f"{n} TextGrids written; {got} of {tot} front-end words have a time ({100 * got / max(tot, 1):.1f}%)")


if __name__ == "__main__":
    main()
