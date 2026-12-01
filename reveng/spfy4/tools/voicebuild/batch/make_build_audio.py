"""Mirror the build's audio dir with the synthetic wavs swapped for Qwen's.

Everything except `st2_*.wav` is hard-linked from the existing dir, so the
transcripts, the front-end realisations (`.fe`), the context/stress sidecars
(`.sp`) and her 304 real recordings are byte-identical by construction. Only
the synthetic audio changes.

A stem whose Qwen render is missing keeps its StyleTTS2 wav rather than
vanishing, and the count of those is reported -- a silently dropped recording
shifts every later `ckls` span in the build.
"""
import os
import sys
import glob
import shutil
import argparse


def link(src, dst):
    if os.path.exists(dst):
        os.remove(dst)
    try:
        os.link(src, dst)
    except OSError:
        shutil.copy2(src, dst)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", required=True)
    ap.add_argument("--new-wav", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()

    os.makedirs(a.out, exist_ok=True)
    have = {os.path.splitext(os.path.basename(p))[0]: p
            for p in glob.glob(os.path.join(a.new_wav, "*.wav"))}

    n_link = n_swap = n_keep = 0
    for src in glob.glob(os.path.join(a.src, "*")):
        base = os.path.basename(src)
        stem, ext = os.path.splitext(base)
        dst = os.path.join(a.out, base)
        if ext.lower() == ".wav" and stem in have:
            link(have[stem], dst)
            n_swap += 1
        else:
            if ext.lower() == ".wav" and stem.startswith("st2_"):
                n_keep += 1
            link(src, dst)
            n_link += 1

    print(f"swapped to qwen : {n_swap}")
    print(f"carried through : {n_link}  (st2 wavs with no qwen render: {n_keep})")
    print(f"total files     : {len(glob.glob(os.path.join(a.out, '*')))}"
          f"  -> {a.out}")


if __name__ == "__main__":
    main()
