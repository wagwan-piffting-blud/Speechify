"""16 kHz Crystal corpus for spfy_vb_build: rec14 cuts gated by ASR phone distance, Whisper text, then the
voicebuild sidecars (.fe via vb_fecap, .lab = the FE's realised words, .sp via vb_spcap, .f0 via vb_f0).
  python mk_corpus16.py OUT_DIR [--max-dist 0.2] [--step copy|fe|lab|sp|f0|all]"""
import json
import shutil
import subprocess
import sys
from pathlib import Path

REC14 = Path(r"/home/wags/Documents/ATTTomMara/voices/rec14")
VB = Path(r"/home/wags/Documents/Speechify/reveng/spfy4/tools/voicebuild")
PY = r"/home/wags/.venvs/speechify/bin/python"
NARROW = ("mrt1", "drt1", "num1", "spell1")
BAD = {"spell1_52.02"}


def arg(name, default):
    return type(default)(sys.argv[sys.argv.index(name) + 1]) if name in sys.argv else default


def run(args):
    print(">", " ".join(str(a) for a in args), flush=True)
    subprocess.run([PY] + [str(a) for a in args], check=True, cwd=str(VB))


def main():
    out = Path(sys.argv[1])
    step = arg("--step", "all")
    out.mkdir(parents=True, exist_ok=True)
    if step in ("copy", "all"):
        qa = json.loads((REC14 / "crystal_asr_qa.json").read_text(encoding="utf-8"))
        keep = [r for r in qa if r["name"] not in BAD and not r["name"].startswith(NARROW)
                and r.get("phone_dist", 1) <= arg("--max-dist", 0.2)
                and (REC14 / "crystal" / f"{r['name']}.wav").exists()]
        for r in keep:
            stem = f"crys_{r['name']}"
            shutil.copy2(REC14 / "crystal" / f"{r['name']}.wav", out / f"{stem}.wav")
            (out / f"{stem}.txt").write_text(r["text"].strip(), encoding="utf-8")
        print(f"copied {len(keep)} of {len(qa)} recordings")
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
        run(["vb_f0.py", "--dir", out, "--f0-min", 100, "--f0-max", 400, "--workers", 20])


if __name__ == "__main__":
    main()
