"""Run-labeller labels (labels_final.py output) as clip-label files the trainers read through --extra (tom_chain.py,
target_probe.py): the Wayback decode's layout, {"n_phones", "positions": [{p, h, unit, conf, chunk}]}. conf 5 =
confirmed run, 4 = corrected, 0 with unit -1 = no label (kept so stretches stay in one piece).
Clips whose labelled share is under --min-share (another speaker, unusable audio) are left out.
--kinds corrected      write only those labels (the clip must still pass --min-share on all its labels)
--breaks-ok            drop the labels of every phrase whose breaks the audio does not bear out: the transcript has a
                       break where the audio has no pause, or the audio pauses where the transcript has none, or a
                       comma-like break against a sentence-long silence (and the reverse). Such a phrase has the wrong
                       position features, so its labels would teach false rules (break_check.py).
  MTCUF_DATA=VOICE/mtcuf_data MTCUF_WAYBACK=CLIPS_DIR python labels_dense.py LABELS_DIR FE_DIR OUT_DIR [--min-share 0.05]
        [--kinds ...] [--breaks-ok]"""
import json
import os
import re
import sys
from pathlib import Path

from break_check import fe_seq, grid
from run_verify import arg, expected_starts
from tom_choice import fe_struct

CONF = {"confirmed": 5.0, "corrected": 4.0, "pooled": 4.5, "gap": 4.5, "vote": 4.5}
GAP, LONG, SHORT = 0.15, 0.42, 0.30


def bad_slots(stem, fe_dir, clips):
    """half-phones of phrases with a break the audio contradicts; None when the words do not line up"""
    fw, ws = fe_seq(fe_dir / f"{stem}.fe"), grid(clips / f"{stem}.TextGrid")
    if len(fw) != len(ws) or any(not re.sub(r"[^a-z']", "", x[0].lower()) for x in fw):
        return None
    phrase, k = [], 0
    for i, (_, _, pau) in enumerate(fw):
        k += i > 0 and pau >= 50
        phrase.append(k)
    bad = set()
    for i in range(1, len(fw)):
        pau, gap = fw[i][2], ws[i][1] - ws[i - 1][2]
        if (pau >= 50) != (gap >= GAP) or (50 <= pau < 300 and gap >= LONG) or (pau >= 300 and gap < SHORT):
            bad.update((phrase[i - 1], phrase[i]))
    out, p0 = set(), 0
    for i, (_, n, _) in enumerate(fw):
        if phrase[i] in bad:
            out.update(range(2 * p0, 2 * (p0 + n)))
        p0 += n
    return out


def main():
    lab_dir, fe_dir, out = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
    out.mkdir(parents=True, exist_ok=True)
    mn = float(arg("--min-share", 0.05))
    kinds = set(arg("--kinds", "confirmed,corrected,pooled,gap,vote").split(","))
    strict = "--breaks-ok" in sys.argv
    clips = Path(os.environ["MTCUF_WAYBACK"])
    n_clips = n_lab = n_all = skipped = dropped = 0
    for p in sorted(lab_dir.glob("*.json")):
        d = json.loads(p.read_text())
        if len(d["labels"]) < mn * max(d["n_slots"], 1) or not d["labels"]:
            skipped += 1
            continue
        try:
            n_ph = len(fe_struct(fe_dir / f"{p.stem}.fe"))
            exp = expected_starts(p.stem, fe_dir)
            bad = bad_slots(p.stem, fe_dir, clips) if strict else set()
        except (OSError, ValueError):
            skipped += 1
            continue
        if 2 * n_ph != d["n_slots"] or bad is None:
            skipped += 1
            continue
        pos = []
        for s in range(2 * n_ph):
            if s not in exp:
                continue
            u = d["labels"].get(str(s), -1) if d["kind"].get(str(s), "") in kinds else -1
            if u >= 0 and s in bad:
                u = -1
                dropped += 1
            pos.append({"p": s // 2, "h": s % 2, "unit": int(u), "conf": CONF.get(d["kind"].get(str(s), ""), 0.0) if u >= 0 else 0.0, "chunk": int(exp[s][1])})
        if not any(q["unit"] >= 0 for q in pos):
            skipped += 1
            continue
        (out / p.name).write_text(json.dumps({"stem": p.stem, "n_phones": n_ph, "positions": pos}))
        n_clips += 1
        n_lab += sum(q["unit"] >= 0 for q in pos)
        n_all += len(pos)
    print(f"{n_clips} clips written to {out} ({skipped} left out): {n_lab} labelled half-phones of {n_all} ({100 * n_lab / max(n_all, 1):.1f}%)"
          + (f"; {dropped} labels dropped in phrases whose breaks the audio contradicts" if strict else ""))


if __name__ == "__main__":
    main()
