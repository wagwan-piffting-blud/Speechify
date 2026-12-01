#!/usr/bin/env python3
"""Pack every shipped voice into a downloadable .zip and emit the catalog the
update manifest is built from.

    python installer/updates/pack_voices.py --out /home/wags/ctmp/spfy_voice_dist

Why per VOICE and not per language: a language bundle makes every rebuild of
one in-house voice a 383 MB download for en-US. Per voice it is 101 MB for the
voice that actually changed. The language bundles are still produced (--bundles)
because they are the pleasant way to install everything the first time; they
cost storage on the release and nothing else.

WHAT IS HASHED IS NOT WHAT IS PACKED. The catalog hashes only the files that
define the voice -- vin, vdb, vcf, and the pitch marks where a voice has them.
The zip also carries the vendor .xml, the README and voice.json, so fixing a
typo in a README cannot make five hundred people re-download 101 MB.

Zip layout is `<lang>/<id>/<file>`, so the whole thing unzips directly into
%USERPROFILE%\\Documents\\Speechify\\ and lands where the SAPI DLL scans.

Identity (display name, language) comes from stage_voices.py, which reads the
voice's own VCF -- imported rather than reimplemented so the web catalog and
the update catalog can never disagree about what a voice is called.
"""

import argparse
import hashlib
import json
import os
import sys
import zipfile
from concurrent.futures import ProcessPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "spfy" / "wasm" / "tools"))
from stage_voices import LANG_DIR, display_name, vcf_params   # noqa: E402

# Voices whose PAYLOAD is published but whose SOURCE is not in the repo.
#
# Paulina is the case this exists for: her 264 MB VDB is over GitHub's 100 MB
# per-file push limit, so `es-MX/paulina/` is gitignored and a CI runner never
# sees it. That is a limit on files pushed INTO the repo -- it says nothing
# about release assets, which are not git objects and may be up to 2 GB. So the
# zip publishes perfectly well; it just has to be packed on a machine that has
# the files (`--emit-external paulina`), and the entry carried forward here.
#
# Deliberately a committed file rather than "keep whatever the last catalog
# said": the hashes are then reviewable in a diff, and a voice that genuinely
# goes away is removed by editing this, not by hoping something notices.
# Mirrors spfy/wasm/external_voices.json, which solves the same problem for
# the web demo.
EXTERNAL = Path(__file__).resolve().parent / "external_voices.json"

try:
    from tqdm import tqdm
except ImportError:                      # CI images without it still work
    def tqdm(it, **kw):
        return it

CHUNK = 8 * 1024 * 1024


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fp:
        for block in iter(lambda: fp.read(CHUNK), b""):
            h.update(block)
    return h.hexdigest()


def voice_members(d, vid):
    """(hashed, extra) -- what identifies the voice, and what merely ships
    beside it.

    Every name is spelled out, never globbed, so a stray file in a voice
    folder cannot ship. The optional members are hashed because each one
    changes what the voice says: the pitch marks (Speechify 4 mode will not
    start without them), the 16 kHz bank (`--16k`, and SAPI when Speechify 2
    mode is on), the Speechify 2 mode model (`<id>.s215`: the mode is that
    model, and refuses to speak without it) and, with a model, its phrase
    rules (`<id>.s2r`, which the engine applies only when the model speaks).
    `.s2m-enable` is deliberately absent: whether the mode is on by default
    is the user's switch, not part of the voice. The old mode tables
    (.s2m .s2x .s2p .apat) are not packed: the engine no longer reads them.

    ⚠ The 16 kHz banks and the models are over GitHub's 100 MiB per-file
    limit (tom16.vdb 163 MiB, crysmara.s215 320 MiB) and live in Git LFS. A
    checkout made without LFS holds a ~130-byte pointer file in their place,
    which here counts as "not in this tree" (present). main() never repacks
    a voice whose published entry lists a member this tree lacks (see
    absent_members), so a runner either checks out with `lfs: true` and packs
    the whole voice, or carries the published zip forward.
    """
    hashed = [d / f"{vid}.vin", d / f"{vid}8.vdb", d / f"{vid}.vcf"]
    hashed += [p for p in optional_members(d, vid) if present(p)]
    extra = [p for p in (d / f"{vid}8.xml", d / "README.md") if p.is_file()]
    return hashed, extra


