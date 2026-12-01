"""New corpus dir with the same audio (wav + .f0 hard-linked) and transcripts from a parakeet_tx.py JSON; the .fe/.lab/.sp
are left for mk_corpus16.py --step fe/lab/sp to regenerate from the new text.
  python retext_corpus.py SRC_CORPUS TX.json OUT_CORPUS"""
import json
import os
import sys
from pathlib import Path


def main():
    src, tx, out = Path(sys.argv[1]), json.loads(Path(sys.argv[2]).read_text(encoding="utf-8")), Path(sys.argv[3])
    out.mkdir(parents=True, exist_ok=True)
    n = 0
    for stem, r in tx.items():
        text = (r.get("parakeet") or "").strip() or r["whisper"]
        for ext in (".wav", ".f0"):
            dst = out / f"{stem}{ext}"
            if not dst.exists():
                os.link(src / f"{stem}{ext}", dst)
        (out / f"{stem}.txt").write_text(text, encoding="utf-8")
        n += 1
    print(f"{n} stems -> {out}")


if __name__ == "__main__":
    main()
