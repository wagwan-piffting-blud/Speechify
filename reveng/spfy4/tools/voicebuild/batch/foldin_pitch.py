"""Fold the pitch batch into a NEW audio tree, leaving the shipped one alone.

`foldin.ps1` copies each batch into
`reveng\\en-US\\donnast2\\output\\audio` in place, so every past build shares
one mutable directory and an arm cannot be reproduced once the next batch lands.
This hardlinks the existing tree instead and adds the batch beside it: the new
arm costs no disk, and the old audio dir stays exactly as the shipped build
found it.

Also builds the MFA corpus holding ONLY the new recordings, because MFA caps
jobs at the SPEAKER count and speaker == containing directory -- one directory
would mean one job on a 24-thread box.
"""
import argparse
import os
import shutil
from pathlib import Path

EXTS = (".wav", ".txt", ".fe", ".sp", ".f0", ".lab")
PER_DIR = 70


def link(src, dst):
    dst = Path(dst)
    if dst.exists():
        dst.unlink()
    try:
        os.link(src, dst)
    except OSError:
        shutil.copy2(src, dst)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", required=True, help="existing audio dir")
    ap.add_argument("--staged", required=True)
    ap.add_argument("--out", required=True, help="new audio dir")
    ap.add_argument("--mfa", required=True, help="MFA corpus for the batch")
    a = ap.parse_args()

    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    n_base = 0
    for p in Path(a.base).glob("*"):
        if p.is_file():
            link(p, out / p.name)
            n_base += 1

    staged = Path(a.staged)
    stems = sorted({p.stem for p in staged.glob("*.wav")})
    n_new = 0
    missing = []
    for s in stems:
        have = [e for e in EXTS if (staged / f"{s}{e}").is_file()]
        if len(have) < len(EXTS):
            missing.append((s, sorted(set(EXTS) - set(have))))
            continue
        for e in EXTS:
            link(staged / f"{s}{e}", out / f"{s}{e}")
        n_new += 1
    print(f"carried {n_base:,} files, added {n_new:,} recordings -> {out}")
    if missing:
        print(f"⚠ {len(missing)} stems missing a sidecar and SKIPPED "
              f"(a half-staged recording would align against nothing):")
        for s, m in missing[:5]:
            print(f"   {s}: no {', '.join(m)}")

    mfa = Path(a.mfa)
    if mfa.is_dir():
        shutil.rmtree(mfa)
    kept = [s for s in stems if s not in {m[0] for m in missing}]
    for i, s in enumerate(kept):
        d = mfa / f"p_{i // PER_DIR:02d}"
        d.mkdir(parents=True, exist_ok=True)
        link(out / f"{s}.wav", d / f"{s}.wav")
        link(out / f"{s}.lab", d / f"{s}.lab")
    n_dirs = len(list(mfa.iterdir())) if mfa.is_dir() else 0
    print(f"{len(kept):,} recordings in {n_dirs} speaker groups -> {mfa}")


if __name__ == "__main__":
    main()
