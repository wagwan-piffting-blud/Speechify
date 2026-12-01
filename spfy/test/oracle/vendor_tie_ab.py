"""Vendor-vs-spfy byte parity over many texts for one voice, under several SPFY_* arms (e.g. the half-phone sort's
equal-cost tie rule). Vendor renders go through the running server (pointed at VOICE with server_ctl.use first);
spfy renders run with Speechify 2 mode forced off.
  python vendor_tie_ab.py VOICE [--n 60] [--skip 3000] [--lang en-US] "label=K=V,K=V" ...
Texts: Donna cue texts (n6_scan.texts, read-only corpus.db), starting after --skip."""
import os
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from tqdm import tqdm

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(REPO / "en-US" / "crysmara" / "build_tools"))
import server_ctl  # noqa: E402
from n6_scan import texts  # noqa: E402

DUMPWAV = REPO / "bin" / "spfy_dumpwav"
SYNTH = "/home/wags/ctmp/spfy_build_linux32/src/cli/spfy_synth"


def arg(name, default=None):
    return sys.argv[sys.argv.index(name) + 1] if name in sys.argv else default


def main():
    voice = sys.argv[1]
    lang = arg("--lang", "en-US")
    n, skip = int(arg("--n", "60")), int(arg("--skip", "3000"))
    arms = []
    for a in sys.argv[2:]:
        if a.startswith("--") or "=" not in a or a in (arg("--n", ""), arg("--skip", ""), arg("--lang", "")):
            continue
        label, _, kv = a.partition("=")
        arms.append((label, dict(x.split("=", 1) for x in kv.split(",") if x)))
    ts, _ = texts(10 ** 6)
    ts = ts[skip:skip + n]
    if not server_ctl.use(voice):
        sys.exit("vendor server did not come up")
    base = {k: v for k, v in os.environ.items() if not k.startswith("SPFY_")}
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        for i, t in enumerate(ts):
            (td / f"t{i}.txt").write_text(t, encoding="utf-8")
        for i in tqdm(range(len(ts)), desc="vendor"):
            subprocess.run([str(DUMPWAV), "-f", str(td / f"t{i}.txt"), str(td / f"v{i}.wav")],
                           capture_output=True, cwd=REPO)

        def one(job):
            i, label, env = job
            out = td / f"s{i}_{label}.wav"
            subprocess.run([SYNTH, "-s", "--no-update-check", "--no-s2m", "-f", str(td / f"t{i}.txt"),
                            f"{lang}/{voice}", str(out)], capture_output=True, cwd=REPO, env={**base, **env})
            v = td / f"v{i}.wav"
            return i, label, v.exists() and out.exists() and v.read_bytes() == out.read_bytes()

        jobs = [(i, lb, env) for i in range(len(ts)) for lb, env in arms]
        with ThreadPoolExecutor(22) as ex:
            res = list(tqdm(ex.map(one, jobs), total=len(jobs), desc="spfy"))
    same = {(i, lb): ok for i, lb, ok in res}
    for lb, _ in arms:
        k = sum(same[(i, lb)] for i in range(len(ts)))
        print(f"{lb:14s} {k}/{len(ts)} byte-identical to the vendor")
    split = [i for i in range(len(ts)) if len({same[(i, lb)] for lb, _ in arms}) > 1]
    print(f"texts where the arms disagree: {len(split)}")
    for i in split[:12]:
        print("  " + " ".join(f"{lb}={'Y' if same[(i, lb)] else 'n'}" for lb, _ in arms) + f"  {ts[i][:90]}")
    first = arms[0][0]
    fails = [i for i in range(len(ts)) if not same[(i, first)]]
    print(f"texts {first} gets wrong: {len(fails)}")
    for i in fails:
        print(f"  [{skip + i}] {ts[i]}")


if __name__ == "__main__":
    main()
