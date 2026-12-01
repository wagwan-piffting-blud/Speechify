"""Which units a native voice plays over a large NWS text corpus (the usage set that decides what is cut). Texts:
Donna cues from corpus.db minus the outlier scan's first 2,000 (held out for validation), every Tom cue, the Wayback
TRAIN clip texts (even stems; odd ones are the held-out score set), and number / time / wind sweeps. Uids come from
emit records (anchor runs included). Resumable; writes OUT.npz {uids, counts} and a growth curve.
--env K=V (repeatable) sets an SPFY_* variable for the renders, e.g. an engine-revert switch to reproduce an older run.
  python mara_usage.py VOICE_DIR OUT.npz [--tom-max N] [--workers 22] [--env K=V ...]"""
import json
import os
import random
import re
import sqlite3
import subprocess
import sys
import tempfile
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from n6_agree import DONNA, ROWS, SYNTH, arg  # noqa: E402
from n6_scan import DB, texts  # noqa: E402


def sweeps():
    out = []
    for n in range(0, 1001):
        out.append(f"Temperatures near {n}. Total {n} inches.")
    for h in range(1, 13):
        for mm in range(0, 60):
            out.append(f"At {h}:{mm:02d} PM, the storm was located near the city. Until {h}:{mm:02d} AM.")
    for a in range(0, 70, 5):
        for b in range(a + 5, a + 40, 5):
            out.append(f"Winds {a} to {b} mph with gusts to {b + 10} mph. Lows {a} to {b}.")
    return out


def corpus(tom_max):
    ts, _ = texts(10 ** 6)
    donna = ts[2000:]
    c = sqlite3.connect(DB, uri=True)
    tom = sorted({re.sub(r"\s+", " ", r[0]).strip() for r in
                  c.execute("select distinct text from cues where lower(speaker) like '%tom%'") if r[0]
                  and 20 <= len(r[0].strip()) <= 300})
    random.Random(3).shuffle(tom)
    stems = sorted({r["stem"] for r in json.loads(ROWS.read_text())})[0::2]
    way = [(DONNA / f"{s}.txt").read_text(encoding="utf-8", errors="replace") for s in stems]
    return donna + way + sweeps() + tom[:tom_max]


ENV = dict(e.split("=", 1) for i, e in enumerate(sys.argv) if i and sys.argv[i - 1] == "--env")


def used(vd, text):
    base = {k: v for k, v in os.environ.items() if not k.startswith("SPFY_")}
    base.update(ENV)
    with tempfile.TemporaryDirectory() as td:
        tf = Path(td) / "t.txt"
        tf.write_text(text, encoding="utf-8")
        dump = Path(td) / "d.ndjson"
        subprocess.run([SYNTH, "-s", "--no-update-check", "-f", str(tf), str(vd), str(Path(td) / "o.wav"), "--16k"],
                       capture_output=True, env={**base, "SPFY_2_MODE": "1", "SPFY_UID_DUMP": str(dump)})
        if not dump.exists():
            return []
        return [json.loads(ln)["uid"] for ln in dump.read_text().splitlines() if '"t":"emit"' in ln]


def main():
    vd, out = Path(sys.argv[1]), Path(sys.argv[2])
    ts = corpus(int(arg("--tom-max", "1000000")))
    print(f"{len(ts)} texts", flush=True)
    cnt, curve = Counter(), []
    with ThreadPoolExecutor(int(arg("--workers", "22"))) as ex:
        for k, us in enumerate(ex.map(lambda t: used(vd, t), ts, chunksize=8)):
            cnt.update(us)
            if (k + 1) % 5000 == 0 or k + 1 == len(ts):
                curve.append((k + 1, len(cnt)))
                print(f"  {k + 1}/{len(ts)} texts: {len(cnt)} distinct units", flush=True)
                u = np.array(sorted(cnt))
                np.savez(out, uids=u, counts=np.array([cnt[x] for x in u]), curve=np.array(curve))


if __name__ == "__main__":
    main()
