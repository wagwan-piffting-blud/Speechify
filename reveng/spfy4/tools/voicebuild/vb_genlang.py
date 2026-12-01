#!/usr/bin/env python3
"""Emit spfy/src/vb/vb_lang_enus.c -- the en-US language tables a VIN needs,
so a build no longer has to read them out of a donor voice.

What qualifies as a language table here is not a judgement call, it is a
measurement: a section is emitted only if it is BYTE-IDENTICAL across every
vendor voice on disk. Run with --check to assert that without writing.

Measured 2026-08-21 on jill (46 labels) and tom (47):

    name                            798 B  sha1 7e0e41842b   IDENTICAL
    start .. power_z              0 B each                   IDENTICAL
    lisp_initial_boundary_strength  21 B  sha1 add12e8bc2    IDENTICAL
    lisp_final_boundary_strength    21 B  sha1 add12e8bc2    IDENTICAL
    Syllable.stress                 21 B  sha1 add12e8bc2    IDENTICAL
    lisp_mod_tobi_accent            84 B  sha1 3626e99b8a    IDENTICAL
    lisp_mod_tobi_endtone           74 B  sha1 f152d3a1c4    IDENTICAL
    filename                    ~135 kB                      PER VOICE

⚠ `filename` is the one per-voice section and is NOT emitted -- the builder
already writes its own from the corpus.

⚠ The ccos `labl` ORDERING is per-voice (jill 46, tom 47, and tom inserts `dx`
after `ch` where jill appends it last), so it is a CHOICE rather than a shared
asset. jill's ordering is emitted as the default because every unit record we
have already written numbers `phone_center` and `phone_ctx` in it; changing it
renumbers a whole voice for no gain.

    py vb_genlang.py --check
    py vb_genlang.py --out ../../../spfy/src/vb/vb_lang_enus.c
"""
import argparse
import hashlib
import os
import struct
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, HERE)

import vb_vin as V      # noqa: E402
import vb_listen as L   # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

PER_VOICE = {"filename"}


def feat_sections(body):
    """-> [(key, count, raw_entries_bytes, whole_section_bytes)]."""
    out, p = [], 0
    while p + 2 <= len(body):
        kl = struct.unpack_from("<H", body, p)[0]
        key = body[p + 2:p + 2 + kl].decode("latin1")
        q = p + 2 + kl
        cnt = struct.unpack_from("<I", body, q)[0]
        q += 4
        start = q
        for _ in range(cnt):
            nl = struct.unpack_from("<H", body, q)[0]
            q += 2 + nl + 4
        out.append((key, cnt, body[start:q], body[p:q]))
        p = q
    return out


def ccos_labl(riff):
    body = riff.get(b"ccos")
    p = 0
    while p + 8 <= len(body):
        cid = body[p:p + 4]
        sz = struct.unpack_from("<I", body, p + 4)[0]
        if cid == b"labl":
            d = body[p + 8:p + 8 + sz]
            n = struct.unpack_from("<I", d, 0)[0]
            out, q = [], 4
            while q + 2 <= len(d) and len(out) < n:
                ln = struct.unpack_from("<H", d, q)[0]
                out.append(d[q + 2:q + 2 + ln].decode("latin1"))
                q += 2 + ln
            return out
        p += 8 + sz + (sz & 1)
    return []


def load(voice):
    riff = V.Riff(V.read_encoded(L.VOICES[voice] / f"{voice}.vin"))
    return feat_sections(riff.get(b"feat")), ccos_labl(riff)


