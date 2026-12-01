#!/usr/bin/env python3
"""Build a voice ARM by patching VIN fields — no corpus, no MFA, no RVC.

Two very different costs hide behind the word "rebuild":

    EXPENSIVE, needs the corpus       build_voice.ps1 — u-law re-encode, unit
                                      table, prsl pools, ckls/cklx anchors,
                                      mean, durt, the pool-derived join
                                      whitelist. Tens of minutes, and every
                                      gate has to be re-applied in order.
    CHEAP, needs only the VIN/VDB     the per-unit FIELDS and the CART leaves.
                                      Seconds to a few minutes, and the arm
                                      differs from its parent in exactly the
                                      byte columns you asked for.

Everything here is the second kind. The VDB is HARDLINKED, so an arm costs a
VIN plus a VCF rather than 170 MB, and the inventory is not merely identical —
it is the same blocks on disk.

⭐ VOICE-AGNOSTIC BY CONSTRUCTION. Nothing here names a voice: `vb_listen`
discovers any directory holding `<name>.vin`, and the positional/scale
reference is `--from-voice` (default tom, the template ours are patched into).
The same command builds a CRS-Tom arm as builds a Donna arm.

    # what shipped for Donna
    python vb_vinpatch.py --voice donnaslim --name crsmara \\
        --f0 acoustic --f0tr --set ABS_F0_WEIGHT=0.1

    # the same, for a future CRS Tom
    python vb_vinpatch.py --voice crstomraw --name crstom --f0 acoustic --f0tr

⚠ ORDER MATTERS AND IS FIXED HERE: f0 columns first, then f0tr, because the
CART leaves must be derived from the f0 bytes that will actually ship. Running
`vb_f0tr_apply` as a separate step BEFORE an f0 patch silently fits the leaves
to the old values.
"""
import argparse
import os
import shutil
import struct
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

from paths import REPO  # noqa: E402
import vb_vin as V      # noqa: E402
import vb_listen as L   # noqa: E402
from vb_f0patch import f0_columns           # noqa: E402
from vb_f0tr_apply import recompute_f0tr    # noqa: E402
from vcf_variant import write_variant       # noqa: E402

sys.path.insert(0, str(REPO / "reveng"))
import build_voice_pipeline as BP  # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass


