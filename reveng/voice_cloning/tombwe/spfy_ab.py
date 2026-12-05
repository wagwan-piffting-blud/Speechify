"""Speechify A/B page: the same sentences through spfy_synth with different tom16.vdb files. Each arm is a scratch voice
root (SPFY_VOICE_DIR) of hard links to the real en-US\\tom files, differing only in tom16.vdb.
  python spfy_ab.py NAME LABEL=VDB [LABEL=VDB ...]"""
import html
import os
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from tb_paths import LISTEN, REPO, SYNTH, WORK  # noqa: E402

TOM = REPO / "en-US" / "tom"
TEXTS = [
    "The National Weather Service in Paducah has issued a severe thunderstorm warning for the following counties.",
    "At nine fifteen PM, a severe thunderstorm was located near Midland, moving east at thirty five miles per hour.",
    "For your protection, move to an interior room on the lowest floor of a sturdy building.",
    "Tonight, mostly cloudy with a chance of showers. Lows in the upper forties. South winds five to ten miles an hour.",
    "This is a dangerous storm. Seek shelter immediately.",
    "Hail up to the size of quarters and wind gusts of sixty miles per hour are possible with this storm.",
]


def make_root(label, vdb):
    root = WORK / "spfy_ab" / label / "en-US" / "tom"
    if root.exists():
        shutil.rmtree(root.parents[1])
    root.mkdir(parents=True)
    for f in TOM.iterdir():
        if f.name != "tom16.vdb":
            os.link(f, root / f.name)
    v = Path(vdb)
    if v.drive.lower() == root.drive.lower():
        os.link(v, root / "tom16.vdb")
    else:
        shutil.copyfile(v, root / "tom16.vdb")
    return root.parents[1]


def render(job):
    root, text, out, k16 = job
    env = dict(os.environ, SPFY_VOICE_DIR=str(root))
    args = [SYNTH, "-s", "--no-update-check"] + (["--16k"] if k16 else []) + ["tom", text, str(out)]
    r = subprocess.run(args, env=env, capture_output=True, text=True)
    if r.returncode:
        raise RuntimeError(f"{out.name}: {r.stderr.strip()}")


def main():
    from demo_page import PAGE
    name = sys.argv[1]
    arms = [a.split("=", 1) for a in sys.argv[2:]]
    out = LISTEN / name
    out.mkdir(parents=True, exist_ok=True)
    roots = {lab: make_root(lab, vdb) for lab, vdb in arms}
    jobs = []
    for k in range(len(TEXTS)):
        jobs.append((roots[arms[0][0]], TEXTS[k], out / f"s{k}_8k.wav", False))
        for lab, _ in arms:
            jobs.append((roots[lab], TEXTS[k], out / f"s{k}_{lab}.wav", True))
    with ThreadPoolExecutor(8) as ex:
        list(ex.map(render, jobs))
    cells = []
    for k, t in enumerate(TEXTS):
        players = [f'<figure><figcaption>{html.escape(lab)}</figcaption><audio controls preload="none" '
                   f'src="s{k}_{fn}.wav?v=1"></audio></figure>'
                   for lab, fn in [("8 kHz (tom8)", "8k")] + [(lab, lab) for lab, _ in arms]]
        cells.append(f'<section><p class="src">{html.escape(t)}</p><div class="row">{"".join(players)}</div></section>')
    note = ("Speechify (spfy_synth --16k, current build) on the same sentences; every arm selects the same units and "
            "only tom16.vdb differs. " + " ".join(f"<b>{html.escape(lab)}</b> = {html.escape(Path(v).name)}."
                                                  for lab, v in arms))
    (out / "index.html").write_text(PAGE.format(title="Tom 16 kHz in Speechify", note=note, cells="".join(cells)),
                                    encoding="utf-8")
    print(f"http://192.168.1.3:8796/{name}/")


if __name__ == "__main__":
    main()
