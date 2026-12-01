"""Copy (D: -> C:, so no hard links) the TRAIN half (even stems of donna_units.json) of the Donna Wayback corpus, with every sidecar, into
OUT for a trees-only build; prints the WAV sample rates found.
  python donna_train_dir.py OUT"""
import json
import shutil
import sys
from collections import Counter
from pathlib import Path

import soundfile as sf

sys.path.insert(0, str(Path(__file__).resolve().parent))
from n6_agree import DONNA, ROWS  # noqa: E402


def main():
    out = Path(sys.argv[1])
    out.mkdir(parents=True, exist_ok=True)
    stems = sorted({r["stem"] for r in json.loads(ROWS.read_text())})
    train = stems[0::2]
    rates = Counter()
    n = 0
    for s in train:
        if not (DONNA / f"{s}.TextGrid").exists():
            continue
        for p in DONNA.glob(f"{s}.*"):
            if p.suffix == ".mp3":
                continue
            dst = out / p.name
            if not dst.exists():
                shutil.copy2(p, dst)
        rates[sf.info(str(DONNA / f"{s}.wav")).samplerate] += 1
        n += 1
    print(f"{n} train stems -> {out}; sample rates {dict(rates)}")


if __name__ == "__main__":
    main()
