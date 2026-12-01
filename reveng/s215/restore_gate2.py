"""The wide version of restore_gate.sh: stock spfy, 8 kHz, a built voice against retail Tom on N distinct sentences
taken from the NOAA clip texts. Retail renders are cached. For each sentence that differs, prints the restored and
position-changed units the built voice played (from its trace), or says none were.
  python restore_gate2.py VOICE_DIR [--n 600] [--name tomnoaa]"""
import hashlib
import json
import os
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
from tqdm import tqdm

from tom_choice import arg

B = "/home/wags/ctmp/spfy_build_linux32/src/cli"
T = Path("/home/wags/Documents/Speechify/en-US/tom")
TXT = Path("/mnt/d/__crs/wayback_by_speaker/tom")
CACHE = Path("/home/wags/ctmp/s2lab/restore/gate_cache")


def sentences(n):
    seen = {}
    for f in sorted(TXT.glob("*.txt")):
        for s in re.split(r"(?<=[.!?])\s+", f.read_text(errors="replace").replace("\n", " ")):
            s = " ".join(s.split())
            if 3 <= len(s.split()) <= 30 and s not in seen:
                seen[s] = hashlib.md5(s.encode()).hexdigest()
    return sorted(seen, key=seen.get)[:n]


def synth(vin, vdb, vcf, text, wav, trace=None):
    env = dict(os.environ)
    exe = f"{B}/spfy_synth"
    cmd = [exe, str(vin), str(vdb), str(vcf), text, str(wav)]
    if trace:
        cmd = [f"{B}/spfy_synth_trace", "--trace-stream", str(vin), str(vdb), str(vcf), text, str(wav)]
    r = subprocess.run(cmd, capture_output=True, text=True, env=env, timeout=300)
    if trace:
        Path(trace).write_text(r.stdout)
    return r.returncode


def main():
    vd = Path(sys.argv[1])
    name, n = arg("--name", "tomnoaa"), int(arg("--n", "600"))
    CACHE.mkdir(parents=True, exist_ok=True)
    work = vd / "gate2"
    work.mkdir(exist_ok=True)
    build = json.loads((vd / "build.json").read_text())
    um = np.load(vd / "uid_map.npy")
    new = {u for g in build["gaps"] for u in g["new_uids"]}
    moved = {int(um[u]) for a, z in build.get("position_changed", []) for u in range(a, z)}
    sents = sentences(n)

    def one(s):
        h = hashlib.md5(s.encode()).hexdigest()[:16]
        ref = CACHE / f"{h}.wav"
        if not ref.exists():
            synth(T / "tom.vin", T / "tom8.vdb", T / "tom.vcf", s, ref)
        out = work / f"{h}.wav"
        synth(vd / f"{name}.vin", vd / f"{name}8.vdb", vd / f"{name}.vcf", s, out)
        same = ref.exists() and out.exists() and ref.read_bytes() == out.read_bytes()
        if same:
            out.unlink()
            return s, True, [], []
        tr = work / f"{h}.trace"
        synth(vd / f"{name}.vin", vd / f"{name}8.vdb", vd / f"{name}.vcf", s, work / f"{h}_t.wav", trace=tr)
        txt = tr.read_text()
        picked = [int(x) for x in re.findall(r'"pick".*?"uid":(\d+)', txt)]
        for u, run in re.findall(r'"unit".*?"uid":(\d+).*?"run":(\d+)', txt):
            picked += range(int(u), int(u) + int(run))
        return s, False, sorted(set(picked) & new), sorted(set(picked) & moved)

    with ThreadPoolExecutor(20) as ex:
        res = list(tqdm(ex.map(one, sents), total=len(sents)))
    diff = [r for r in res if not r[1]]
    print(f"{len(res) - len(diff)} of {len(res)} sentences identical to retail Tom")
    for s, _, nu, mv in diff:
        why = (f"plays restored units {nu}" if nu else "") + (f" plays position-changed units {mv}" if mv else "")
        print(f"DIFFERS ({why.strip() or 'no restored or position-changed unit on the path'}): {s}")
    (work / "result.json").write_text(json.dumps([{"text": s, "restored": nu, "moved": mv} for s, _, nu, mv in diff]))


if __name__ == "__main__":
    main()
