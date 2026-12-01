"""16 kHz corpus for spfy_vb_build from an AT&T 1.4 voice's rec14 recordings: kept when the Whisper phone distance to
the text is at most --max-dist and the recording is not in a --drop set; text = a Parakeet TDT 0.6b v2 transcript
(onnx-asr; both transcripts kept in transcripts.json, Whisper used where Parakeet returns nothing), then the
voicebuild sidecars (.fe via vb_fecap, .lab = the FE's realised words, .sp via vb_spcap, .f0 via vb_f0).
  python mk_corpus14.py OUT_DIR [--voice mike] [--prefix mike_] [--drop spell] [--max-dist 0.2] [--f0 50,300]
                        [--step copy|tx|fe|lab|sp|f0|all]"""
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

REC14 = Path("/home/wags/Documents/ATTTomMara/voices/rec14")
VB = Path("/home/wags/Documents/Speechify/reveng/spfy4/tools/voicebuild")
PY = "/home/wags/.venvs/speechify/bin/python"


def arg(name, default):
    return type(default)(sys.argv[sys.argv.index(name) + 1]) if name in sys.argv else default


def run(args):
    print(">", " ".join(str(a) for a in args), flush=True)
    subprocess.run([PY] + [str(a) for a in args], check=True, cwd=str(VB))


def main():
    out = Path(sys.argv[1])
    voice, prefix = arg("--voice", "mike"), arg("--prefix", "mike_")
    drop = tuple(s for s in arg("--drop", "spell").split(",") if s)
    step = arg("--step", "all")
    out.mkdir(parents=True, exist_ok=True)
    if step in ("copy", "all"):
        qa = json.loads((REC14 / f"{voice}_asr_qa.json").read_text(encoding="utf-8"))
        keep = [r for r in qa if re.sub(r"_[^_]*$", "", r["name"]) not in drop
                and r.get("phone_dist", 1) <= arg("--max-dist", 0.2)
                and (REC14 / voice / f"{r['name']}.wav").exists()]
        for r in keep:
            stem = f"{prefix}{r['name']}"
            shutil.copy2(REC14 / voice / f"{r['name']}.wav", out / f"{stem}.wav")
            (out / f"{stem}.txt").write_text(r["text"].strip(), encoding="utf-8")
        print(f"copied {len(keep)} of {len(qa)} recordings (dropped sets: {', '.join(drop) or 'none'})")
    if step in ("tx", "all"):
        import onnx_asr
        import soundfile as sf
        asr = onnx_asr.load_model("nemo-parakeet-tdt-0.6b-v2")
        tj = out / "transcripts.json"
        old = json.loads(tj.read_text(encoding="utf-8")) if tj.exists() else {}
        res = {}
        wavs = sorted(out.glob(f"{prefix}*.wav"))
        for k, w in enumerate(wavs):
            x, sr = sf.read(str(w), dtype="float32")
            whisper = old[w.stem]["whisper"] if w.stem in old else w.with_suffix(".txt").read_text(
                encoding="utf-8").strip()
            res[w.stem] = {"parakeet": asr.recognize(x, sample_rate=sr).strip(), "whisper": whisper}
            if k % 200 == 0:
                print(f"  {k}/{len(wavs)}", flush=True)
        tj.write_text(json.dumps(res, indent=1), encoding="utf-8")
        for s, r in res.items():
            (out / f"{s}.txt").write_text(r["parakeet"] or r["whisper"], encoding="utf-8")
        print(f"{len(res)} transcripts ({sum(1 for r in res.values() if not r['parakeet'])} Whisper fallbacks)")
    if step in ("fe", "all"):
        run(["vb_fecap.py", "--voice", "jill", "--dir", out, "--texts-dir", out, "--workers", 20])
    if step in ("lab", "all"):
        sys.path.insert(0, str(VB))
        import vb_fe
        n = 0
        for fe in sorted(out.glob("*.fe")):
            fe.with_suffix(".lab").write_text(" ".join(vb_fe.parse_words(fe.read_text(encoding="utf-8"))),
                                              encoding="utf-8")
            n += 1
        print(f"wrote {n} .lab")
    if step in ("sp", "all"):
        run(["vb_spcap.py", "--voice", "jill", "--dir", out, "--texts-dir", out, "--workers", 20])
    if step in ("f0", "all"):
        lo, hi = arg("--f0", "50,300").split(",")
        run(["vb_f0.py", "--dir", out, "--f0-min", lo, "--f0-max", hi, "--workers", 20])


if __name__ == "__main__":
    main()
