"""Do a built voice's UNIT labels say what the front end says for the same recording?  Per recording: the VIN's phone
sequence (first-half units in order, pauses dropped) against the FE phones in CORPUS/<name>.fe, aligned with difflib.
Also the share of units whose stored context bytes (phone_ctx: -2, -1, +1, +2 phone) match the FE's neighbours.
  python vin_vs_fe.py VOICE_DIR CORPUS_DIR"""
import difflib
import re
import sys
from collections import Counter
from pathlib import Path

import numpy as np

sys.path.insert(0, "/home/wags/Documents/Speechify/spfy/tools")
from gen_pitchmarks_real import load_vin_plain, parse_feat_filenames, vin_chunks  # noqa: E402

from offer_probe import phone_names  # noqa: E402
from rank_fit import Voice  # noqa: E402

vd, corpus = Path(sys.argv[1]), Path(sys.argv[2])
vo = Voice(vd)
names = phone_names(vd)
vbuf = load_vin_plain(next(vd.glob("*.vin")))
files = parse_feat_filenames(vbuf, *vin_chunks(vbuf)["feat"])
order = np.lexsort((np.arange(vo.n), vo.file_idx))
n_tot = same = recs = exact = 0
sub, only_fe, only_vin = Counter(), Counter(), Counter()
start = 0
fidx = vo.file_idx[order]
bounds = np.flatnonzero(np.r_[True, fidx[1:] != fidx[:-1], True])
for a, b in zip(bounds[:-1], bounds[1:]):
    u = order[a:b]
    fi = int(vo.file_idx[u[0]])
    if fi >= len(files):
        continue
    fe = corpus / f"{files[fi]}.fe"
    if not fe.exists():
        continue
    raw = fe.read_text(encoding="utf-8", errors="replace").split("\n")[0]
    f = [p for w in re.findall(r"<[^>]*?\[(.*?)\] >", raw) for p in re.findall(r"([a-z]+)\(p", w)]
    v = [names.get(int(vo.phone_center[x]), "?") for x in u if x % 2 == 0]
    v = [p for p in v if p not in ("pau", "xx")]
    recs += 1
    exact += f == v
    n_tot += len(v)
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, f, v, autojunk=False).get_opcodes():
        if tag == "equal":
            same += i2 - i1
        elif tag == "replace" and i2 - i1 == j2 - j1:
            for x, y in zip(f[i1:i2], v[j1:j2]):
                sub[(x, y)] += 1
        else:
            only_fe.update(f[i1:i2])
            only_vin.update(v[j1:j2])
print(f"{recs} recordings with a .fe; identical phone strings {exact / max(recs, 1):.1%}; unit labels that agree with "
      f"the FE {same / max(n_tot, 1):.1%} of {n_tot}")
print("FE says -> unit label:", ", ".join(f"{x}->{y} {c}" for (x, y), c in sub.most_common(20)))
print("FE only:", ", ".join(f"{x} {c}" for x, c in only_fe.most_common(12)))
print("units only:", ", ".join(f"{x} {c}" for x, c in only_vin.most_common(12)))
