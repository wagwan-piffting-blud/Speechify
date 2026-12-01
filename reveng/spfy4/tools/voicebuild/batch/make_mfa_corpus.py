"""Build the MFA corpus for the Qwen renders.

Her 304 real recordings and every `.lab` are carried through as HARD LINKS --
byte-identical by construction, no copy time, and no chance of a transcript
drifting between the two corpora. Only the synthetic `.wav` files differ.

Speaker-dir partition: the 1,044 stems the current build uses keep the exact
`s_NN` dir they had in `swi_mfa_corpus3`, because MFA adapts per speaker dir
and re-partitioning them would confound the audio swap with an adaptation
change. The remaining stems go into fresh dirs, which cannot affect the old
ones (adaptation is per-dir).
"""
import os
import sys
import glob
import shutil
import argparse

PER_DIR = 70


def link(src, dst):
    if os.path.exists(dst):
        os.remove(dst)
    try:
        os.link(src, dst)
    except OSError:
        shutil.copy2(src, dst)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--old-corpus", default=r"/home/wags/ctmp/swi_mfa_corpus3")
    ap.add_argument("--new-wav", default=r"/home/wags/ctmp/qwen8")
    ap.add_argument("--lab-src", required=True,
                    help="dir holding a .lab for every stem")
    ap.add_argument("--out", required=True)
    ap.add_argument("--all", action="store_true",
                    help="include synthetic stems the old corpus did not have")
    a = ap.parse_args()

    # where each existing synthetic stem lives today
    home = {}
    for lab in glob.glob(os.path.join(a.old_corpus, "*", "*.lab")):
        stem = os.path.splitext(os.path.basename(lab))[0]
        home[stem] = os.path.basename(os.path.dirname(lab))
    print(f"old corpus: {len(home)} stems")

    have = {os.path.splitext(os.path.basename(p))[0]: p
            for p in glob.glob(os.path.join(a.new_wav, "*.wav"))}
    print(f"new synthetic wavs available: {len(have)}")

    os.makedirs(a.out, exist_ok=True)
    n_real = n_syn = n_new = n_miss = 0
    missing = []

    # 1. everything the old corpus had, in its original speaker dir
    for stem, d in sorted(home.items()):
        od = os.path.join(a.out, d)
        os.makedirs(od, exist_ok=True)
        link(os.path.join(a.old_corpus, d, stem + ".lab"),
             os.path.join(od, stem + ".lab"))
        if stem in have:
            link(have[stem], os.path.join(od, stem + ".wav"))
            n_syn += 1
        else:
            src = os.path.join(a.old_corpus, d, stem + ".wav")
            if os.path.exists(src):
                link(src, os.path.join(od, stem + ".wav"))
                n_real += 1
            else:
                missing.append(stem)
                n_miss += 1

    # 2. synthetic stems the old corpus never carried
    if a.all:
        extra = sorted(s for s in have if s not in home)
        base = 1 + max((int(d[2:]) for d in set(home.values())
                        if d.startswith("s_")), default=-1)
        for i, stem in enumerate(extra):
            lab = os.path.join(a.lab_src, stem + ".lab")
            if not os.path.exists(lab):
                n_miss += 1
                missing.append(stem)
                continue
            d = "s_%02d" % (base + i // PER_DIR)
            od = os.path.join(a.out, d)
            os.makedirs(od, exist_ok=True)
            link(lab, os.path.join(od, stem + ".lab"))
            link(have[stem], os.path.join(od, stem + ".wav"))
            n_new += 1

    print(f"real carried  {n_real}")
    print(f"synth swapped {n_syn}")
    print(f"synth added   {n_new}")
    print(f"missing       {n_miss}  {missing[:8]}")
    tot = len(glob.glob(os.path.join(a.out, "*", "*.wav")))
    print(f"corpus wavs   {tot}  -> {a.out}")


if __name__ == "__main__":
    main()
