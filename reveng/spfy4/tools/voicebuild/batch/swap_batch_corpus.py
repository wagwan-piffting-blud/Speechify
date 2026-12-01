"""Clone one of the gap MFA corpora with its synthetic wavs swapped for Qwen's.

The baseline TextGrid set was built in FOUR aligner runs with four different
speaker partitions (`swi_mfa_corpus3`, then gap2/gap3/gap4), and MFA adapts per
speaker directory. Re-aligning the whole 4,646 in one pass would change the
partition as well as the audio, so each batch is cloned and re-aligned in place
and the merge order is kept.

Transcripts are hard-linked from the original corpus, so a `.lab` cannot drift.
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

    if os.path.isdir(a.out):
        shutil.rmtree(a.out)
    have = {os.path.splitext(os.path.basename(p))[0]: p
            for p in glob.glob(os.path.join(a.new_wav, "*.wav"))}

    n_swap = n_keep = 0
    for lab in glob.glob(os.path.join(a.src, "*", "*.lab")):
        stem = os.path.splitext(os.path.basename(lab))[0]
        d = os.path.basename(os.path.dirname(lab))
        od = os.path.join(a.out, d)
        os.makedirs(od, exist_ok=True)
        link(lab, os.path.join(od, stem + ".lab"))
        if stem in have:
            link(have[stem], os.path.join(od, stem + ".wav"))
            n_swap += 1
        else:
            src = os.path.join(a.src, d, stem + ".wav")
            if os.path.exists(src):
                link(src, os.path.join(od, stem + ".wav"))
                n_keep += 1

    print(f"{a.out}: swapped {n_swap}, carried {n_keep}, "
          f"dirs {len(os.listdir(a.out))}")


if __name__ == "__main__":
    main()
