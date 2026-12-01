"""Render a Tom ground-truth corpus: WAV + realized halfphone .plan per item.

Sentences come from the CRS wayback Tom transcripts and the oracle corpus.
Each render runs spfy_synth --no-s2m (byte-identical to the vendor engine at
default rate) with SPFY_UID_DUMP; every emitted slot's output position plus
its uid's phone label from the VIN index gives the realized plan.

Split: items are assigned to tune/heldout by a hash of the text, so the
held-out set is fixed regardless of how many items get rendered.
"""
import hashlib
import json
import os
import random
import re
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import soundfile as sf
from tqdm import tqdm

from rfx_paths import REPO, SYNTH, WORK  # noqa: E402

INDEX = WORK / "tom_index.tsv"
WAYBACK = Path(r"/mnt/d/__crs/wayback_by_speaker/tom")
ORACLE = REPO / "spfy" / "test" / "oracle" / "corpus.jsonl"
OUT = WORK / "corpus"
N_WAYBACK = 400
PLOSIVE_FIRST = set("pdgbtkcj")


def is_plosive(ph):
    return ph[0] in PLOSIVE_FIRST and not ph.startswith(("pau", "dh", "th"))


def load_index():
    lab = {}
    with INDEX.open() as f:
        for line in f:
            if line.startswith("#"):
                continue
            p = line.split("\t")
            lab[int(p[0])] = p[4]
    return lab


def sentences():
    out = []
    for line in ORACLE.read_text(encoding="utf-8").splitlines():
        r = json.loads(line)
        if r.get("mode") == "text" and len(r["text"]) >= 12:
            out.append(r["text"])
    rng = random.Random(1234)
    pool = []
    for p in sorted(WAYBACK.glob("*.txt")):
        if p.name == "GAPS.txt":
            continue
        t = p.read_text(encoding="utf-8", errors="replace")
        t = re.sub(r"\s+", " ", t).strip()
        for s in re.split(r"(?<=[.!?])\s+", t):
            if 40 <= len(s) <= 220 and not re.search(r"[<>\\{}|]", s):
                pool.append(s)
    pool = sorted(set(pool))
    rng.shuffle(pool)
    out.extend(pool[:N_WAYBACK])
    return out


def split_of(text):
    h = int(hashlib.md5(text.encode()).hexdigest()[:8], 16)
    return "heldout" if h % 4 == 0 else "tune"


def render(item, labels):
    i, text = item
    sid = f"s{i:04d}"
    wav = OUT / f"{sid}.wav"
    uid = OUT / f"{sid}.uid.jsonl"
    plan = OUT / f"{sid}.plan"
    if plan.exists() and wav.exists():
        return sid, "cached"
    env = {k: v for k, v in os.environ.items() if not k.startswith("SPFY_")}
    env["SPFY_UID_DUMP"] = str(uid)
    r = subprocess.run([SYNTH, "-s", "--no-s2m", "tom", text, str(wav)],
                       capture_output=True, text=True, env=env)
    if r.returncode != 0:
        return sid, f"synth rc={r.returncode}"
    total = sf.info(str(wav)).frames
    emits = {}
    for line in uid.read_text().splitlines():
        rec = json.loads(line)
        if rec.get("t") == "emit":
            emits[(rec["phrase"], rec["slot"])] = (rec["out"], rec["uid"])
    rows = [emits[k] for k in sorted(emits)]
    with plan.open("w") as f:
        for j, (o, u) in enumerate(rows):
            e = rows[j + 1][0] if j + 1 < len(rows) else total
            ph = labels.get(u, "pau")
            if e > o:
                f.write(f"{o} {e} {1 if is_plosive(ph) else 0} {ph}\n")
    (OUT / f"{sid}.txt").write_text(text, encoding="utf-8")
    return sid, "ok"


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    labels = load_index()
    items = list(enumerate(sentences()))
    meta = {f"s{i:04d}": {"text": t, "split": split_of(t)} for i, t in items}
    (OUT / "meta.json").write_text(json.dumps(meta, indent=1), encoding="utf-8")
    bad = []
    with ThreadPoolExecutor(max_workers=22) as ex:
        futs = [ex.submit(render, it, labels) for it in items]
        for fu in tqdm(futs, desc="render"):
            sid, st = fu.result()
            if st not in ("ok", "cached"):
                bad.append((sid, st))
    n_held = sum(1 for m in meta.values() if m["split"] == "heldout")
    print(f"{len(items)} items ({n_held} held-out), {len(bad)} failed")
    for b in bad[:10]:
        print("  ", b)


if __name__ == "__main__":
    main()
