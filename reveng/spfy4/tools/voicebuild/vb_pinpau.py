#!/usr/bin/env python3
r"""Give a voice the dedicated boundary silence unit the engine PINS to.

⭐ THE BUG THIS FIXES IS NOT A PRESELECTION MISS. `spfy_synth.c:3883` hands a
phrase's first and last half-phone a pool of exactly ONE unit -- index 0 at the
front and index n_units-1 at the back:

    pin_uid = (hp == 0) ? 0u : (v->units.n_units - 1u);

measured on the engine's own prsl_slot records over 983 phrases and five vendor
voices with ZERO exceptions. Every vendor voice puts a recording-boundary pau
at both indices, with the 255 sentinel on the missing side. Ours put a pau at
index 0 and a SPEECH PHONE at index n_units-1, because the alphabetically last
recording does not end in silence:

    jill      pau  -66.3 dB rel        crsmara   s    -15.9 dB rel
    tom       pau                      crsmara2  er    -3.3 dB rel
                                       crstom    z    -3.4 dB rel
                                       crstom2   ix   -1.5 dB rel

`loud 1.000` on all four: the whole unit is above 5% of speech level. That is
the click heard at the end of every phrase, and no amount of pau POOL work can
touch it -- the pinned slot never consults the pool.

⛔ WHY THIS OVERWRITES INSTEAD OF APPENDING. Appending a unit is the obvious
fix and it is unsafe. Our voices have n_rows == n_units EXACTLY, so a unit at
index n_units makes the join-cost probe read rows[n_units] -- one u32 past the
array. Our hash.c returns SPFY_E_OOB; SWIttsUSel.dll+0xb7e6 has no bounds check
and reads the memory. The vendors carry huge slack (jill n_rows-n_units =
+375,059) and never hit it. Overwriting keeps every table length identical, so
nothing else in the container can go out of step.

The overwritten unit is removed from the 3-4 prsl groups that list it, so the
boundary pin becomes its ONLY route and no ordinary slot can be handed silence.

⛔ AND NOT THE QUIETEST DONOR. Selecting pau units on RMS already shipped once
and picked the ElevenLabs renders' DIGITAL SILENCE: -56.8 dB measured, better
than jill's -43.5, and it gated the noise floor off at every pause. A donor is
right when its floor MATCHES the bed the neighbouring speech carries, so this
rejects digital zero outright and aims at a level rather than minimising one.

    py vb_pinpau.py --voice crsmara2 --dry-run
    py vb_pinpau.py --voice crsmara2
    py vb_pinpau.py --self-test

SPDX-License-Identifier: GPL-3.0-or-later
"""
import argparse
import audioop
import os
import shutil
import struct
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, HERE)

import vb_vin as V                                        # noqa: E402
import vb_prsl as P                                       # noqa: E402
import vb_listen as L                                     # noqa: E402
from vb_addrcheck import read_indx                        # noqa: E402
from vb_build1 import phone_index                         # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

ENV_W = 40
SENTINEL = 255


# --------------------------------------------------------------------------
# container access


def load_vin(path):
    vin = V.Riff(V.read_encoded(path))
    ver, ud = V.unit_version(vin)
    if ver not in V.UNIT_FIELDS:
        raise SystemExit(f"unit version {ver} has no field map")
    V.check_field_map(ver)
    return vin, ver, bytearray(ud)


def store_units(vin, ud):
    """Put the unit payload back inside the nested {vers,data} container."""
    sub = V.split_chunks(vin.get(b"unit"), 0, len(vin.get(b"unit")))
    out = []
    for tag, body, pad in sub:
        out.append((tag, bytes(ud), pad) if tag == b"data" else
                   (tag, body, pad))
    vin.set(b"unit", V.join_chunks(out))


def prsl_groups(blob):
    """[(key, n_cand, byte_offset_of_candidates)] -- spfy_prsl_load's layout."""
    n_g = struct.unpack_from("<I", blob, 0)[0]
    out, p = [], 4
    for _ in range(n_g):
        n, key = struct.unpack_from("<II", blob, p)
        p += 8
        out.append((key, n - 1, p))
        p += (n - 1) * 4
    return out


