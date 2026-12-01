#!/usr/bin/env python3
"""Lay out an MFA corpus for a directory of ST2 renders: wav + .lab.

The synthetic half of a voice has to be labelled by the SAME route as the real
half or the two disagree at every seam. That route is not "lowercase the .txt":
the `.lab` carries the FE SPELLING -- what the engine's front end actually
renders -- because the dictionary is keyed on it. "50s" is `fiftys` there, and
keying on the .txt word instead sends every respelled word to `spn`
([[project_dict_and_lab_keying_disagree]]).

⭐ THIS TOOL VALIDATES ITSELF. `--verify <dir>` regenerates labs for a
directory that ALREADY has them -- the real half -- and diffs. If it cannot
reproduce those byte-for-byte it is not the same route, and it says so and
exits 1 rather than producing a corpus that looks fine.

    py vb_st2labs.py --verify /home/wags/ctmp/crstom_mfa_corpus/tom
    py vb_st2labs.py --src /home/wags/ctmp/crstom_brown --out /home/wags/ctmp/crstom_brown_mfa/tom

SPDX-License-Identifier: GPL-3.0-or-later
"""
import argparse
import os
import subprocess
import sys
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import vb_fe  # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
    except (AttributeError, ValueError):
        pass


def labs_for(texts, workers, vcf, chunk=500):
    """FE spelling per text, as one space-joined lowercase line.

    ⛔ `vcf` IS NOT OPTIONAL. Called without it, `vb_fe.spoken_words` reaches
    for `spfy_fe_text2tagged.exe`, which was deleted from the build on
    2026-08-17 -- it is a voiceless default FE that disagreed with the engine
    on 48.7% of words. With a vcf it routes through spfy_synth itself, which
    is the only admissible front end
    ([[reference_fe_binaries_removed]], [[feedback_fe_only_from_spfy_synth]]).
    """
    seqs = vb_fe.spoken_words(texts, workers=workers, chunk=chunk, vcf=vcf)
    return [" ".join(w.lower() for w in seq) for seq in seqs]


def resample(src, dst, rate):
    r = subprocess.run(
        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", str(src),
         "-ac", "1", "-ar", str(rate), "-sample_fmt", "s16", str(dst)],
        capture_output=True)
    return r.returncode == 0


def verify(d, workers, vcf):
    d = Path(d)
    pairs = [(p, p.with_suffix(".lab")) for p in sorted(d.glob("*.lab"))]
    pairs = [(lab, lab) for lab, _ in pairs]
    labs = sorted(d.glob("*.lab"))
    if not labs:
        print(f"no .lab files in {d}", file=sys.stderr)
        return 1
    # The .txt lives with the ORIGINAL audio, not in the MFA corpus dir, so
    # accept either location.
    src_txt, missing = [], []
    for lab in labs:
        t = lab.with_suffix(".txt")
        if not t.is_file():
            missing.append(lab.stem)
            continue
        src_txt.append((lab, t))
    if missing:
        print(f"⚠ {len(missing)} lab(s) have no .txt beside them; "
              f"pass --txt-dir", file=sys.stderr)
    return _diff(src_txt, workers, vcf)


def verify_with_txtdir(d, txtdir, workers, limit, vcf):
    d, txtdir = Path(d), Path(txtdir)
    labs = sorted(d.glob("*.lab"))
    if limit:
        labs = labs[:limit]
    pairs = []
    for lab in labs:
        t = txtdir / f"{lab.stem}.txt"
        if t.is_file():
            pairs.append((lab, t))
    if not pairs:
        print(f"no lab/txt pairs between {d} and {txtdir}", file=sys.stderr)
        return 1
    return _diff(pairs, workers, vcf)


def _diff(pairs, workers, vcf):
    texts = [t.read_text(encoding="utf-8").strip() for _, t in pairs]
    got = labs_for(texts, workers, vcf)
    bad = []
    for (lab, t), g in zip(pairs, got):
        want = lab.read_text(encoding="utf-8").strip()
        if g.strip() != want:
            bad.append((lab.stem, want, g.strip()))
    n = len(pairs)
    print(f"  {n - len(bad)}/{n} reproduced byte-for-byte "
          f"({100.0 * (n - len(bad)) / n:.1f}%)")
    for stem, want, g in bad[:5]:
        print(f"    {stem}\n      have {want[:96]}\n      got  {g[:96]}")
    if bad:
        print(f"⛔ {len(bad)} mismatch(es) — this is NOT the route that "
              f"produced the existing labels. Do not build a corpus with it.",
              file=sys.stderr)
        return 1
    print("✅ same route as the existing labels")
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", default=None, help="dir of .wav + .txt renders")
    ap.add_argument("--out", default=None, help="MFA corpus speaker dir")
    ap.add_argument("--rate", type=int, default=8000,
                    help="8000 matches the real half and the VDB; see "
                         "vb_mfacorpus.py for why 8 kHz beat 16 kHz there")
    ap.add_argument("--verify", default=None,
                    help="regenerate labs for a dir that already has them "
                         "and diff, instead of staging anything")
    ap.add_argument("--txt-dir", default=None,
                    help="where the .txt for --verify live, if not beside")
    ap.add_argument("--vcf", required=True,
                    help="the voice whose FE spelling the labels use; must be "
                         "the SAME voice the real half was labelled with")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--workers", type=int,
                    default=min(24, (os.cpu_count() or 4)))
    a = ap.parse_args()

    if a.verify:
        if a.txt_dir:
            return verify_with_txtdir(a.verify, a.txt_dir, a.workers, a.limit, a.vcf)
        return verify(a.verify, a.workers, a.vcf)

    if not a.src or not a.out:
        print("need --src and --out (or --verify)", file=sys.stderr)
        return 2
    src, out = Path(a.src), Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    stems = sorted(p.stem for p in src.glob("*.wav")
                   if (src / f"{p.stem}.txt").is_file())
    if a.limit:
        stems = stems[:a.limit]
    if not stems:
        print(f"no .wav/.txt pairs in {src}", file=sys.stderr)
        return 1
    print(f"{len(stems)} render(s) -> {out} at {a.rate} Hz")

    texts = [(src / f"{s}.txt").read_text(encoding="utf-8").strip()
             for s in stems]
    print("  running the front end for FE spellings…")
    labs = labs_for(texts, a.workers, a.vcf)

    empty, done = [], 0
    for s, lab in zip(stems, labs):
        if not lab.strip():
            empty.append(s)
            continue
        if not resample(src / f"{s}.wav", out / f"{s}.wav", a.rate):
            print(f"  ⚠ ffmpeg failed on {s}", file=sys.stderr)
            continue
        (out / f"{s}.lab").write_text(lab + "\n", encoding="utf-8")
        done += 1
        if done % 250 == 0:
            print(f"    {done}/{len(stems)}")
    print(f"staged {done} · {len(empty)} empty FE result(s)")
    if empty:
        print(f"  ⛔ empty: {', '.join(empty[:8])}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
