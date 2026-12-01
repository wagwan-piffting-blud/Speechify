"""Build the plugin test matrix: inputs + jobs JSON for nyq_run.py."""
import json
from pathlib import Path

import numpy as np
import soundfile as sf
from scipy.signal import butter, resample_poly, sosfilt

from rfx_paths import TESTER, WORK  # noqa: E402

CORPUS = WORK / "corpus"
OUT = WORK / "nyq" / "matrix"
OUT.mkdir(parents=True, exist_ok=True)


def main():
    meta = json.loads((CORPUS / "meta.json").read_text(encoding="utf-8"))
    held = [s for s in sorted(meta) if meta[s]["split"] == "heldout"]
    jobs = []
    for sid in held[:6]:
        src = CORPUS / f"{sid}.wav"
        for rate in (33, 50, 75, 150, 200, 300):
            o = OUT / f"{sid}_8k_rp{rate}.wav"
            jobs.append({"in": str(src), "out": str(o), "rate": rate, "guard": 0,
                         "plan": str(o.with_suffix(".plan")), "kind": "8k"})
    x, sr = sf.read(CORPUS / f"{held[0]}.wav", dtype="float64")
    for tsr, up, down in ((16000, 2, 1), (22050, 441, 160), (44100, 441, 80), (48000, 6, 1)):
        y = resample_poly(x, up, down)
        p = OUT / f"{held[0]}_{tsr}.wav"
        sf.write(p, y, tsr, subtype="FLOAT")
        for rate in (50, 200):
            o = OUT / f"{held[0]}_{tsr}_rp{rate}.wav"
            jobs.append({"in": str(p), "out": str(o), "rate": rate, "guard": 0,
                         "plan": str(o.with_suffix(".plan")), "kind": f"{tsr}"})
    y = resample_poly(x, 441, 80)
    st = np.stack([y, 0.6 * np.roll(y, 37)], axis=1)
    p = OUT / f"{held[0]}_44100_stereo.wav"
    sf.write(p, st, 44100, subtype="FLOAT")
    o = OUT / f"{held[0]}_44100_stereo_rp50.wav"
    jobs.append({"in": str(p), "out": str(o), "rate": 50, "guard": 0, "nch": 2,
                 "plan": str(o.with_suffix(".plan")), "kind": "stereo"})
    longx = np.concatenate([sf.read(CORPUS / f"{s}.wav", dtype="float64")[0] for s in held[:20]])
    longy = resample_poly(longx, 441, 80)
    p = OUT / "long_44100_stereo.wav"
    sf.write(p, np.stack([longy, longy], axis=1), 44100, subtype="FLOAT")
    o = OUT / "long_44100_stereo_rp50.wav"
    jobs.append({"in": str(p), "out": str(o), "rate": 50, "guard": 0, "nch": 2,
                 "plan": str(o.with_suffix(".plan")), "kind": "long"})
    print(f"long file: {len(longy) / 44100:.1f} s")
    # Source-voice presets (bass restore in the lag search and detector).
    hp = butter(2, 150.0, "high", fs=8000, output="sos")
    for sid in held[:3]:
        p = OUT / f"{sid}_8k_hp150.wav"
        sf.write(p, sosfilt(hp, sf.read(CORPUS / f"{sid}.wav", dtype="float64")[0]), 8000,
                 subtype="FLOAT")
        for rate in (50, 85):
            o = OUT / f"{sid}_8k_hp150_rp{rate}_src3.wav"
            jobs.append({"in": str(p), "out": str(o), "rate": rate, "guard": 0, "source": 3,
                         "cutoff": 150, "plan": str(o.with_suffix(".plan")), "kind": "src-other"})
    for p in sorted((WORK / "voices" / "realspeak").glob("*.wav"))[:3]:
        o = OUT / f"realspeak_{p.stem}_rp75_src1.wav"
        jobs.append({"in": str(p), "out": str(o), "rate": 75, "guard": 0, "source": 1,
                     "plan": str(o.with_suffix(".plan")), "kind": "src-realspeak"})
    p = OUT / f"{held[0]}_44100_stereo.wav"
    o = OUT / f"{held[0]}_44100_stereo_rp50_src2.wav"
    jobs.append({"in": str(p), "out": str(o), "rate": 50, "guard": 0, "nch": 2, "source": 2,
                 "plan": str(o.with_suffix(".plan")), "kind": "src-scansoft-stereo"})
    tester = TESTER
    for n, src in (("original", 0), ("highpassed", 3)):
        o = OUT / f"union_{n}_rp85_src{src}.wav"
        jobs.append({"in": str(tester / f"Tornado emergency for Union City Michigan ({n}).wav"),
                     "out": str(o), "rate": 85, "guard": 0, "source": src, "cutoff": 150,
                     "plan": str(o.with_suffix(".plan")), "kind": "tester"})
    (OUT / "jobs.json").write_text(json.dumps(jobs, indent=1))
    print(f"{len(jobs)} jobs -> {OUT / 'jobs.json'}")


if __name__ == "__main__":
    main()