def link_or_copy(src, dst):
    if os.path.exists(dst):
        os.remove(dst)
    try:
        os.link(src, dst)
        return "hardlink"
    except OSError:
        shutil.copy2(src, dst)
        return "copy"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--voice", required=True, help="parent arm")
    ap.add_argument("--name", required=True, help="new arm")
    ap.add_argument("--out", default=None,
                    help="parent dir (default: beside the source voice)")
    ap.add_argument("--f0", default=None,
                    choices=("acoustic", "positional", "hybrid"),
                    help="rewrite f0_start/end/mid")
    ap.add_argument("--from-voice", dest="src", default="tom",
                    help="scale/positional reference (default tom)")
    ap.add_argument("--f0tr", action="store_true",
                    help="recompute f0tr CART leaves from this arm's units")
    ap.add_argument("--f0tr-min", type=int, default=50)
    ap.add_argument("--drop-anchors", default=None,
                    help="⭐ JSON from `vb_anchoraudit.py --emit-anchors`: "
                         "remove named ckls records and rebuild cklx, WITHOUT "
                         "touching prsl. For a recording paired with the wrong "
                         "text the phone labels are still right -- the audio is "
                         "good inventory and only the word tokens are somebody "
                         "else's, so dropping the units would throw away "
                         "material to fix a labelling bug")
    ap.add_argument("--drop-uids", default=None,
                    help="JSON from vb_worduids.py: withhold these units from "
                         "preselection AND the anchors")
    ap.add_argument("--set", action="append", default=[], metavar="KEY=VALUE",
                    help="VCF override; repeatable")
    ap.add_argument("--workers", type=int,
                    default=min(24, (os.cpu_count() or 8)))
    a = ap.parse_args()

    src_dir = L.VOICES.get(a.voice)
    if src_dir is None:
        print(f"{a.voice}: not found. have: {', '.join(sorted(L.VOICES))}")
        return 2

    raw_bytes = V.read_encoded(src_dir / f"{a.voice}.vin")
    riff = V.Riff(raw_bytes)
    ver, ud = V.unit_version(riff)
    lay = V.UNIT_LAYOUT[ver]
    stride = lay["size"]
    n = len(ud) // stride
    raw = np.frombuffer(ud, dtype=np.uint8,
                        count=n * stride).reshape(n, stride).copy()
    before = raw.copy()
    print(f"{a.voice} -> {a.name}: v{ver}, {n:,} units")

    if a.f0:
        cols = f0_columns(a.voice, a.f0, src=a.src, workers=a.workers)
        raw[:, lay["f0"]:lay["f0"] + 3] = cols

    f0tr_new = None
    if a.f0tr:
        f0tr_old = riff.get(b"f0tr")
        if not f0tr_old:
            print("  ⚠ no f0tr chunk; skipping")
        else:
            uf = BP.load_unit_features(bytes(raw_bytes))
            # ⚠ f0_start from the PATCHED array, not from disk.
            f0tr_new, _k = recompute_f0tr(f0tr_old, uf, raw[:, lay["f0"]],
                                          a.f0tr_min)

    changed = sorted(np.where((raw != before).any(axis=0))[0].tolist())
    print(f"  unit byte columns changed: {changed or 'none'}")

    if a.drop_anchors:
        import json
        from collections import defaultdict
        import vb_ckls as CK
        j = json.load(open(a.drop_anchors, encoding="utf-8"))
        bad = {(g, t, int(s), int(e)) for g, t, s, e in j["anchors"]}
        print(f"  anchors: {len(bad):,} records to drop from "
              f"{os.path.basename(a.drop_anchors)}")
        cb, xb = riff.get(b"ckls"), riff.get(b"cklx")
        if cb and xb:
            new_ckls, n_a = [], 0
            for name, recs in CK.decode_ckls(cb):
                kept = [r for r in recs
                        if (name, r[0], r[1], r[2]) not in bad]
                n_a += len(recs) - len(kept)
                new_ckls.append((name, kept))
            # Postings are POSITIONS in the record list, so every one after a
            # removal shifts; rebuild rather than filter.
            new_cklx = []
            for name, recs in new_ckls:
                post = defaultdict(list)
                for i, (text, _ss, _se, _fn) in enumerate(recs):
                    post[text].append(i)
                new_cklx.append((name, dict(post)))
            cbytes = CK.encode_ckls(new_ckls)
            rt = CK.decode_ckls(cbytes)
            if not all(x == y for (_g1, ra), (_g2, rb) in zip(rt, new_ckls)
                       for x, y in zip(ra, rb)):
                print("    ⚠ ckls round-trip DISAGREES; refusing to write")
                return 1
            assert riff.set(b"ckls", cbytes)
            assert riff.set(b"cklx", CK.encode_cklx(new_cklx))
            print(f"    {n_a:,} anchor records removed, cklx rebuilt, "
                  f"round-trip OK; prsl UNTOUCHED")

    if a.drop_uids:
        import json
        from collections import defaultdict
        import vb_prsl as P
        import vb_ckls as CK
        j = json.load(open(a.drop_uids, encoding="utf-8"))
        gated = set(j["uids"] if isinstance(j, dict) else j)
        print(f"  gate: {len(gated)} uids from {os.path.basename(a.drop_uids)}")

        # ⭐ BOTH PATHS OR NEITHER. Anchors BYPASS preselection
        # (spfy_synth.c:5104), so filtering prsl alone is the half-gate that
        # produced four separate "the fix did nothing" results.
        blob = riff.get(b"prsl")
        if blob:
            newg, n_c, n_g = [], 0, 0
            for key, cands in P.decode_prsl(blob):
                keep = tuple(u for u in cands if u not in gated)
                n_c += len(cands) - len(keep)
                if cands and not keep:
                    # Dropping the KEY lets the engine fall through to the
                    # wide (92,c,92) group — real audio of the right phone —
                    # rather than keeping a unit we just judged unfit.
                    n_g += 1
                    continue
                newg.append((key, keep))
            assert riff.set(b"prsl", P.encode_prsl(newg))
            print(f"    prsl: {n_c:,} candidate entries removed, "
                  f"{n_g} group(s) emptied and dropped")

        cb = riff.get(b"ckls")
        xb = riff.get(b"cklx")
        if cb and xb:
            new_ckls, n_a = [], 0
            for name, recs in CK.decode_ckls(cb):
                kept = [r for r in recs
                        if not any(r[1] <= u <= r[2] for u in gated)]
                n_a += len(recs) - len(kept)
                new_ckls.append((name, kept))
            # Postings are POSITIONS in the record list, so they cannot be
            # filtered — they must be rebuilt, exactly as vb_build1 does.
            new_cklx = []
            for name, recs in new_ckls:
                post = defaultdict(list)
                for i, (text, _ss, _se, _fn) in enumerate(recs):
                    post[text].append(i)
                new_cklx.append((name, dict(post)))
            cbytes = CK.encode_ckls(new_ckls)
            rt = CK.decode_ckls(cbytes)
            same = all(x == y for (_g1, ra), (_g2, rb) in zip(rt, new_ckls)
                       for x, y in zip(ra, rb))
            if not same:
                print("    ⚠ ckls round-trip DISAGREES; refusing to write")
                return 1
            assert riff.set(b"ckls", cbytes)
            assert riff.set(b"cklx", CK.encode_cklx(new_cklx))
            print(f"    anchors: {n_a:,} dropped for containing a gated unit; "
                  f"cklx postings rebuilt, ckls round-trip OK")

    unit = riff.get(b"unit")
    subs = V.split_chunks(unit, 0, len(unit))
    assert riff.set(b"unit", V.join_chunks(
        [(t, raw.tobytes() if t == b"data" else b, p) for t, b, p in subs]))
    if f0tr_new is not None:
        assert riff.set(b"f0tr", f0tr_new)

    # ⚠ THE RIFF HEADER'S DECLARED SIZE. `vb_vin.Riff` writes it verbatim on
    # purpose (tom.vin declares 8 bytes fewer than it has, and round-tripping
    # must not "fix" that). Field patches keep every chunk the same size so it
    # never mattered — but the uid gate SHRINKS prsl/ckls/cklx, and leaving the
    # header alone produced
    #     vin: RIFF size 69472310 overruns file (69471780 bytes)
    # and a voice that would not load at all.
    #
    # ⛔⛔ `riff.declared += delta` WAS THE FIX AND IT NOW DOUBLE-APPLIES.
    # `Riff.set()` recomputes `declared` itself whenever a body length changes
    # (added later, for the ccos splice), so shifting it again subtracted the
    # shrink twice: a 93,457,014-byte VIN declared 86,997,940 and the engine
    # answered `error loading voice: format error`. Set it from the bytes that
    # were actually produced, carrying forward whatever skew the SOURCE had, so
    # this is idempotent no matter what `set()` does.
    orig_declared = struct.unpack_from("<I", raw_bytes, 4)[0]
    skew = orig_declared + 8 - len(raw_bytes)
    new_bytes = riff.to_bytes()
    want = len(new_bytes) - 8 + skew
    if riff.declared != want:
        print(f"  RIFF size {len(new_bytes) - len(raw_bytes):+d} bytes -> "
              f"declared {want:,}"
              + (f" (source skew {skew:+d} preserved)" if skew else ""))
        riff.declared = want
        new_bytes = riff.to_bytes()

    outdir = os.path.join(a.out or str(src_dir.parent), a.name)
    os.makedirs(outdir, exist_ok=True)
    V.write_encoded(os.path.join(outdir, f"{a.name}.vin"), new_bytes)

    how = link_or_copy(str(src_dir / f"{a.voice}8.vdb"),
                       os.path.join(outdir, f"{a.name}8.vdb"))
    vcf_src = src_dir / f"{a.voice}.vcf"
    vcf_dst = os.path.join(outdir, f"{a.name}.vcf")
    params = {}
    for kv in a.set:
        if "=" not in kv:
            print(f"--set wants KEY=VALUE, got {kv!r}")
            return 2
        k, v = kv.split("=", 1)
        params[k.strip()] = v.strip()
    if params:
        write_variant(vcf_src, vcf_dst, params)
        print(f"  VCF: " + ", ".join(f"{k}={v}" for k, v in params.items()))
    else:
        link_or_copy(str(vcf_src), vcf_dst)
    keys = src_dir / f"{a.voice}.keys"
    if keys.is_file():
        link_or_copy(str(keys), os.path.join(outdir, f"{a.name}.keys"))

    # Readback: prove the arm differs where claimed and nowhere else.
    L.VOICES = L.discover()
    chk = V.Riff(V.read_encoded(os.path.join(outdir, f"{a.name}.vin")))
    _v2, ud2 = V.unit_version(chk)
    raw2 = np.frombuffer(ud2, dtype=np.uint8,
                         count=n * stride).reshape(n, stride)
    back = sorted(np.where((raw2 != before).any(axis=0))[0].tolist())
    ok = (back == changed)
    print(f"  readback: {back or 'none'}  "
          f"{'OK' if ok else '⚠ DISAGREES WITH THE WRITE'}")
    vdb_mb = os.path.getsize(src_dir / f"{a.voice}8.vdb") / 1e6
    vin_mb = os.path.getsize(os.path.join(outdir, f"{a.name}.vin")) / 1e6
    print(f"  cost: {vin_mb:.0f} MB VIN + a VCF; the {vdb_mb:.0f} MB VDB is a "
          f"{how}")
    print(f"\n-> {outdir}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