def c_blob(name, data, per_line=16):
    lines = [f"static const uint8_t {name}[{len(data)}] = {{"]
    for i in range(0, len(data), per_line):
        chunk = data[i:i + per_line]
        lines.append("    " + "".join(f"0x{b:02x}, " for b in chunk).rstrip())
    lines.append("};")
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--voices", default="jill,tom")
    ap.add_argument("--ref", default="jill",
                    help="whose bytes are emitted (they are all the same)")
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--out")
    a = ap.parse_args()

    voices = [v.strip() for v in a.voices.split(",") if v.strip() in L.VOICES]
    if a.ref not in voices:
        raise SystemExit(f"--ref {a.ref} not among {voices}")
    data = {v: load(v) for v in voices}

    shared, mismatch = [], []
    ref_secs, ref_labl = data[a.ref]
    for key, cnt, raw, whole in ref_secs:
        if key in PER_VOICE:
            continue
        h = hashlib.sha1(whole).hexdigest()
        same = True
        for v in voices:
            other = {k: w for k, _c, _r, w in data[v][0]}
            if other.get(key) != whole:
                same = False
                mismatch.append((key, v))
        print(f"  {key:32s} {len(whole):7d} B  sha1 {h[:10]}  "
              f"{'IDENTICAL' if same else 'DIFFERS'}")
        if same:
            shared.append((key, whole))

    print(f"\n  {len(shared)} shared section(s) across {', '.join(voices)}; "
          f"{len(mismatch)} mismatch(es)")
    for key, v in mismatch:
        print(f"    ⛔ {key} differs on {v} -- it is NOT a language table")
    if mismatch:
        return 1
    if a.check:
        print("  CHECK: every non-filename feat section is shared")
        return 0
    if not a.out:
        print("  (nothing written; pass --out)")
        return 0

    blob = b"".join(w for _k, w in shared)
    names = ", ".join(k for k, _w in shared)
    labl = ref_labl
    src = []
    src.append("/* en-US language tables for the voice builder -- GENERATED,")
    src.append(" * do not hand-edit. Regenerate with")
    src.append(" * reveng/spfy4/tools/voicebuild/vb_genlang.py --out <this>.")
    src.append(" *")
    src.append(" * These are the parts of a VIN that are NOT speaker data, and")
    src.append(" * that is measured rather than asserted: every section below")
    src.append(" * is BYTE-IDENTICAL across " + ", ".join(voices) + ", two")
    src.append(" * voices that differ in unit-record version, label count and")
    src.append(" * label ordering. `filename` is the one per-voice section and")
    src.append(" * is deliberately absent -- the builder writes its own.")
    src.append(" *")
    src.append(" * Sections, in order: " + names)
    src.append(" */")
    src.append("")
    src.append('#include "vb_lang.h"')
    src.append("")
    src.append(c_blob("ENUS_FEAT", blob))
    src.append("")
    src.append("/* The ccos label ordering. Per-voice by nature -- jill carries")
    src.append(" * 46 and tom 47, and tom inserts `dx` after `ch` where jill")
    src.append(" * appends it last -- so this is a CHOICE, not a shared asset.")
    src.append(" * Every unit record already written numbers phone_center and")
    src.append(" * phone_ctx in this order; changing it renumbers a voice. */")
    src.append(f"static const char *const ENUS_LABL[{len(labl)}] = {{")
    for i in range(0, len(labl), 8):
        src.append("    " + " ".join(f'"{x}",' for x in labl[i:i + 8]))
    src.append("};")
    src.append("")
    src.append("const uint8_t *spfy_vb_lang_feat(size_t *n)")
    src.append("{")
    src.append("    *n = sizeof ENUS_FEAT;")
    src.append("    return ENUS_FEAT;")
    src.append("}")
    src.append("")
    src.append("const char *const *spfy_vb_lang_labl(size_t *n)")
    src.append("{")
    src.append("    *n = sizeof ENUS_LABL / sizeof ENUS_LABL[0];")
    src.append("    return ENUS_LABL;")
    src.append("}")
    src.append("")
    with open(a.out, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(src))
    print(f"  wrote {a.out}: {len(blob)} B of feat, {len(labl)} labels")
    return 0


if __name__ == "__main__":
    sys.exit(main())
