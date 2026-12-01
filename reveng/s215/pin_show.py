"""A pin entry as words: per front-end word of the entry, the pinned units (runs shown as a..b), their sounds in the
voice where they differ from the slot, and each run's pitch and length.
  S215_VD=VOICE python pin_show.py PINS_DIR ENTRY [ENTRY ...] [--words w1,w2]"""
import json
import re
import sys
from pathlib import Path

from ccos_cmp import load
from rank_fit import Voice
from tom_choice import VD


def main():
    pins = Path(sys.argv[1])
    rest = sys.argv[2:]
    only = rest[rest.index("--words") + 1].lower().split(",") if "--words" in rest else []
    entries = [x for k, x in enumerate(rest) if not x.startswith("--") and (k == 0 or rest[k - 1] != "--words")]
    vo = Voice(VD)
    labels, _ = load(next(VD.glob("*.vin")))
    for e in entries:
        f = next((pins / d / f"{e}.json" for d in ("dense", "test_dense") if (pins / d / f"{e}.json").exists()), None)
        print(f"== {e}: {' '.join((pins / 'txt' / f'{e}.txt').read_text().split())[:200]}")
        if f is None:
            print("   no labels")
            continue
        lab = {2 * q["p"] + q["h"]: q["unit"] for q in json.loads(f.read_text())["positions"] if q["unit"] >= 0}
        p0 = 0
        for tok in re.findall(r"<[^>]*>", (pins / "fe" / f"{e}.fe").read_text(encoding="utf-8", errors="replace")):
            ph = re.findall(r"([a-z]+)\(p", tok)
            w = re.sub(r"[^a-z0-9']", "", tok[1:].split()[0].lower())
            us = [lab.get(2 * (p0 + k) + h, -1) for k in range(len(ph)) for h in (0, 1)]
            p0 += len(ph)
            if only and w not in only:
                continue
            print(f"   {w}: {' '.join(ph)}")
            for h, u in enumerate(us):
                if u < 0:
                    print(f"      {ph[h // 2]:3s}{h % 2}    not pinned")
                    continue
                cut = h > 0 and u != us[h - 1] + 1
                own = labels[int(vo.phone_center[u])]
                print(f"      {ph[h // 2]:3s}{h % 2}  {'|' if cut else ' '} unit {u:6d} ({own:3s}){' OTHER SOUND' if own != ph[h // 2] else ''} length {int(vo.dur_like[u]):4d} pitch {int(vo.f0_start[u]):4d}")


if __name__ == "__main__":
    main()
