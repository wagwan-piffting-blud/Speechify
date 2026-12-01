#!/usr/bin/env python3
"""Clear the built voice trees and the derived corpus artifacts, safely.

⛔ THIS DELETES. It refuses to do anything unless `--backup` names a directory
holding a `BACKUP_MANIFEST.txt` that `vb_backup.py` wrote with zero problems,
and it re-checks that every path it is about to remove exists inside that
backup first. A backup that has never been read back is a hope, not a backup;
a delete that never checked the backup is worse.

THREE CATEGORIES, and the distinction is the whole point:

    VENDOR    en-US/jill, en-US/tom -- SpeechWorks property, the parity
              gate's reference, and the source Jill->Donna RVC converts FROM.
              Never touched. `--include-vendor` exists only so the choice is
              explicit and visible in the log.
              ⭐ es-MX/javier, es-MX/paulina and fr-CA/felix are ORIGINALS in
              exactly the same sense and simply live outside `en-US/`. They are
              in PROTECTED_ROOTS and asserted against, not merely unscanned.
    PRISTINE  en-US/mara, en-US/craig -- README only, by policy. Never touched.
    BUILT     everything else with a `<name>.vin` in it: ours, regenerable
              from the corpus, and the thing being reset.

Corpus artifacts split the same way. HER RECORDINGS AND THE TEXT THAT GOES
WITH THEM ARE SOURCE and are never removed; TextGrids, f0 tracks, FE taggings,
segmentations, word-event files and every converted render are DERIVED and go,
because the RVC process is being restarted from a clean state.

    py vb_reset.py --backup "%USERPROFILE%\\SPFY_BACKUP_20260816" --report
    py vb_reset.py --backup ... --apply
"""
import argparse
import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, HERE)

from paths import REPO  # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

VENDOR = {"jill", "tom"}
PRISTINE = {"mara", "craig"}

# ⛔⛔ NEVER SCANNED, NEVER DELETED, AND ASSERTED RATHER THAN ASSUMED.
# `es-MX/javier`, `es-MX/paulina` and `fr-CA/felix` are original vendor voices
# exactly like jill and tom -- they simply live outside `en-US/`, so the root
# list below happens to miss them. That is an accident of the root list, not a
# rule, and one edit to SCAN_ROOTS would silently sweep three irreplaceable
# voices. So they are named here and every delete path is checked against them.
PROTECTED_ROOTS = ("es-MX", "fr-CA", "SpeechWorks", "bin", "spfy",
                   os.path.join("reveng", "spfy4", "data"))
SCAN_ROOTS = (("en-US",), ("reveng", "en-US"))

# Under a corpus `output/` dir: what regenerates, and what never does.
DERIVED_DIRS = [
    "audio_crop", "audio_crop_tg", "audio_crop_tg_raw", "audio_tg",
    "audio_tg_sfix", "audio_tg_sfix2", "audio_tg_sfix3",
    "rvc_seg", "rvc_hold", "rvc_texts", "wev", "f0",
]
DERIVED_EXT = {".fe", ".f0", ".sp", ".seg", ".TextGrid", ".wev"}
RVC_PREFIX = "rvc_"


def human(n):
    for u in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or u == "TB":
            return f"{n:,.1f} {u}"
        n /= 1024.0


def tree_size(p):
    t = 0
    for dp, _dn, fns in os.walk(p):
        for f in fns:
            try:
                t += os.path.getsize(os.path.join(dp, f))
            except OSError:
                pass
    return t