LFS_POINTER = b"version https://git-lfs.github.com/spec/"


def present(p):
    """The file itself is here: it exists and is not a Git LFS pointer."""
    p = Path(p)
    if not p.is_file():
        return False
    if p.stat().st_size > 1024:
        return True
    with open(p, "rb") as fp:
        return not fp.read(len(LFS_POINTER)) == LFS_POINTER


def optional_members(d, vid):
    opt = [d / f"{vid}8.pmindex", d / f"{vid}8.pmdata", d / f"{vid}16.vdb",
           d / f"{vid}.s215"]
    if present(d / f"{vid}.s215"):
        opt.append(d / f"{vid}.s2r")
    return opt


def absent_members(d, vid, ref):
    """Files the already-published entry `ref` lists, that are still part of
    a voice, and that this tree does not hold. Non-empty means this machine
    can only pack a lesser copy of the voice (a CI runner without the
    16 kHz bank or model, which are Git LFS files), so it must not pack it.

    A name that is no longer a member (a retired .s2m table) is not counted:
    dropping it is a real change to the voice, not a missing file. The phrase
    rules count only while the entry also lists a model.
    """
    listed = {f.get("name") for f in (ref or {}).get("files", [])}
    names = {f"{vid}.vin", f"{vid}8.vdb", f"{vid}.vcf", f"{vid}8.pmindex",
             f"{vid}8.pmdata", f"{vid}16.vdb", f"{vid}.s215"}
    if f"{vid}.s215" in listed:
        names.add(f"{vid}.s2r")
    return sorted(n for n in listed & names if not present(d / n))


def write_voice_json(d, entry, hashed):
    """Record what this voice is, beside the voice, so an installed copy can
    answer "which build am I?" without hashing 96 MB.

    Merges: `display`, `skip`, `default` and anything else a human put there
    are preserved -- stage_voices.py reads the same file.
    """
    path = d / "voice.json"
    doc = {}
    if path.is_file():
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
        except ValueError:
            doc = {}
    doc.update({
        "schema": 1,
        "id": entry["id"],
        "display": entry["display"],
        "lang": entry["lang"],
        "version": entry["version"],
        "files": [{"name": p.name,
                   "bytes": p.stat().st_size,
                   "sha256": h}
                  for p, h in zip(hashed, entry["_hashes"])],
    })
    path.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
    return path


def pack_one(job):
    """One voice: hash, stamp, zip. Runs in a worker process -- zlib on a
    96 MB VDB is the whole cost of this script."""
    d = Path(job["dir"])
    vid, lang, version = job["id"], job["lang"], job["version"]
    out = Path(job["out"])

    hashed, extra = voice_members(d, vid)
    hashes = [sha256_file(p) for p in hashed]

    entry = {
        "id": vid,
        "display": job["display"],
        "lang": lang,
        "version": version,
        "_hashes": hashes,
        "files": [{"name": p.name, "bytes": p.stat().st_size, "sha256": h}
                  for p, h in zip(hashed, hashes)],
    }
    if job["write_voice_json"]:
        vj = write_voice_json(d, entry, hashed)
        extra = extra + [vj]

    zip_path = out / f"{vid}-{version}.zip"
    tmp = zip_path.with_suffix(".zip.part")
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for p in hashed + extra:
            z.write(p, f"{lang}/{vid}/{p.name}")
    os.replace(tmp, zip_path)

    entry["zip"] = zip_path.name
    entry["zip_bytes"] = zip_path.stat().st_size
    entry["zip_sha256"] = sha256_file(zip_path)
    entry.pop("_hashes")
    return entry


def pack_bundle(job):
    """Every voice of one language in a single zip: the first-install path."""
    lang, version, out = job["lang"], job["version"], Path(job["out"])
    zip_path = out / f"{lang}-voices-{version}.zip"
    tmp = zip_path.with_suffix(".zip.part")
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for v in job["voices"]:
            d = Path(v["dir"])
            hashed, extra = voice_members(d, v["id"])
            vj = d / "voice.json"
            if vj.is_file():
                extra = extra + [vj]
            for p in hashed + extra:
                z.write(p, f"{lang}/{v['id']}/{p.name}")
    os.replace(tmp, zip_path)
    return {"lang": lang, "version": version, "zip": zip_path.name,
            "zip_bytes": zip_path.stat().st_size,
            "zip_sha256": sha256_file(zip_path),
            "voices": [v["id"] for v in job["voices"]]}


