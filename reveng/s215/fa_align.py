"""Forced alignment of a clip against the words the front end says it speaks (torchaudio MMS_FA, speechify venv).
The text is known, so nothing is recognised: each front-end word (numbers already spelled out, "five o five") gets
a start and an end from the acoustic model, letter by letter.
  python fa_align.py setup                                  download the model, print where it is cached
  python fa_align.py one CLIPS_DIR FE_DIR STEM              one clip: front-end words with the aligner's times next to
                                                            the transcript-derived TextGrid's
  python fa_align.py grids CLIPS_DIR FE_DIR OUT_DIR [--max N]   OUT_DIR/<stem>.TextGrid (words tier) + links to the
                                                            clip's wav / txt / words.json, for the decoders"""
import re
import sys
from pathlib import Path

import numpy as np
import soundfile as sf
import torch
import torchaudio

DEV = "cuda" if torch.cuda.is_available() else "cpu"
_B = {}


def bundle():
    if not _B:
        b = torchaudio.pipelines.MMS_FA
        _B.update(model=b.get_model().to(DEV).eval(), tok=b.get_tokenizer(), ali=b.get_aligner(), sr=b.sample_rate)
    return _B


def fe_words(path):
    return [tok[1:].split()[0] for tok in re.findall(r"<[^>]*>", path.read_text(encoding="utf-8", errors="replace")) if "(p" in tok]


def align(wav, words):
    """-> [(word, start s, end s, score)] for the words that have letters"""
    b = bundle()
    x, sr = sf.read(str(wav), dtype="float32")
    x = torch.tensor(x if x.ndim == 1 else x.mean(axis=1))[None]
    x = torchaudio.functional.resample(x, sr, b["sr"]).to(DEV)
    norm = [re.sub(r"[^a-z']", "", w.lower()) for w in words]
    keep = [i for i, w in enumerate(norm) if w]
    with torch.inference_mode():
        em, _ = b["model"](x)
        spans = b["ali"](em[0], b["tok"]([norm[i] for i in keep]))
    ratio = x.shape[1] / em.shape[1] / b["sr"]
    return [(words[i], sp[0].start * ratio, sp[-1].end * ratio, float(np.mean([s.score for s in sp]))) for i, sp in zip(keep, spans)]


def write_grid(path, ivs, dur):
    rows, t = [], 0.0
    for w, a, b_, _ in ivs:
        a = max(a, t)
        if b_ <= a:
            continue
        if a > t:
            rows.append(("", t, a))
        rows.append((w, a, b_))
        t = b_
    end = max(dur, t)
    if end > t:
        rows.append(("", t, end))
    L = ['File type = "ooTextFile"', 'Object class = "TextGrid"', "", "xmin = 0", f"xmax = {end:.4f}", "tiers? <exists>",
         "size = 1", "item []:", "    item [1]:", '        class = "IntervalTier"', '        name = "words"', "        xmin = 0",
         f"        xmax = {end:.4f}", f"        intervals: size = {len(rows)}"]
    for k, (w, a, b_) in enumerate(rows, 1):
        L += [f"        intervals [{k}]:", f"            xmin = {a:.4f}", f"            xmax = {b_:.4f}", f'            text = "{w}"']
    path.write_text("\n".join(L) + "\n", encoding="utf-8")


def main():
    mode = sys.argv[1]
    if mode == "setup":
        bundle()
        print(f"MMS_FA ready on {DEV}; cache: {torch.hub.get_dir()}")
    elif mode == "one":
        clips, fe, stem = Path(sys.argv[2]), Path(sys.argv[3]), sys.argv[4]
        iv = align(clips / f"{stem}.wav", fe_words(fe / f"{stem}.fe"))
        old = re.findall(r'xmin = ([\d.]+)\s+xmax = ([\d.]+)\s+text = "([^"]+)"', (clips / f"{stem}.TextGrid").read_text())
        od = [(w, float(a)) for a, _, w in old]
        d = [a - o[1] for (w, a, _, _), o in zip(iv, od) if w == o[0]] if len(iv) == len(od) else []
        for (w, a, b_, s), o in list(zip(iv, od))[:14]:
            print(f"   {w:12s} aligner {a:6.2f}-{b_:6.2f} s  (score {s:.2f})   transcript-derived start {o[1]:6.2f} ({o[0]})")
        if d:
            print(f"{len(d)} words: aligner start minus transcript-derived start, ms: median {1000 * np.median(d):+.0f}, middle half {1000 * np.percentile(d, 25):+.0f} to {1000 * np.percentile(d, 75):+.0f}")
    elif mode == "grids":
        clips, fe, out = Path(sys.argv[2]), Path(sys.argv[3]), Path(sys.argv[4])
        out.mkdir(parents=True, exist_ok=True)
        stems = sorted(p.stem for p in fe.glob("*.fe") if (clips / f"{p.stem}.wav").exists())
        mx = int(sys.argv[sys.argv.index("--max") + 1]) if "--max" in sys.argv else 0
        if mx and len(stems) > mx:
            stems = [stems[int(i * len(stems) / mx)] for i in range(mx)]
        ok = 0
        for stem in stems:
            try:
                iv = align(clips / f"{stem}.wav", fe_words(fe / f"{stem}.fe"))
            except Exception as e:  # noqa: BLE001
                print(f"skip {stem}: {type(e).__name__} {e}")
                continue
            write_grid(out / f"{stem}.TextGrid", iv, sf.info(str(clips / f"{stem}.wav")).duration)
            for ext in (".wav", ".txt", ".words.json"):
                f = clips / f"{stem}{ext}"
                if f.exists() and not (out / f.name).exists():
                    (out / f.name).symlink_to(f)
            ok += 1
        print(f"{ok} of {len(stems)} clips aligned -> {out}")


if __name__ == "__main__":
    main()
