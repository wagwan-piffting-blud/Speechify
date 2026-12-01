"""Render the pitch-varied batch: one StyleTTS2 pass per reference.

`vb_pitchcorpus` wrote one line-file per reference, so each pass holds the
reference constant and the model is loaded once per register rather than once
per utterance.

⛔ RESUME IS IMPLEMENTED HERE, NOT INHERITED. `st2_render.py` has no skip -- it
renders every line of the file it is handed. An earlier version of this driver
claimed to be "resumable by construction" and was not: it re-ran every
reference and silently re-rendered everything already on disk. Resume now works
by filtering each line-file down to the stems whose wav is MISSING and handing
the renderer only those, so a kill costs the reference in flight and nothing
else.

⚠ A wav under --min-bytes counts as missing. A zero-length or silent file on
disk would otherwise be read as done forever, which is exactly how seven silent
12.5 KB files reached a listening test.

⚠ Truncation screen afterwards, not during: espeak silently drops the rest of
an utterance after a decimal, and the signature is seconds-per-token near 0.05
against a healthy 0.38-0.42. Lines were screened for digits before selection,
so anything that trips it here is a NEW failure mode and worth reading.
"""
import argparse
import glob
import os
import subprocess
import sys
import time

PY = r"/home/wags/.venvs/speechify/bin/python"
REND = r"/home/wags/ctmp/nomorekillmyvibe/vb_rvcrun_20260818/st2_render.py"
CKPT = r"/mnt/d/__crs/voice_clones/st2_models/epoch_2nd_00003.pth"


def read_lines(path):
    rows = []
    for i, ln in enumerate(open(path, encoding="utf-8")):
        ln = ln.strip()
        if not ln:
            continue
        stem, text = (ln.split("|", 1) if "|" in ln else (f"{i:04d}", ln))
        rows.append((stem.strip(), text.strip()))
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--plan-dir", default=r"/home/wags/ctmp/st2_pitch")
    ap.add_argument("--bank", default=r"/home/wags/ctmp/donna_refwide")
    ap.add_argument("--out", default=r"/home/wags/ctmp/st2_pitch/wavs")
    ap.add_argument("--alpha", default="0.3")
    ap.add_argument("--beta", default="0.3")
    ap.add_argument("--min-bytes", type=int, default=20000,
                    help="a wav smaller than this is treated as not rendered")
    a = ap.parse_args()

    os.makedirs(a.out, exist_ok=True)
    work = os.path.join(a.plan_dir, "_resume")
    os.makedirs(work, exist_ok=True)
    files = sorted(glob.glob(os.path.join(a.plan_dir, "lines__*.txt")))
    print(f"{len(files)} references to render", flush=True)

    t0 = time.time()
    planned = already = rendered = failed = 0
    for i, lf in enumerate(files, 1):
        ref_stem = os.path.basename(lf)[len("lines__"):-4]
        ref = os.path.join(a.bank, ref_stem + ".wav")
        rows = read_lines(lf)
        planned += len(rows)
        todo = []
        for stem, text in rows:
            w = os.path.join(a.out, stem + ".wav")
            try:
                ok = os.path.getsize(w) >= a.min_bytes
            except OSError:
                ok = False
            if ok:
                already += 1
            else:
                todo.append(f"{stem}|{text}")
        if not todo:
            print(f"  [{i}/{len(files)}] {ref_stem[:30]:<30} "
                  f"skip {len(rows)} already on disk", flush=True)
            continue
        if not os.path.exists(ref):
            print(f"  [{i}/{len(files)}] {ref_stem[:30]:<30} "
                  f"⛔ MISSING REFERENCE {ref}", flush=True)
            failed += len(todo)
            continue

        sub = os.path.join(work, os.path.basename(lf))
        open(sub, "w", encoding="utf-8").write("\n".join(todo) + "\n")
        r = subprocess.run([PY, REND, "--ckpt", CKPT, "--ref", ref,
                            "--text-file", sub, "--out", a.out,
                            "--alpha", a.alpha, "--beta", a.beta,
                            "--seed", "0"],
                           capture_output=True, text=True, encoding="utf-8",
                           errors="replace")
        got = 0
        for row in todo:
            stem = row.split("|", 1)[0]
            w = os.path.join(a.out, stem + ".wav")
            try:
                got += os.path.getsize(w) >= a.min_bytes
            except OSError:
                pass
        rendered += got
        failed += len(todo) - got
        el = (time.time() - t0) / 60.0
        print(f"  [{i}/{len(files)}] {ref_stem[:30]:<30} "
              f"+{got}/{len(todo)}  done {already + rendered}/{planned} "
              f"so far  {el:.1f} min", flush=True)
        if got < len(todo):
            print(f"      stdout {r.stdout.strip()[-300:]}", flush=True)
            print(f"      stderr {r.stderr.strip()[-300:]}", flush=True)

    on_disk = len(glob.glob(os.path.join(a.out, "*.wav")))
    print(f"\n{rendered} rendered this pass, {already} already present, "
          f"{failed} still missing, of {planned} planned "
          f"in {(time.time() - t0) / 60:.1f} min", flush=True)
    print(f"{on_disk} wav on disk -> {a.out}", flush=True)
    if failed:
        print(f"⛔ {failed} lines did NOT render. Re-run to retry only those.",
              flush=True)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
