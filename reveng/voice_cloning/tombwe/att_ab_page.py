"""AT&T Tom A/B ear page: the current ear_fixer chain pack vs a scratch copy of it (hard links) whose archive is
NEW_DBPCMBEC. Each pack is rendered on its own (concurrent renders of two packs of one voice come out identical).
Texts: 10 settled rulebook phrases spread over the list + 2 multi-sentence lines (sentence-boundary pauses).
  python att_ab_page.py NAME NEW_DBPCMBEC"""
import html
import json
import os
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

R = Path.home() / "Documents" / "ATTTomMara"
for p in ("", "lib", "tools", "tools/archive", "tools/ear", "tools/align", "build/stage"):
    sys.path.insert(0, str(R / p))
import repo_paths  # noqa: E402,F401

from tb_paths import LISTEN, T51  # noqa: E402

STATE = T51 / "ear_fixer" / "state_tom.json"
REL = Path("en_us") / "Tom" / "dbpcmbec"
EXTRA = ["Tonight, mostly cloudy with a chance of showers. Lows in the upper forties. South winds five to ten miles an "
         "hour.", "This is a dangerous storm. Seek shelter immediately."]


def scratch_pack(src, archive, dst):
    if dst.exists():
        import shutil
        shutil.rmtree(dst)
    for f in src.rglob("*"):
        t = dst / f.relative_to(src)
        if f.is_dir():
            t.mkdir(parents=True, exist_ok=True)
        else:
            t.parent.mkdir(parents=True, exist_ok=True)
            os.link(archive if f.relative_to(src) == REL else f, t)
    return dst


def main():
    from arch_ear import PAGE
    from pause_ear import render_job
    name, archive = sys.argv[1], Path(sys.argv[2])
    now = Path(json.loads(STATE.read_text(encoding="utf-8"))["pack"])
    new = scratch_pack(now, archive, T51 / "packs" / f"{name}_pack")
    d = json.loads((R / "rulebook" / "tom_units.json").read_text(encoding="utf-8"))
    texts = sorted({e["phrase"] for e in next(v for v in d.values() if isinstance(v, list))
                    if e.get("status") == "settled" and len(e["phrase"]) < 160})
    texts = [texts[i] for i in range(0, len(texts), max(1, len(texts) // 10))][:10] + EXTRA
    out = LISTEN / name
    out.mkdir(parents=True, exist_ok=True)
    for lab, pack in (("now", now), ("bwe", new)):
        with ProcessPoolExecutor(8) as ex:
            list(ex.map(render_job, [(t, str(pack), "tom16", str(out / f"u{k:02d}_{lab}.wav"))
                                     for k, t in enumerate(texts)]))
    cells = []
    for k, t in enumerate(texts):
        players = "".join(f'<figure><figcaption>Tom {lab}</figcaption><audio controls preload="none" '
                          f'src="u{k:02d}_{lab}.wav?v=1"></audio></figure>' for lab in ("now", "bwe"))
        cells.append(f'<section><p class="src">{html.escape(t)}</p><div class="row">{players}</div></section>')
    note = ("now = installed Tom (the ear_fixer chain pack). bwe = the same pack with every recording's top band "
            "replaced by the Tom-BWE SBR band (the Speechify tom16.vdb shipped 2026-10-29): tomfrag recordings copied "
            "from the new vdb, Mike-script renders converted in place. Unit tables, utab and ftab are unchanged, so both "
            "play the same units. The last two lines have sentence breaks.")
    tpl = PAGE[:PAGE.index('<p class="note">')] + f'<p class="note">{note}</p>\n{{cells}}\n</body></html>\n'
    (out / "index.html").write_text(tpl.format(title="AT&T Tom: new top band", cells="".join(cells)), encoding="utf-8")
    print(f"http://192.168.1.3:8796/{name}/")


if __name__ == "__main__":
    main()
