#!/usr/bin/env python3
"""
Corpus quality triage — stage 2 of 3 (CREPE pass).

Runs torchcrepe over the cue segment WAVs exported by triage_scan.py and
writes crepe_voiced_frac / crepe_f0_med_hz back into cue_quality, plus a
<cue_id>.crepe.npy track next to each segment for stage-3 tracker-agreement
scoring. RUN UNDER THE ASR VENV (torch + torchcrepe; pyworld lives in the
other venv — the two share only the DB and the segment files):

    /home/wags/.venvs/speechify/bin/python triage_crepe.py --device cuda
    ... triage_crepe.py --model tiny            # CPU fallback (thresholds in
                                                # stage 3 are anchored on FULL)

Restartable: only processes rows WHERE crepe_done=0.
"""
import argparse
import sqlite3
import sys
from pathlib import Path

import numpy as np
import soundfile as sf
import torch
import torchcrepe
from tqdm import tqdm

sys.path.insert(0, str(Path(__file__).resolve().parent))
import config

FMIN = 70.0
FMAX = 340.0            # Tom + margin; fallback non-Tom cues get FMAX_WIDE
FMAX_WIDE = 400.0
PERIODICITY = 0.5
ACT_REL = 0.10          # active frame = rms > 0.10 * peak (matches stage 1)
HOP_MS = 10


def rms_env(x, sr, frame_ms=20, hop_ms=HOP_MS):
    fl = max(1, int(sr * frame_ms / 1000))
    hop = max(1, int(sr * hop_ms / 1000))
    n = 1 + max(0, (len(x) - fl) // hop)
    out = np.empty(n)
    for i in range(n):
        seg = x[i * hop: i * hop + fl]
        out[i] = np.sqrt((seg ** 2).mean()) if len(seg) else 0.0
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--device", default="cuda" if torch.cuda.is_available()
                    else "cpu")
    ap.add_argument("--model", default="full", choices=("full", "tiny"))
    ap.add_argument("--batch", type=int, default=2048)
    ap.add_argument("--limit", type=int, default=0)
    args = ap.parse_args()

    con = sqlite3.connect(config.DB_PATH)
    rows = con.execute(
        "SELECT cue_id, seg_path, speaker FROM cue_quality "
        "WHERE crepe_done=0 AND seg_path IS NOT NULL").fetchall()
    if args.limit:
        rows = rows[:args.limit]
    print(f"CREPE ({args.model}, {args.device}) over {len(rows)} segments")

    done = 0
    for cue_id, seg_path, speaker in tqdm(rows, desc="crepe"):
        try:
            x, sr = sf.read(seg_path, dtype="float32")
            if x.ndim > 1:
                x = x.mean(1)
            hop = int(sr * HOP_MS / 1000)
            fmax = FMAX if speaker == config.TARGET_SPEAKER else FMAX_WIDE
            xt = torch.tensor(x, dtype=torch.float32)[None]
            f0, pd = torchcrepe.predict(
                xt, sr, hop_length=hop, fmin=FMIN, fmax=fmax,
                model=args.model, return_periodicity=True,
                batch_size=args.batch, device=args.device)
            f0 = f0[0].cpu().numpy()
            pd = pd[0].cpu().numpy()
        except Exception as ex:
            con.execute("UPDATE cue_quality SET crepe_done=-1 WHERE cue_id=?",
                        (cue_id,))
            print(f"  FAIL cue {cue_id}: {type(ex).__name__}: {ex}")
            continue
        rms = rms_env(x, sr)
        L = min(len(f0), len(pd), len(rms))
        f0, pd, rms = f0[:L], pd[:L], rms[:L]
        act = rms > ACT_REL * (rms.max() or 1.0)
        voiced = pd > PERIODICITY
        vfrac = float(voiced[act].mean()) if act.sum() >= 10 else None
        med = float(np.median(f0[voiced])) if voiced.sum() >= 5 else None
        np.save(str(Path(seg_path).with_suffix("")) + ".crepe.npy",
                np.stack([f0, pd]))
        con.execute(
            "UPDATE cue_quality SET crepe_voiced_frac=?, crepe_f0_med_hz=?, "
            "crepe_done=1 WHERE cue_id=?", (vfrac, med, cue_id))
        done += 1
        if done % 200 == 0:
            con.commit()
    con.commit()
    n = con.execute("SELECT COUNT(*) FROM cue_quality WHERE crepe_done=1"
                    ).fetchone()[0]
    print(f"crepe_done=1 rows: {n}")
    con.close()


if __name__ == "__main__":
    main()
