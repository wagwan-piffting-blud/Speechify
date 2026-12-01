"""Build the Qwen3-TTS fine-tune manifest from the segmented donna corpus.

Two things happen here that matter more than the file format.

1. VIP RESPELLINGS ARE MAPPED BACK TO STANDARD ENGLISH.
   The transcripts come from the MFA word tier, which is the CRS operator's
   respelled text: "fifty wun", "the nine ay em", "washington dee cea". Those
   spellings are correct for the concatenative engine
   (feedback_txt_is_ground_truth_not_fe) but a neural model trained on them
   learns to say "one" only when the input reads "wun" -- and at inference
   nobody types "wun". Measured over the corpus: wun 467, ay em 125,
   pea em 115, dee cea 14, tue 7, plus two one-off typos. 731 of 38,666
   tokens, 1.9%. Every rewrite below was read in context first, not guessed.
   `ell em zee zero four three` is left alone: it is a spelled-out product ID
   and appears once.

2. ONE REFERENCE CLIP FOR THE WHOLE SET.
   Qwen's own guidance is that ref_audio should be identical across every
   sample for speaker stability. It is chosen, not grabbed: plain English,
   no respellings, 5-8 s, and closest to the speaker's median pitch, because
   a reference on an odd pitch drags the render with it
   (project_st2_pitch_follows_style_ref).

A held-out split is written too. Qwen's sft script takes no validation set,
so the holdout exists to render TEXT THE MODEL NEVER TRAINED ON -- the only
way to hear overfitting rather than recitation.
"""
import os
import re
import sys
import json
import random
import wave

BIGRAMS = [
    (("ay", "em"), "a.m."),
    (("pea", "em"), "p.m."),
    (("dee", "cea"), "d.c."),
    (("cleveland", "oh"), "cleveland ohio"),
]
UNIGRAMS = {
    "wun": "one",
    "tue": "tuesday",
    "fifteenthe": "fifteenth",
}
HOLDOUT = 40
SEED = 7


def normalize(text, counts):
    w = text.split()
    out, i = [], 0
    while i < len(w):
        hit = None
        for (a, b), rep in BIGRAMS:
            if w[i] == a and i + 1 < len(w) and w[i + 1] == b:
                hit = (rep, 2, f"{a} {b}")
                break
        if hit:
            out.append(hit[0])
            counts[hit[2]] = counts.get(hit[2], 0) + 1
            i += hit[1]
            continue
        if w[i] in UNIGRAMS:
            counts[w[i]] = counts.get(w[i], 0) + 1
            out.append(UNIGRAMS[w[i]])
        else:
            out.append(w[i])
        i += 1
    return " ".join(out)


def wav_dur(p):
    with wave.open(p, "rb") as f:
        return f.getnframes() / float(f.getframerate())


def pick_reference(rows, seg_dir):
    """Plain-English, 5-8 s, pitch closest to the speaker's median."""
    import numpy as np
    import soundfile as sf
    import librosa

    cands = [r for r in rows
             if 5.0 <= r["dur"] <= 8.0
             and not re.search(r"\d", r["text"])
             and 8 <= len(r["text"].split()) <= 20]
    cands = cands[:120]
    scored = []
    f0s = []
    for r in cands:
        x, sr = sf.read(r["audio"])
        if x.ndim > 1:
            x = x.mean(axis=1)
        f0, voiced, _ = librosa.pyin(x, fmin=80, fmax=350, sr=sr,
                                     frame_length=2048, hop_length=512)
        fin = f0[np.isfinite(f0)]
        if fin.size < 20:
            continue
        med = float(np.median(fin))
        f0s.append(med)
        scored.append((r, med, float(np.mean(voiced))))
    if not scored:
        return rows[0]
    spk = float(np.median(f0s))
    best = min(scored, key=lambda s: abs(12 * np.log2(s[1] / spk))
               + (1 - s[2]) * 3.0)
    print(f"speaker median F0 across candidates: {spk:.1f} Hz")
    print(f"reference chosen: {os.path.basename(best[0]['audio'])} "
          f"F0 {best[1]:.1f} Hz  voiced {best[2]:.2f}")
    print(f"  text: {best[0]['text']}")
    return best[0]


def main():
    src_jsonl, seg_dir, out_dir = sys.argv[1:4]
    os.makedirs(out_dir, exist_ok=True)

    rows, counts = [], {}
    for line in open(src_jsonl, encoding="utf-8"):
        o = json.loads(line)
        rows.append({"audio": o["audio_path"],
                     "text": normalize(o["text"], counts),
                     "dur": o["duration"]})

    total_tokens = sum(len(r["text"].split()) for r in rows)
    print(f"utterances : {len(rows)}")
    print(f"tokens     : {total_tokens}")
    print()
    print("respellings rewritten:")
    for k, v in sorted(counts.items(), key=lambda kv: -kv[1]):
        print(f"  {k:<16} -> {dict(BIGRAMS_S).get(k, UNIGRAMS.get(k, '?')):<16} {v:>5}")
    print(f"  {'TOTAL':<16}    {'':<16} {sum(counts.values()):>5}")

    ref = pick_reference(rows, seg_dir)
    ref_audio = ref["audio"]

    rng = random.Random(SEED)
    idx = list(range(len(rows)))
    rng.shuffle(idx)
    hold = set(idx[:HOLDOUT])

    train = [rows[i] for i in range(len(rows))
             if i not in hold and rows[i]["audio"] != ref_audio]
    heldout = [rows[i] for i in sorted(hold)]

    train_p = os.path.join(out_dir, "train_raw.jsonl")
    with open(train_p, "w", encoding="utf-8") as f:
        for r in train:
            f.write(json.dumps({"audio": r["audio"], "text": r["text"],
                                "ref_audio": ref_audio}) + "\n")

    hold_p = os.path.join(out_dir, "heldout.jsonl")
    with open(hold_p, "w", encoding="utf-8") as f:
        for r in heldout:
            f.write(json.dumps(r) + "\n")

    with open(os.path.join(out_dir, "reference.txt"), "w",
              encoding="utf-8") as f:
        f.write(ref_audio + "\n" + ref["text"] + "\n")

    hrs = sum(r["dur"] for r in train) / 3600
    print()
    print(f"train      : {len(train)} utts, {hrs:.2f} h -> {train_p}")
    print(f"heldout    : {len(heldout)} utts -> {hold_p}")
    print(f"ref_audio  : {ref_audio}")
    print()
    print("sample training lines:")
    for r in train[:3]:
        print(f"  {r['text']}")


BIGRAMS_S = [(" ".join(k), v) for k, v in BIGRAMS]

if __name__ == "__main__":
    main()
