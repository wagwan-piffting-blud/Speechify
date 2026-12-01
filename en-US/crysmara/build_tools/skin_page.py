"""Ear page for the Crystal voice skin: per sentence the 2.1.5 Donna Wayback clip (when the text has one), AT&T Mara
as shipped, Speechify Tom, and each skin voice dir (16 kHz).
  python skin_page.py OUT_DIR LABEL=VOICE_DIR [LABEL=VOICE_DIR ...]"""
import html
import os
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

SYNTH = r"/home/wags/ctmp/spfy_build_linux32/src/cli/spfy_synth"
PY = r"/home/wags/.venvs/speechify/bin/python"
ATT_SAY = r"/home/wags/Documents/ATTTomMara/att_say.py"
MARA_PACK = r"/home/wags/Documents/ATTTomMara/voices/data51_mara_bundle"
DONNA = Path(r"/mnt/d/__crs/wayback_by_speaker/donna")
SENTS = [
    ("jax_20081014221942_CRSMOOALL", None),
    ("ict_20150913211007_TOPCLINW3", None),
    ("cle_20130316121431_CLECLINW6", None),
    ("jax_20081014223021_CRSSUNGNV", None),
    (None, "At 4:04 PM, National Weather Service doppler radar indicated a severe thunderstorm capable of "
           "producing a tornado. Move to a basement or an interior room on the lowest floor of a sturdy building."),
    (None, "The National Weather Service in Omaha has issued a severe thunderstorm warning for eastern Douglas "
           "County until 5:45 PM."),
]


def spfy(args):
    text, voice, wav = args
    tf = wav.with_suffix(".txt")
    tf.write_text(text, encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if not k.startswith("SPFY_")}
    vd = Path(voice)
    k16 = ["--16k"] if voice == "tom" or (vd / f"{vd.name}16.vdb").exists() else []
    subprocess.run([SYNTH, "-s", "--no-update-check", "-f", str(tf), voice, str(wav)] + k16, check=True,
                   capture_output=True, env=env)


def att(args):
    text, wav = args
    tf = wav.with_suffix(".att.txt")
    tf.write_text(text, encoding="utf-8")
    subprocess.run([PY, ATT_SAY, "--v51", "--data", MARA_PACK, "--name", "mara16", "-f", str(tf), str(wav)],
                   check=True, capture_output=True, cwd=str(Path(ATT_SAY).parent))


def main():
    out = Path(sys.argv[1])
    arms = [a.split("=", 1) for a in sys.argv[2:]]
    out.mkdir(parents=True, exist_ok=True)
    rows = []
    for stem, text in SENTS:
        if stem:
            text = (DONNA / f"{stem}.txt").read_text(encoding="utf-8", errors="replace").strip()
            text = ". ".join(s.strip().capitalize() for s in text.split(". "))
        rows.append((stem, text))
    jobs = []
    for k, (_, text) in enumerate(rows):
        jobs.append((text, "tom", out / f"s{k}_tom.wav"))
        for lab, vd in arms:
            jobs.append((text, vd, out / f"s{k}_{lab}.wav"))
    with ThreadPoolExecutor(8) as ex:
        list(ex.map(spfy, jobs))
        list(ex.map(att, [(text, out / f"s{k}_att.wav") for k, (_, text) in enumerate(rows)]))
    cells = []
    for k, (stem, text) in enumerate(rows):
        figs = []
        if stem:
            shutil.copy2(DONNA / f"{stem}.wav", out / f"s{k}_ref.wav")
            figs.append(("2.1.5 Donna (Wayback)", f"s{k}_ref.wav"))
        figs += [("AT&T Mara (shipped)", f"s{k}_att.wav"), ("Speechify Tom", f"s{k}_tom.wav")]
        figs += [(f"Crystal skin {lab}", f"s{k}_{lab}.wav") for lab, _ in arms]
        pl = "".join(f'<figure><figcaption>{html.escape(c)}</figcaption><audio controls preload="none" '
                     f'src="{f}?v=1"></audio></figure>' for c, f in figs)
        cells.append(f'<section><p class="src">{html.escape(text)}</p><div class="row">{pl}</div></section>')
    for p in (r"/home/wags/Documents/ATTTomMara/tools/ear", r"/home/wags/Documents/ATTTomMara/tools/archive",
              r"/home/wags/Documents/ATTTomMara"):
        sys.path.insert(0, p)
    from arch_ear import PAGE
    note = ("Crystal voice skin on Speechify: Tom's whole voice (unit table, selection, models) with every recording "
            "rebuilt from the longest same-take runs of Crystal half-phones. S0 = Crystal's own pitch. "
            "S1 = Tom's pitch contour for each recording, scaled to Crystal's register (Praat PSOLA).")
    tpl = PAGE[:PAGE.index('<p class="note">')] + f'<p class="note">{html.escape(note)}</p>\n{{cells}}\n</body></html>\n'
    (out / "index.html").write_text(tpl.format(title="Crystal voice skin", cells="".join(cells)), encoding="utf-8")
    print(f"http://192.168.1.3:8796/{out.name}/")


if __name__ == "__main__":
    main()
