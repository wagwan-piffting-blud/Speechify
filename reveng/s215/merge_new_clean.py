"""One label file for a clip decoded twice (plain decode at a fixed speed, and the frame tracker): the plain decode's
confident labels, plus the frame tracker's where the plain decode is unsure and the tracker's confidence is MIN+.
On the WXN99 Tom clip, against the archive vote: tracker-only labels at confidence 2+ agree 90% (1-2: 75%); where
both are confident they agree with each other at 98%.
  python merge_new_clean.py PLAIN.json FRAME.json OUT.json [--min 2.0]"""
import json
import sys
from pathlib import Path


def main():
    plain, frame, out = (Path(x) for x in sys.argv[1:4])
    mn = float(sys.argv[sys.argv.index("--min") + 1]) if "--min" in sys.argv else 2.0
    d = json.loads(plain.read_text())
    fr = {(q["p"], q["h"]): q for q in json.loads(frame.read_text())["positions"]}
    kept = added = 0
    for q in d["positions"]:
        if q["unit"] >= 0 and q["conf"] >= 1.0:
            kept += 1
            continue
        f = fr.get((q["p"], q["h"]))
        if f and f["unit"] >= 0 and f["conf"] >= mn:
            q["unit"], q["conf"], q["from_frame"] = f["unit"], 1.0, True
            added += 1
    out.write_text(json.dumps(d))
    print(f"{out}: {kept} labels from the plain decode + {added} from the frame tracker (confidence {mn}+) = {kept + added} of {len(d['positions'])} half-phones")


if __name__ == "__main__":
    main()
