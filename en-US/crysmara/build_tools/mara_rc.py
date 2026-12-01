"""Self-contained native Mara release candidate: OUT/<stem>/ with the voice's VIN and both VDBs COPIED (not linked),
the VCF with MISSING_JOIN_COST set (attested key), <stem>.s2m pins, <stem>.s2x steers and .s2m-enable, so SAPI and
the CLI (SPFY_2_MODE=1) need no environment. Then renders the check texts both ways (RC with SPFY_2_MODE only vs
source voice with every table in env) and reports whether the WAVs are byte-identical.
  python mara_rc.py SRC_VOICE_DIR OUT_PARENT PINS.s2m STEER.s2x [--miss 1] [--texts FILE]"""
import filecmp
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, r"/home/wags/Documents/Speechify/reveng/spfy4/tools")
sys.path.insert(0, str(Path(__file__).resolve().parent))
from n6_agree import SYNTH, arg  # noqa: E402
from skin_page import SENTS  # noqa: E402
from vcf_variant import write_variant  # noqa: E402


def synth(vd, text, env, wav):
    base = {k: v for k, v in os.environ.items() if not k.startswith("SPFY_")}
    with tempfile.TemporaryDirectory() as td:
        tf = Path(td) / "t.txt"
        tf.write_text(text, encoding="utf-8")
        subprocess.run([SYNTH, "-s", "--no-update-check", "-f", str(tf), str(vd), str(wav), "--16k"],
                       capture_output=True, env={**base, **env}, check=True)


def main():
    src, parent, pins, steer = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3]), Path(sys.argv[4])
    stem = src.name
    out = parent / stem
    out.mkdir(parents=True, exist_ok=True)
    for ext in (".vin", "8.vdb", "16.vdb"):
        dst = out / f"{stem}{ext}"
        if dst.exists():
            dst.unlink()
        shutil.copy2(src / f"{stem}{ext}", dst)
    vcf = out / f"{stem}.vcf"
    if vcf.exists():
        vcf.unlink()
    miss = arg("--miss", "1")
    write_variant(str(src / f"{stem}.vcf"), str(vcf), {"MISSING_JOIN_COST": miss}, allow_add=True)
    shutil.copy2(pins, out / f"{stem}.s2m")
    shutil.copy2(steer, out / f"{stem}.s2x")
    (out / ".s2m-enable").write_text("", encoding="utf-8")
    texts = [t for _, t in SENTS if t]
    if arg("--texts"):
        texts += [t for t in Path(arg("--texts")).read_text(encoding="utf-8").splitlines() if t.strip()]
    same = 0
    with tempfile.TemporaryDirectory() as td:
        for i, t in enumerate(texts):
            a, b = Path(td) / f"rc{i}.wav", Path(td) / f"src{i}.wav"
            synth(out, t, {"SPFY_2_MODE": "1"}, a)
            synth(src, t, {"SPFY_2_MODE": "1", "SPFY_S2M_PINS": str(pins), "SPFY_S2M_STEER": str(steer),
                           "SPFY_MISSING_JOIN": miss}, b)
            same += filecmp.cmp(a, b, shallow=False)
    size = sum(p.stat().st_size for p in out.iterdir()) / 1e6
    print(f"{out}: {size:.0f} MB; RC vs env-configured source byte-identical on {same}/{len(texts)} texts")


if __name__ == "__main__":
    main()
