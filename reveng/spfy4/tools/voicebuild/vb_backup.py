#!/usr/bin/env python3
"""Mirror the whole working set somewhere safe, then PROVE the copy is good.

⚠⚠ A BACKUP THAT HAS NEVER BEEN READ BACK IS A HOPE, NOT A BACKUP. This is the
gate in front of clearing the voice trees, so it does not stop at "robocopy
said 0 errors": it walks both sides, hashes every file with SHA-256, and
reports missing, extra and MISMATCHED separately. Exit code is nonzero unless
the copy is provably identical.

Follows `generate_source_archive.bat`'s two rules -- write OUTSIDE the tree
being protected, and verify by reading back -- but mirrors rather than tars,
because 76 GB of voice material verifies file-by-file and resumes, while a
single archive has to be decompressed whole to check one byte.

    py vb_backup.py --dest "%USERPROFILE%\\SPFY_BACKUP_20260816" --run
    py vb_backup.py --dest ... --verify-only
"""
import argparse
import hashlib
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

# (name under dest, source root). Everything the project cannot regenerate,
# plus the things it can -- the point of this run is that nothing is lost.
ROOTS = [
    ("repo", r"/home/wags/Documents/Speechify"),
    ("crs", r"/mnt/d/__crs"),
    ("android", r"/mnt/d/Android/Spfy"),
    # ⚠ NOT under the repo and easy to miss: the aligner's working set, which
    # holds `mara_voice_wavs` and `mara_voice_wavs_rerec` alongside the
    # corpora and pretrained models. Nothing in `vb_reset.py` touches it, but
    # "back up everything first" means everything.
    ("mfa", r"/home/wags/Documents/MFA"),
]
# Skipped only where the content is a byte-for-byte derivative of something
# else in the same copy, or a lock/cache that cannot be restored anyway.
SKIP_DIRS = {"__pycache__", ".pytest_cache", "node_modules"}


def walk(root):
    """-> {relpath: size}"""
    out = {}
    for dp, dns, fns in os.walk(root):
        dns[:] = [d for d in dns if d not in SKIP_DIRS]
        for fn in fns:
            p = os.path.join(dp, fn)
            try:
                out[os.path.relpath(p, root).replace("\\", "/")] = \
                    os.path.getsize(p)
            except OSError:
                pass
    return out


def sha(path):
    h = hashlib.sha256()
    try:
        with open(path, "rb", buffering=0) as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
    except OSError as e:
        return f"ERR:{e.errno}"
    return h.hexdigest()


def hash_all(root, rels, workers):
    def one(r):
        return r, sha(os.path.join(root, r.replace("/", os.sep)))
    with ThreadPoolExecutor(max_workers=workers) as ex:
        return dict(ex.map(one, rels))


def human(n):
    for u in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or u == "TB":
            return f"{n:,.1f} {u}"
        n /= 1024.0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dest", required=True)
    ap.add_argument("--run", action="store_true", help="do the copy")
    ap.add_argument("--verify-only", action="store_true")
    ap.add_argument("--workers", type=int, default=16)
    ap.add_argument("--roots", default=None,
                    help="comma list of root NAMES to limit to")
    a = ap.parse_args()

    roots = ROOTS
    if a.roots:
        want = {x.strip() for x in a.roots.split(",")}
        roots = [r for r in ROOTS if r[0] in want]

    print(f"destination: {a.dest}")
    for name, src in roots:
        if not os.path.isdir(src):
            print(f"  ⚠ MISSING SOURCE {src} -- refusing to continue",
                  file=sys.stderr)
            return 2
        print(f"  {name:<8s} <- {src}")

    if a.run and not a.verify_only:
        os.makedirs(a.dest, exist_ok=True)
        for name, src in roots:
            dst = os.path.join(a.dest, name)
            print(f"\n=== robocopy {name}")
            t0 = time.time()
            cmd = ["robocopy", src, dst, "/MIR", "/MT:32", "/R:1", "/W:1",
                   "/NFL", "/NDL", "/NP", "/NJH"]
            for d in sorted(SKIP_DIRS):
                cmd += ["/XD", d]
            pr = subprocess.run(cmd, capture_output=True)
            # ⚠ ROBOCOPY'S EXIT CODE IS A BITMASK, NOT A STATUS. 0-7 are
            # success (1 = files copied, 2 = extras, 4 = mismatched); 8 and
            # above are real failures. Treating nonzero as failure here would
            # abort every healthy run.
            rc = pr.returncode
            print(pr.stdout.decode("utf-8", "replace").strip()[-600:])
            print(f"  rc={rc} ({'OK' if rc < 8 else 'FAILED'})  "
                  f"{time.time()-t0:,.0f}s")
            if rc >= 8:
                print("  ⛔ robocopy reported a real failure", file=sys.stderr)
                return 1

    print("\n=== VERIFY (hash both sides)")
    bad_total = 0
    lines = []
    for name, src in roots:
        dst = os.path.join(a.dest, name)
        t0 = time.time()
        s_files = walk(src)
        d_files = walk(dst)
        missing = sorted(set(s_files) - set(d_files))
        extra = sorted(set(d_files) - set(s_files))
        common = sorted(set(s_files) & set(d_files))
        size_bad = [r for r in common if s_files[r] != d_files[r]]
        print(f"\n  {name}: {len(s_files):,} files, "
              f"{human(sum(s_files.values()))} at source")
        print(f"    missing in copy {len(missing):,}   extra {len(extra):,}   "
              f"size differs {len(size_bad):,}")
        print(f"    hashing {len(common):,} files ({a.workers} threads)...")
        hs = hash_all(src, common, a.workers)
        hd = hash_all(dst, common, a.workers)
        mism = [r for r in common if hs[r] != hd[r]]
        err = [r for r in common if str(hs[r]).startswith("ERR")
               or str(hd[r]).startswith("ERR")]
        print(f"    ⛔ HASH MISMATCH {len(mism):,}   unreadable {len(err):,}"
              f"   {time.time()-t0:,.0f}s")
        for r in (missing[:5] + mism[:5] + err[:5]):
            print(f"      {r}")
        bad_total += len(missing) + len(size_bad) + len(mism) + len(err)
        lines.append(f"{name}\t{len(s_files)}\t{sum(s_files.values())}\t"
                     f"{len(missing)}\t{len(mism)}\t{len(err)}")

    # ⚠ MERGE, DO NOT OVERWRITE. A later `--roots mfa` pass would otherwise
    # replace a manifest covering repo+crs+android with one covering mfa
    # alone, and `vb_reset.py` reads this file to decide whether deleting is
    # safe -- so a partial rewrite would silently narrow the safety check.
    man = os.path.join(a.dest, "BACKUP_MANIFEST.txt")
    rows = {}
    if os.path.isfile(man):
        with open(man, encoding="utf-8") as f:
            f.readline()
            for line in f:
                p = line.rstrip("\n").split("\t")
                if len(p) >= 6:
                    rows[p[0]] = line.rstrip("\n")
    for ln in lines:
        rows[ln.split("\t")[0]] = ln
    with open(man, "w", encoding="utf-8") as f:
        f.write("root\tfiles\tbytes\tmissing\tmismatch\tunreadable\n")
        for k in sorted(rows):
            f.write(rows[k] + "\n")
    print(f"\n  manifest -> {man}  ({len(rows)} root(s) recorded)")

    if bad_total:
        print(f"\n⛔ BACKUP IS NOT VERIFIED: {bad_total:,} problem(s). "
              f"DO NOT DELETE ANYTHING.", file=sys.stderr)
        return 1
    print("\n✅ every file present, same size, same SHA-256. Safe to proceed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