def prsl_drop_uid(blob, uid):
    """Rebuild the prsl chunk with `uid` removed from every group."""
    groups = prsl_groups(blob)
    arr = np.frombuffer(blob, dtype="<u4")
    parts = [struct.pack("<I", len(groups))]
    n_hit = n_removed = 0
    for key, n_c, off in groups:
        c = arr[off // 4: off // 4 + n_c]
        keep = c[c != uid] if n_c else c
        if keep.size != n_c:
            n_hit += 1
            n_removed += n_c - keep.size
        parts.append(struct.pack("<II", keep.size + 1, key))
        parts.append(keep.astype("<u4").tobytes())
    return b"".join(parts), n_hit, n_removed


# --------------------------------------------------------------------------
# donor measurement


def unit_arrays(ud, ver, vin):
    off = dict((f[0], f[1]) for f in V.UNIT_FIELDS[ver])
    stride = V.UNIT_LAYOUT[ver]["size"]
    n = len(ud) // stride
    raw = np.frombuffer(bytes(ud), dtype=np.uint8,
                        count=n * stride).reshape(n, stride)

    def u16(f):
        return (raw[:, off[f]].astype(np.int64)
                | (raw[:, off[f] + 1].astype(np.int64) << 8))

    l2f = P.labl_to_feat(vin)
    lut = np.arange(256, dtype=np.int64)
    for k, v in l2f.items():
        lut[k] = v
    names = phone_index(vin.get(b"feat"))
    return dict(n=n, stride=stride, off=off, raw=raw,
                fi=u16("file_idx"), lp=u16("local_pos"), dl=u16("dur_like"),
                feat=lut[raw[:, off["phone_center"]].astype(np.int64)],
                pau_feat=names.get("pau"), l2f=l2f,
                f2n={v: k for k, v in names.items()})


def measure_unit(pcm, p95, s, n):
    e = min(s + n, pcm.size)
    if e - s < 160:
        return None
    seg = pcm[s:e]
    env = np.sqrt(np.convolve(seg * seg, np.ones(ENV_W) / ENV_W, mode="same"))
    rms = float(np.sqrt((seg ** 2).mean()))
    floor = float(np.percentile(env, 10))
    edge = ENV_W * 2
    # A donor is spliced at both ends, so a bed that is steady in the middle
    # and ramps at an edge is worse than a slightly louder one that is flat.
    mid = float(np.median(env[edge:-edge])) if env.size > 4 * edge else \
        float(np.median(env))
    e0 = float(np.median(env[:edge]))
    e1 = float(np.median(env[-edge:]))
    tilt = max(abs(e0 - mid), abs(e1 - mid)) / max(mid, 1e-9)
    return dict(rel=20 * np.log10(max(rms, 1e-9) / p95),
                peak=20 * np.log10(max(float(np.abs(seg).max()), 1e-9) / p95),
                floor=20 * np.log10(max(floor, 1e-13) / p95),
                crest=20 * np.log10(max(float(np.abs(seg).max()), 1e-9)
                                    / max(rms, 1e-9)),
                tilt=tilt,
                loud=float(np.mean(env > 0.05 * p95)),
                abs_rms=20 * np.log10(max(rms, 1e-9) / 32768.0))


def pick_donor(U, indx, data, a, rng):
    starts = [o for o, _ in indx]
    n_rec = len(indx) - 1
    cand = np.flatnonzero((U["feat"] == U["pau_feat"])
                          & (U["fi"] < n_rec)
                          & (U["dl"] >= a.min_ms) & (U["dl"] <= a.max_ms))
    print(f"  {cand.size:,} pau units of {a.min_ms}-{a.max_ms} ms to draw from")
    if cand.size == 0:
        return None, []
    rng.shuffle(cand)

    cache, rows = {}, []
    n_dead = n_short = 0
    for u in cand:
        if len(rows) >= a.sample:
            break
        f = int(U["fi"][u])
        if f not in cache:
            s0, s1 = int(starts[f]), int(starts[f + 1])
            pcm = np.frombuffer(audioop.ulaw2lin(bytes(data[s0:s1]), 2),
                                dtype="<i2").astype(np.float64)
            if pcm.size < 1600:
                cache[f] = None
            else:
                env = np.sqrt(np.convolve(pcm * pcm,
                                          np.ones(ENV_W) / ENV_W, mode="same"))
                cache[f] = (pcm, float(np.percentile(env, 95)))
        got = cache[f]
        if not got or got[1] <= 0:
            continue
        m = measure_unit(got[0], got[1], int(U["lp"][u]) * 8,
                         int(U["dl"][u]) * 8)
        if m is None:
            n_short += 1
            continue
        if m["floor"] < a.min_floor:
            n_dead += 1
            continue
        m["uid"] = int(u)
        m["rec"] = f
        m["ms"] = int(U["dl"][u])
        rows.append(m)

    print(f"  measured {len(rows):,} (rejected {n_dead:,} as DIGITAL SILENCE "
          f"below {a.min_floor:.0f} dB, {n_short:,} too short)")
    if not rows:
        return None, []
    lv = np.array([r["rel"] for r in rows])
    print(f"  their level: p10 {np.percentile(lv, 10):.1f}  "
          f"p50 {np.median(lv):.1f}  p90 {np.percentile(lv, 90):.1f} dB rel")

    def score(r):
        return (abs(r["rel"] - a.target_rel)
                + a.w_tilt * min(r["tilt"], 4.0)
                + a.w_crest * max(0.0, r["crest"] - 12.0))

    rows.sort(key=score)
    return rows[0], rows


# --------------------------------------------------------------------------
# the patch


def describe(tag, rec, U, indx, data, ver):
    ctx = struct.unpack("<4B", rec["phone_ctx"])

    def nm(c):
        return "SENT" if c == SENTINEL else \
            U["f2n"].get(U["l2f"].get(c, c), f"?{c}")

    cn = U["f2n"].get(U["l2f"].get(rec["phone_center"],
                                   rec["phone_center"]), "?")
    stem = indx[rec["file_idx"]][1].split("~")[0] \
        if rec["file_idx"] < len(indx) - 1 else f"?{rec['file_idx']}"
    print(f"  {tag}: phone {cn!r} half {rec['is_first_half']} "
          f"{rec['dur_like']} ms  ctx [{', '.join(nm(c) for c in ctx)}]")
    print(f"      file_idx {rec['file_idx']} ({stem}) local_pos "
          f"{rec['local_pos']}")
    m = None
    if rec["file_idx"] < len(indx) - 1:
        s0, s1 = indx[rec["file_idx"]][0], indx[rec["file_idx"] + 1][0]
        pcm = np.frombuffer(audioop.ulaw2lin(bytes(data[s0:s1]), 2),
                            dtype="<i2").astype(np.float64)
        env = np.sqrt(np.convolve(pcm * pcm, np.ones(ENV_W) / ENV_W,
                                  mode="same"))
        p95 = float(np.percentile(env, 95))
        if p95 > 0:
            m = measure_unit(pcm, p95, rec["local_pos"] * 8,
                             rec["dur_like"] * 8)
    if m:
        print(f"      AUDIO rel {m['rel']:+.1f} dB  floor {m['floor']:+.1f}  "
              f"crest {m['crest']:.1f}  tilt {m['tilt']:.2f}  "
              f"loud {m['loud']:.3f}  abs {m['abs_rms']:.1f} dBFS")
    return m


def patch(vin_path, out_path, a):
    vin, ver, ud = load_vin(vin_path)
    U = unit_arrays(ud, ver, vin)
    if U["pau_feat"] is None:
        raise SystemExit("no 'pau' in feat['name']")
    vdb = V.Riff(V.read_encoded(a.vdb))
    indx, data = read_indx(vdb), vdb.get(b"data")

    last = U["n"] - 1
    stride, off = U["stride"], U["off"]
    old = V.unpack_unit(ud, last * stride, ver)

    print(f"\n{vin_path}")
    print(f"  {U['n']:,} units, v{ver}, stride {stride}")
    # ⚠ THE BEFORE STATE PRINTS FIRST, ALWAYS. A patch tool that reports only
    # its result cannot be told from one that did nothing.
    before = describe("BEFORE  uid %d" % last, old, U, indx, data, ver)
    if U["feat"][last] == U["pau_feat"]:
        print("  ✅ already a pau unit -- nothing to do")
        return 0

    rng = np.random.RandomState(a.seed)
    donor, _rows = pick_donor(U, indx, data, a, rng)
    if donor is None:
        print("  ⛔ no usable donor pau unit", file=sys.stderr)
        return 1
    d_rec = V.unpack_unit(ud, donor["uid"] * stride, ver)
    describe("DONOR   uid %d" % donor["uid"], d_rec, U, indx, data, ver)

    # The vendor's tail unit is its recording's final pau with the sentinel on
    # the missing side: jill and tom both carry ctx [L2, L1, 255, 255].
    new = dict(d_rec)
    new["uid"] = old["uid"]
    new["is_first_half"] = 0
    new["context_cost"] = 0
    dctx = struct.unpack("<4B", d_rec["phone_ctx"])
    new["phone_ctx"] = struct.pack("<4B", dctx[0], dctx[1], SENTINEL, SENTINEL)

    if a.dry_run:
        print("\n  --dry-run: nothing written")
        return 0

    ud[last * stride:(last + 1) * stride] = V.pack_unit(new, ver)
    store_units(vin, ud)

    pr = vin.get(b"prsl")
    npr, n_hit, n_rm = prsl_drop_uid(pr, last)
    vin.set(b"prsl", npr)
    print(f"\n  prsl: removed uid {last:,} from {n_hit} group(s) "
          f"({n_rm} candidate slot(s), {len(pr):,} -> {len(npr):,} bytes)")

    if out_path == vin_path and not os.path.exists(str(vin_path) + ".bak"):
        shutil.copy2(vin_path, str(vin_path) + ".bak")
        print(f"  backup: {vin_path}.bak")
    V.write_encoded(out_path, vin.to_bytes())
    print(f"  wrote {out_path}")

    # Read the file back rather than trusting the buffer: the container is
    # XOR-encoded and nested, so a round-trip is the only real check.
    vin2, ver2, ud2 = load_vin(out_path)
    U2 = unit_arrays(ud2, ver2, vin2)
    after = describe("AFTER   uid %d" % last,
                     V.unpack_unit(ud2, last * U2["stride"], ver2),
                     U2, indx, data, ver2)
    ok = U2["feat"][last] == U2["pau_feat"]
    still = [k for k, n_c, o in prsl_groups(vin2.get(b"prsl"))
             if n_c and (np.frombuffer(vin2.get(b"prsl"), dtype="<u4")
                         [o // 4:o // 4 + n_c] == last).any()]
    print(f"\n  round-trip: tail is pau {ok}   prsl groups still listing it "
          f"{len(still)}")
    if before and after:
        print(f"  level at every phrase end: {before['rel']:+.1f} -> "
              f"{after['rel']:+.1f} dB rel   "
              f"loud {before['loud']:.3f} -> {after['loud']:.3f}")
    return 0 if (ok and not still) else 1


def self_test():
    """Prove the prsl rewriter both removes and preserves, on known bytes."""
    groups = [(100, [5, 9, 42]), (200, [42]), (300, [1, 2, 3])]
    blob = struct.pack("<I", len(groups))
    for key, c in groups:
        blob += struct.pack("<II", len(c) + 1, key)
        blob += np.array(c, dtype="<u4").tobytes()
    out, n_hit, n_rm = prsl_drop_uid(blob, 42)
    got = [(k, list(np.frombuffer(out, dtype="<u4")[o // 4:o // 4 + n]))
           for k, n, o in prsl_groups(out)]
    want = [(100, [5, 9]), (200, []), (300, [1, 2, 3])]
    assert got == want, f"{got} != {want}"
    assert (n_hit, n_rm) == (2, 2), (n_hit, n_rm)
    # A uid nobody lists must round-trip byte for byte.
    same, h2, r2 = prsl_drop_uid(blob, 777)
    assert same == blob and (h2, r2) == (0, 0)
    print("  self-test: prsl rewriter removes 2, preserves the rest, and is "
          "byte-identical when nothing matches  ✅")
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--voice")
    ap.add_argument("--vin")
    ap.add_argument("--vdb")
    ap.add_argument("--out")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--self-test", action="store_true")
    ap.add_argument("--target-rel", type=float, default=-45.0,
                    help="⭐ AIM FOR THIS, DO NOT MINIMISE. jill's pau sits at "
                         "-43.5 dB against her own speech")
    ap.add_argument("--min-floor", type=float, default=-90.0,
                    help="reject a donor whose 10th-percentile envelope is "
                         "below this: digital zero, not room tone")
    ap.add_argument("--min-ms", type=int, default=100)
    ap.add_argument("--max-ms", type=int, default=400)
    ap.add_argument("--sample", type=int, default=3000)
    ap.add_argument("--w-tilt", type=float, default=3.0)
    ap.add_argument("--w-crest", type=float, default=0.5)
    ap.add_argument("--seed", type=int, default=7)
    a = ap.parse_args()

    if a.self_test:
        return self_test()
    if a.voice:
        d = L.VOICES[a.voice]
        a.vin = a.vin or str(d / f"{a.voice}.vin")
        a.vdb = a.vdb or str(d / f"{a.voice}8.vdb")
    if not a.vin or not a.vdb:
        ap.error("need --voice, or both --vin and --vdb")
    return patch(a.vin, a.out or a.vin, a)


if __name__ == "__main__":
    sys.exit(main())