def pack_all_bundle(out, version, voices, external_zips):
    """Every voice of EVERY language in one zip: the "just give me all of it"
    download, and what the Android app offers as a single choice.

    ⚠ A VOICE WHOSE SOURCE IS NOT ON THIS MACHINE IS TAKEN FROM ITS OWN
    PUBLISHED ZIP, not skipped. Paulina is the case: her 264 MB VDB is over
    GitHub's per-file push limit, so `es-MX/paulina/` is gitignored and a CI
    runner never sees the files. But she does not change, and her per-voice
    zip is already on the release -- so CI downloads that one asset, and this
    unpacks it straight back into the bundle. The result is genuinely
    complete rather than complete-looking.

    `external_zips` maps voice id -> Path of an already-downloaded per-voice
    zip. Downloading is the CALLER's job: this is a packer, and giving it
    network access would make a failed publish ambiguous between "could not
    reach GitHub" and "could not read the disk".

    Returns None when a voice can be neither read nor recovered from a zip.
    Refusing is the point -- an incomplete archive named `all-voices` is worse
    than no archive at all, because nobody checks a name that confident.
    """
    zip_path = out / f"all-voices-{version}.zip"
    tmp = zip_path.with_suffix(".zip.part")
    included = []

    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for v in sorted(voices, key=lambda x: (x["lang"], x["id"])):
            vid, lang = v["id"], v["lang"]
            d = Path(v["dir"]) if v.get("dir") else None
            if d and d.is_dir():
                hashed, extra = voice_members(d, vid)
                vj = d / "voice.json"
                if vj.is_file():
                    extra = extra + [vj]
                for p in hashed + extra:
                    z.write(p, f"{lang}/{vid}/{p.name}")
                included.append(vid)
                continue

            src = external_zips.get(vid)
            if not src or not Path(src).is_file():
                print(f"  ! all-voices: {lang}/{vid} is neither on disk nor "
                      f"available as a downloaded zip. NOT building an "
                      f"'all-voices' archive that is missing a voice.")
                tmp.unlink(missing_ok=True)
                return None
            # Copy members across rather than nesting the zip. The published
            # per-voice zip already uses the <lang>/<id>/<file> layout this
            # bundle wants, so entries transfer name-for-name.
            with zipfile.ZipFile(src) as sz:
                for info in sz.infolist():
                    if info.is_dir():
                        continue
                    with sz.open(info) as fp:
                        z.writestr(info.filename, fp.read())
            included.append(vid)
            print(f"  + all-voices: {lang}/{vid} taken from {Path(src).name}")

    os.replace(tmp, zip_path)
    return {"version": version, "zip": zip_path.name,
            "zip_bytes": zip_path.stat().st_size,
            "zip_sha256": sha256_file(zip_path),
            "voices": sorted(included)}


ASSET_LIMIT = 2 * 1024 ** 3


def over_asset_limit(out, built, what):
    """GitHub refuses a release asset of 2 GiB or more, and it does so at
    upload time, after everything else was packed. A bundle that large is
    removed here and the published one kept."""
    if built["zip_bytes"] < ASSET_LIMIT:
        return False
    (Path(out) / built["zip"]).unlink(missing_ok=True)
    print(f"  ! {what}: {built['zip']} is {built['zip_bytes'] / 1024 ** 3:.2f} "
          f"GiB, over GitHub's 2 GiB release-asset limit. NOT published; "
          f"keeping the one already there.")
    print(f"::warning title=Bundle too large::{what} is over 2 GiB and was not published")
    return True


