"""Small ear page: reference clips, then arms, one sentence. Copies the WAVs in.
  python ab_page.py OUT_DIR "TITLE" "NOTE" --ref "label=WAV" ... --arm "label=WAV" ..."""
import html
import shutil
import sys
from pathlib import Path

CSS = """:root { --bg: #f6f5f1; --fg: #1d1c1a; --mute: #6b675f; --line: #dcd8cf; --card: #fffdf8; }
@media (prefers-color-scheme: dark) { :root { --bg: #161513; --fg: #ebe7df; --mute: #a19b90; --line: #34312c;
    --card: #1f1d1a; color-scheme: dark; } }
body { background: var(--bg); color: var(--fg); font: 15px/1.45 system-ui, sans-serif; margin: 0;
    padding: 12px 16px 40px; }
h1 { font-size: 18px; margin: 4px 0 2px; }
.note { color: var(--mute); font-size: 13px; margin: 0 0 14px; max-width: 72ch; }
section { background: var(--card); border: 1px solid var(--line); border-radius: 8px; padding: 10px 12px;
    margin-bottom: 12px; }
.src { margin: 0 0 8px; color: var(--mute); font-size: 12px; }
.row { display: grid; grid-template-columns: repeat(auto-fit, minmax(200px, 1fr)); gap: 8px; }
figure { margin: 0; min-width: 0; }
figcaption { font-size: 13px; font-weight: 600; margin-bottom: 2px; }
audio { width: 100%; }"""


def main():
    out, title, note = Path(sys.argv[1]), sys.argv[2], sys.argv[3]
    out.mkdir(parents=True, exist_ok=True)
    groups = {"--ref": [], "--arm": []}
    for i, a in enumerate(sys.argv):
        if a in groups:
            groups[a].append(sys.argv[i + 1].split("=", 1))
    secs = []
    for key, head in (("--ref", "Reference"), ("--arm", "Arms")):
        figs = []
        for k, (lb, p) in enumerate(groups[key]):
            name = f"{key[2:]}{k}.wav"
            shutil.copyfile(p, out / name)
            figs.append(f'<figure><figcaption>{html.escape(lb)}</figcaption>'
                        f'<audio controls preload="none" src="{name}?v=1"></audio></figure>')
        secs.append(f'<section><p class="src"><b>{head}</b></p><div class="row">{"".join(figs)}</div></section>')
    page = (f'<!doctype html>\n<html lang="en"><head><meta charset="utf-8">'
            f'<meta name="viewport" content="width=device-width, initial-scale=1">\n<title>{html.escape(out.name)}</title>\n'
            f'<style>\n{CSS}\n</style></head><body>\n<h1>{html.escape(title)}</h1>\n<p class="note">{note}</p>\n'
            + "".join(secs) + "\n</body></html>\n")
    (out / "index.html").write_text(page, encoding="utf-8")


if __name__ == "__main__":
    main()