def backup_ok(bdir):
    man = os.path.join(bdir, "BACKUP_MANIFEST.txt")
    if not os.path.isfile(man):
        return False, f"no BACKUP_MANIFEST.txt in {bdir}"
    bad = []
    with open(man, encoding="utf-8") as f:
        head = f.readline()
        for line in f:
            p = line.rstrip("\n").split("\t")
            if len(p) < 6:
                continue
            if int(p[3]) or int(p[4]) or int(p[5]):
                bad.append(p[0])
    if bad:
        return False, f"manifest reports problems in: {', '.join(bad)}"
    return True, "manifest clean"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--backup", required=True)
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--include-vendor", action="store_true",
                    help="also clear en-US/jill and en-US/tom. ⛔ They are the "
                         "parity gate's reference and the RVC source; there is "
                         "no reason to do this for a Mara rebuild")
    ap.add_argument("--keep-corpus", action="store_true",
                    help="leave the derived corpus artifacts alone; clear only "
                         "the built voices")
    a = ap.parse_args()

    ok, why = backup_ok(a.backup)
    print(f"backup: {a.backup}\n  {'✅' if ok else '⛔'} {why}")
    if not ok:
        print("\nrefusing to touch anything.", file=sys.stderr)
        return 1
    brepo = os.path.join(a.backup, "repo")

    voices, corpus = [], []
    for parts in SCAN_ROOTS:
        root = REPO.joinpath(*parts)
        if not root.is_dir():
            continue
        for d in sorted(root.iterdir()):
            if not d.is_dir():
                continue
            name = d.name
            has_vin = (d / f"{name}.vin").is_file()
            if name in VENDOR and not a.include_vendor:
                continue
            if name in PRISTINE:
                continue
            # ⛔⛔ A DIRECTORY CAN BE BOTH, AND `elif` NEARLY COST THE CORPUS.
            # `reveng/en-US/donnart/` holds donnart.vin AND `output/`, which
            # contains her 304 source recordings. Claiming it as a voice on
            # the strength of the .vin meant the corpus branch never ran and
            # the whole tree was queued for rmtree -- her irreplaceable audio
            # with it. Two independent tests, never `elif`.
            if has_vin:
                voices.append(d)
            if (d / "output").is_dir() and not a.keep_corpus:
                corpus.append(d / "output")

    # ⚠ NEVER rmtree A VOICE DIRECTORY. Remove the voice ARTIFACTS by name and
    # let the directory go only if it empties -- so anything unexpected that
    # happens to live beside a .vin survives to be looked at, instead of being
    # swept because of what its neighbour was.
    print(f"\n  BUILT voices to remove: {len(voices)}")
    tot = 0
    voice_files = []
    for d in voices:
        name = d.name
        got = [p for p in (d / f"{name}.vin", d / f"{name}8.vdb",
                           d / f"{name}16.vdb", d / f"{name}.vcf",
                           d / f"{name}.keys", d / f"{name}.ln",
                           d / f"{name}.prov.json") if p.exists()]
        s = sum(p.stat().st_size for p in got)
        stray = [p.name for p in d.iterdir() if p not in got]
        tot += s
        voice_files.extend(got)
        print(f"    {str(d.relative_to(REPO)):<40s} {len(got)} files "
              f"{human(s):>10s}"
              + (f"   ⚠ leaves {', '.join(stray[:3])}" if stray else ""))
    print(f"    {'':<40s} {human(tot):>19s} total")

    files = []
    ctot = 0
    for out in corpus:
        print(f"\n  DERIVED artifacts under {out.relative_to(REPO)}:")
        for sub in DERIVED_DIRS:
            p = out / sub
            if p.is_dir():
                s = tree_size(p)
                ctot += s
                files.append(p)
                print(f"    {sub + '/':<34s} {human(s):>10s}  (whole tree)")
        adir = out / "audio"
        if adir.is_dir():
            n_rvc = n_side = 0
            s_rvc = s_side = 0
            for f in adir.iterdir():
                if not f.is_file():
                    continue
                try:
                    sz = f.stat().st_size
                except OSError:
                    continue
                if f.name.startswith(RVC_PREFIX):
                    n_rvc += 1
                    s_rvc += sz
                    files.append(f)
                elif f.suffix in DERIVED_EXT:
                    n_side += 1
                    s_side += sz
                    files.append(f)
            ctot += s_rvc + s_side
            print(f"    audio/{RVC_PREFIX}*  {n_rvc:>7,d} files "
                  f"{human(s_rvc):>10s}  (converted renders)")
            print(f"    audio/*{'|'.join(sorted(DERIVED_EXT))[:0] or ''}"
                  f"[.fe .f0 .sp]  {n_side:>7,d} files {human(s_side):>10s}"
                  f"  ⭐ KEEPING every .wav that is not rvc_*")
    print(f"\n  derived total {human(ctot)}   grand total "
          f"{human(tot + ctot)}")

    # ⚠ EVERY PATH MUST BE IN THE BACKUP. Checked here rather than trusted,
    # because the manifest proves the copy matched the source at copy time and
    # this proves the specific thing about to be deleted is in it.
    # ⛔ HARD STOP: nothing under a protected root may ever be in the list.
    doomed = [str(x) for x in voice_files] + [str(x) for x in files]
    trespass = []
    for p in doomed:
        rel = os.path.relpath(p, str(REPO))
        for prot in PROTECTED_ROOTS:
            if rel == prot or rel.startswith(prot + os.sep):
                trespass.append(rel)
    if trespass:
        print(f"\n  ⛔⛔ {len(trespass):,} path(s) fall under a PROTECTED root "
              f"({', '.join(PROTECTED_ROOTS)}):", file=sys.stderr)
        for t in trespass[:10]:
            print(f"      {t}", file=sys.stderr)
        print("  refusing. This is a bug in the tool, not a config choice.",
              file=sys.stderr)
        return 1
    print(f"\n  protected roots untouched: {', '.join(PROTECTED_ROOTS)}")

    print("  checking each path is present in the backup...")
    missing = []
    for p in doomed:
        rel = os.path.relpath(p, str(REPO))
        if not os.path.exists(os.path.join(brepo, rel)):
            missing.append(rel)
    if missing:
        print(f"    ⛔ {len(missing):,} NOT IN THE BACKUP:")
        for m in missing[:10]:
            print(f"      {m}")
        print("\nrefusing to delete.", file=sys.stderr)
        return 1
    print(f"    ✅ all {len(doomed):,} paths present in {brepo}")

    if not a.apply:
        print("\n  report only -- re-run with --apply")
        return 0

    n = 0
    for p in voice_files:
        try:
            p.unlink()
            n += 1
        except OSError:
            pass
    for d in voices:
        try:
            if not any(d.iterdir()):
                d.rmdir()
        except OSError:
            pass
    for p in files:
        if p.is_dir():
            shutil.rmtree(p, ignore_errors=True)
        else:
            try:
                p.unlink()
            except OSError:
                pass
        n += 1
    print(f"\n  removed {n:,} paths ({human(tot + ctot)})")
    print(f"  kept: vendor voices, the pristine dirs, every source .wav and "
          f"its text,\n        reveng/spfy4/data/, and the whole engine tree.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