def discover(root, only):
    """The repo convention, same as stage_voices.py: <lang>/<id>/<id>.vin +
    <id>8.vdb + <id>.vcf. A voice appears here by existing."""
    found = []
    for lang_dir in sorted(p for p in Path(root).iterdir()
                           if p.is_dir() and LANG_DIR.match(p.name)):
        for d in sorted(x for x in lang_dir.iterdir() if x.is_dir()):
            vid = d.name
            if only and vid not in only:
                continue
            trip = [d / f"{vid}.vin", d / f"{vid}8.vdb", d / f"{vid}.vcf"]
            if not all(p.is_file() for p in trip):
                continue
            over = {}
            vj = d / "voice.json"
            if vj.is_file():
                try:
                    over = json.loads(vj.read_text(encoding="utf-8"))
                except ValueError:
                    print(f"  ! {vj} is not valid JSON; ignoring", file=sys.stderr)
            if over.get("skip"):
                print(f"  - {lang_dir.name}/{vid}: skipped by voice.json")
                continue
            params = vcf_params(trip[2])
            found.append({
                "id": vid,
                "dir": str(d),
                "lang": over.get("lang") or params.get("language") or lang_dir.name,
                "display": over.get("display") or display_name(params, vid),
                "notify": bool(over.get("notify", True)),
                "prev_version": over.get("version", ""),
                "stamped_files": over.get("files", []),
            })
    return found


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", default=str(REPO),
                    help="repo root holding the <lang>/<voice>/ tree")
    ap.add_argument("--out", required=True, help="directory to write zips into")
    ap.add_argument("--version", default=None,
                    help="calver stamped into new/changed voices "
                         "(default: today, UTC)")
    ap.add_argument("--voices", default="",
                    help="comma-separated ids; default is every voice found")
    ap.add_argument("--all-bundle", action="store_true",
                    help="also pack every voice of every language into one "
                         "all-voices-<version>.zip. A voice whose source is "
                         "not on this machine is taken from its published "
                         "per-voice zip; see --external-zip-dir.")
    ap.add_argument("--external-zip-dir", default="",
                    help="directory holding already-downloaded per-voice zips "
                         "for voices this machine cannot pack (Paulina). Used "
                         "only by --all-bundle. CI downloads them with "
                         "`gh release download`; this script never fetches.")
    ap.add_argument("--bundles", action="store_true",
                    help="also write one <lang>-voices-<version>.zip per language")
    ap.add_argument("--force", action="store_true",
                    help="repack even when the voice data is unchanged")
    ap.add_argument("--no-write-voice-json", action="store_true",
                    help="do not stamp voice.json into the source tree")
    ap.add_argument("--jobs", type=int, default=0,
                    help="worker processes (default: one per voice, capped at "
                         "the CPU count)")
    ap.add_argument("--emit-external", default="",
                    help="comma-separated ids to record in external_voices.json "
                         "after packing, for voices whose source is not in the "
                         "repo (paulina). Run this on a machine that HAS them; "
                         "commit the result and upload the zip once")
    ap.add_argument("--no-external", action="store_true",
                    help="ignore external_voices.json entirely")
    ap.add_argument("--list-carried", action="store_true",
                    help="pack nothing: print the zip name of every voice this "
                         "tree cannot pack (source absent, or lacking a file "
                         "its published entry lists), one per line. CI fetches "
                         "those zips for --all-bundle")
    args = ap.parse_args()

    version = args.version or datetime.now(timezone.utc).strftime("%Y.%m.%d")
    only = {v.strip() for v in args.voices.split(",") if v.strip()}
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    ext_doc = {}
    if not args.no_external and EXTERNAL.is_file():
        try:
            ext_doc = json.loads(EXTERNAL.read_text(encoding="utf-8"))
        except ValueError:
            print(f"  ! {EXTERNAL} is not valid JSON; ignoring", file=sys.stderr)

    voices = discover(args.root, only)
    if not voices:
        print("no voices found", file=sys.stderr)
        return 1

    # Reuse of an unchanged voice keeps its OLD version string. Bumping every
    # voice on every publish would be dishonest -- and the checker compares
    # hashes, so a version bump alone would tell nobody anything.
    prev, prev_doc = {}, {}
    cat_path = out / "voices.json"
    if cat_path.is_file():
        try:
            prev_doc = json.loads(cat_path.read_text(encoding="utf-8"))
            if not args.force:
                for e in prev_doc.get("voices", []):
                    prev[e["id"]] = e
        except ValueError:
            pass

    # A voice this tree holds only in part is not packed here. The 16 kHz
    # banks and the Speechify 2 models are Git LFS files (pointers on a runner),
    # so on a CI runner a voice published WITH them would otherwise be
    # repacked WITHOUT them and replace the complete one in the catalog.
    # --force does not override this: it cannot make the files appear.
    published = {e["id"]: e for e in prev_doc.get("voices", []) if "id" in e}
    ext_by_id = {e["id"]: e for e in ext_doc.get("voices", []) if "id" in e}
    #
    # The voice's own committed voice.json is the third witness, for a voice
    # packed locally but not yet published or recorded as external: there is
    # then nothing to carry forward, so it is left out, loudly.
    #
    # First of all, though, the tree speaks for itself: a member that is here
    # only as a Git LFS pointer (a checkout made without `lfs: true`) makes
    # the voice incomplete whether or not anything else has heard of it.
    carried, left_out = {}, set()
    for v in voices:
        vid = v["id"]
        d = Path(v["dir"])
        known = ext_by_id.get(vid) or published.get(vid)
        where = "this checkout has only Git LFS pointers for"
        gone = sorted(n for n in (f"{vid}16.vdb", f"{vid}.s215")
                      if (d / n).is_file() and not present(d / n))
        if not gone:
            for where, ref in (
                    ("external_voices.json lists", ext_by_id.get(vid)),
                    ("the published catalog lists", published.get(vid)),
                    ("its voice.json lists", {"files": v["stamped_files"]})):
                gone = absent_members(d, vid, ref)
                if gone:
                    break
            else:
                continue
        if known and known.get("zip"):
            carried[vid] = known
            if not args.list_carried:
                print(f"  ~ {v['lang']}/{vid}: {where} "
                      f"{', '.join(gone)}, not in this tree -- NOT repacked, "
                      f"{known['zip']} ({known.get('version', '?')}) carried "
                      f"forward")
        else:
            left_out.add(vid)
            if not args.list_carried:
                print(f"  ! {v['lang']}/{vid}: {where} "
                      f"{', '.join(gone)}, not in this tree, and no published "
                      f"zip exists to carry forward -- NOT packed. Pack it "
                      f"where the files are (a checkout with Git LFS).")
                print(f"::warning title=Voice left out::{vid} is incomplete "
                      f"in this tree and has no published zip")
    incomplete_langs = {v["lang"] for v in voices
                        if v["id"] in carried or v["id"] in left_out}
    voices = [v for v in voices
              if v["id"] not in carried and v["id"] not in left_out]

    if args.list_carried:
        on_disk = {v["id"] for v in voices}
        names = {ref.get("zip") for ref in carried.values()}
        names |= {e.get("zip") for e in ext_doc.get("voices", [])
                  if e.get("id") not in on_disk}
        for z in sorted(n for n in names if n):
            print(z)
        return 0

    jobs, reused = [], []
    for v in voices:
        old = prev.get(v["id"])
        if old and not args.force:
            hashed, _ = voice_members(Path(v["dir"]), v["id"])
            want = {p.name: (p.stat().st_size, None) for p in hashed}
            same = (len(old.get("files", [])) == len(want) and
                    all(f["name"] in want and f["bytes"] == want[f["name"]][0]
                        for f in old["files"]))
            if same and (out / old.get("zip", "")).is_file():
                # Sizes match and the zip is still there. Confirm with the
                # hashes before trusting it -- same size, different bytes is
                # exactly the case the whole feature exists to catch.
                if all(f["sha256"] == sha256_file(Path(v["dir"]) / f["name"])
                       for f in old["files"]):
                    old["display"] = v["display"]
                    old["notify"] = v["notify"]
                    reused.append(old)
                    print(f"  = {v['lang']}/{v['id']}: unchanged "
                          f"({old['version']})")
                    continue
        jobs.append({**v, "version": version, "out": str(out),
                     "write_voice_json": not args.no_write_voice_json})

    entries = list(reused)
    if jobs:
        workers = args.jobs or min(len(jobs), os.cpu_count() or 4)
        print(f"packing {len(jobs)} voice(s) with {workers} worker(s) "
              f"as version {version}")
        with ProcessPoolExecutor(max_workers=workers) as ex:
            futs = {ex.submit(pack_one, j): j for j in jobs}
            for f in tqdm(as_completed(futs), total=len(futs), unit="voice"):
                e = f.result()
                e["notify"] = futs[f]["notify"]
                entries.append(e)
                print(f"  + {e['lang']}/{e['id']}: {e['zip']} "
                      f"({e['zip_bytes'] / 1048576:.0f} MB)")

    # ⚠ --voices publishes a SUBSET; it does not delete the rest. The catalog
    # is the complete list, and make_manifest.py replaces the manifest's voices
    # array wholesale -- so an unmerged subset here would quietly remove every
    # other voice from update.json and stop notifying anyone about them.
    have = {e["id"] for e in entries}
    absent_ext_langs = set(incomplete_langs)
    for vid, ref in sorted(carried.items()):
        entries.append(ref)
        have.add(vid)
        absent_ext_langs.add(ref.get("lang", ""))
    if only:
        for vid, old in sorted(prev.items()):
            if vid not in have:
                entries.append(old)
                have.add(vid)
                print(f"  ~ {old.get('lang','?')}/{vid}: kept from the "
                      f"published catalog ({old.get('version','?')}) -- not "
                      f"selected by --voices")

    # Externals LAST, and only for ids nothing else supplied, so a voice that
    # has since been committed wins over its stale external entry. Not filtered
    # by --voices, for the same reason as above.
    for e in ext_doc.get("voices", []):
        if e.get("id") in have:
            continue
        entries.append(e)
        have.add(e["id"])
        absent_ext_langs.add(e.get("lang", ""))
        print(f"  ~ {e.get('lang','?')}/{e['id']}: carried forward from "
              f"external_voices.json ({e.get('version','?')}, "
              f"{e.get('zip','?')}) -- source not in this tree, NOT repacked")

    entries.sort(key=lambda e: (e["lang"], e["id"]))

    # Keyed by language, seeded with what is already published: "not asked to
    # rebuild" is not "there are none", and emitting an empty list would drop
    # every bundle from the manifest on the next publish. A rebuilt bundle
    # REPLACES its language's entry -- appending to a list left duplicates.
    by_bundle = {b["lang"]: b for b in prev_doc.get("bundles", []) if "lang" in b}

    if not args.bundles:
        if by_bundle:
            print(f"  ~ bundles: not rebuilt (--bundles not given); keeping "
                  f"the {len(by_bundle)} already published")
    elif only:
        # A bundle is "every voice of this language". It cannot be assembled
        # from a subset, so keep the published ones rather than replacing them
        # with something smaller wearing the same name.
        print("  ~ bundles: NOT rebuilt -- --voices selects a subset, so any "
              "bundle built now would be missing the rest. Keeping the "
              "published ones.")
    else:
        by_lang = {}
        for v in voices:
            by_lang.setdefault(v["lang"], []).append(v)

        # Same rule for a language whose source is only partly here: on a
        # runner that cannot see Paulina, an es-MX bundle would be Javier alone
        # -- still named es-MX-voices-*.zip, and wrong about it.
        for l in sorted(l for l in by_lang if l in absent_ext_langs):
            del by_lang[l]
            print(f"  ~ bundle {l}: NOT rebuilt -- an external voice of this "
                  f"language is not in this tree, so the bundle would be "
                  f"incomplete. Carrying the published one forward.")
        for b in ext_doc.get("bundles", []):
            if b.get("lang") in absent_ext_langs:
                by_bundle[b["lang"]] = b

        bjobs = [{"lang": l, "voices": vs, "version": version, "out": str(out)}
                 for l, vs in sorted(by_lang.items())]
        if bjobs:
            with ProcessPoolExecutor(max_workers=len(bjobs)) as ex:
                for f in as_completed([ex.submit(pack_bundle, j) for j in bjobs]):
                    b = f.result()
                    if over_asset_limit(out, b, f"bundle {b['lang']}"):
                        continue
                    by_bundle[b["lang"]] = b
                    print(f"  + bundle {b['lang']}: {b['zip']} "
                          f"({b['zip_bytes'] / 1048576:.0f} MB)")

    bundles = [by_bundle[k] for k in sorted(by_bundle)]

    # Record the entries CI will never be able to produce for itself. Written
    # after the bundles so a language holding an external voice carries its
    # complete bundle across too.
    if args.emit_external:
        want = {v.strip() for v in args.emit_external.split(",") if v.strip()}
        keep = [e for e in entries if e["id"] in want and "zip_sha256" in e]
        missing = want - {e["id"] for e in keep}
        if missing:
            print(f"--emit-external: not packed on this machine, so not "
                  f"recorded: {', '.join(sorted(missing))}", file=sys.stderr)
        if keep:
            langs = {e["lang"] for e in keep}
            # Entries already recorded for OTHER voices stay: recording one
            # more external voice must not drop Paulina.
            ids = {e["id"] for e in keep}
            keep = keep + [e for e in ext_doc.get("voices", [])
                           if e.get("id") not in ids]
            keep.sort(key=lambda e: (e.get("lang", ""), e["id"]))
            old_bundles = [b for b in ext_doc.get("bundles", [])
                           if b.get("lang") not in langs]
            EXTERNAL.write_text(json.dumps({
                "schema": 1,
                "_comment": "Voices whose payload is published as a release "
                            "asset but whose source is NOT in the repo (over "
                            "GitHub's 100 MB per-file push limit). "
                            "pack_voices.py merges these into the catalog when "
                            "it cannot find the files, and skips rebuilding "
                            "any language bundle that would be incomplete "
                            "without them. Regenerate with --emit-external on "
                            "a machine that has the voice; upload the zips to "
                            "the voices release once. No git-lfs involved: "
                            "release assets are not git objects.",
                "voices": keep,
                "bundles": sorted(
                    [b for b in bundles if b.get("lang") in langs] + old_bundles,
                    key=lambda b: b.get("lang", "")),
            }, indent=2) + "\n", encoding="utf-8")
            print(f"wrote {EXTERNAL} ({', '.join(e['id'] for e in keep)})")

    # Every voice, every language, one zip. Carried forward when not rebuilt,
    # for the same reason the language bundles are: "not asked to rebuild" is
    # not "there is none", and dropping the key would delete the asset's entry
    # from the catalog on the next publish.
    all_bundle = prev_doc.get("all")
    if args.all_bundle:
        if only:
            print("  ~ all-voices: NOT rebuilt -- --voices selects a subset, "
                  "so the archive would be missing the rest. Keeping the "
                  "published one.")
        else:
            ext_zips = {}
            if args.external_zip_dir:
                ezd = Path(args.external_zip_dir)
                # Match a downloaded zip to its voice by the catalog's own
                # record of the asset name, not by guessing from the filename.
                for e in list(ext_doc.get("voices", [])) + entries:
                    z = ezd / e.get("zip", "")
                    if e.get("zip") and z.is_file():
                        ext_zips.setdefault(e["id"], z)
            # `voices` holds what this tree can pack; externals and the voices
            # carried forward are absent from it, so add a dir-less stub for
            # each so pack_all_bundle can look them up in ext_zips and fail
            # loudly if one is missing.
            on_disk = {v["id"] for v in voices}
            want = list(voices) + [
                {"id": e["id"], "lang": e["lang"], "dir": None}
                for e in entries if e["id"] not in on_disk]
            built = pack_all_bundle(out, version, want, ext_zips)
            if built and not over_asset_limit(out, built, "all-voices"):
                all_bundle = built
                print(f"  + all-voices: {built['zip']} "
                      f"({built['zip_bytes'] / 1048576:.0f} MB, "
                      f"{len(built['voices'])} voices)")
    elif all_bundle:
        print("  ~ all-voices: not rebuilt (--all-bundle not given); keeping "
              "the published one")

    cat = {"schema": 1,
           "generated": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
           "voices": entries,
           "bundles": bundles}
    if all_bundle:
        cat["all"] = all_bundle
    cat_path.write_text(json.dumps(cat, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {cat_path} ({len(entries)} voice(s), {len(bundles)} bundle(s)"
          f"{', all-voices' if all_bundle else ''})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
