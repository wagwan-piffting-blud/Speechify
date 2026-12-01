"""Set a voice's name (tts.voiceCfg.name) in its VCF, in place, keeping a backup. Nothing else in the file changes.
A VCF value is one whitespace-free token, so a space is written as "_": the catalog tools (stage_voices.py
display_name, pack_voices.py) show "_" as a space, as they do for CRS_Mara.
  python vcf_rename.py VOICE.vcf "Tom - NOAA" BACKUP_DIR"""
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "en-US" / "crsmara" / "build_tools"))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "spfy" / "wasm" / "tools"))
from stage_voices import display_name, vcf_params   # noqa: E402
from vcf_variant import decrypt, read_params, write_variant   # noqa: E402


def main():
    vcf, name, bak = Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3])
    token = "_".join(name.split())
    before = read_params(vcf)
    raw = vcf.read_bytes()
    bak.mkdir(parents=True, exist_ok=True)
    if (bak / vcf.name).exists():
        raise SystemExit(f"{bak / vcf.name} exists; not overwriting a backup")
    shutil.copy2(vcf, bak / vcf.name)
    tmp = vcf.with_suffix(".vcf.new")
    write_variant(vcf, tmp, {"name": token})
    after = read_params(tmp)
    changed = {k for k in set(before) | set(after) if before.get(k) != after.get(k)}
    if changed != {"name"}:
        tmp.unlink()
        raise SystemExit(f"more than the name would change: {sorted(changed)}")
    old_xml, new_xml = decrypt(raw).decode("latin1"), decrypt(tmp.read_bytes()).decode("latin1")
    if old_xml.replace(f" {before['name']} ", f" {token} ", 1) != new_xml:
        tmp.unlink()
        raise SystemExit("the rewritten file differs outside the name value")
    tmp.replace(vcf)
    print(f"{vcf}: name {before['name']!r} -> {token!r}; shown as {display_name(vcf_params(vcf), vcf.stem)!r}; "
          f"{len(raw)} -> {vcf.stat().st_size} bytes; backup {bak / vcf.name}")


if __name__ == "__main__":
    main()
