"""Build a WIDENED prsl and emit it as a separate VIN.

Why: ~40% of S4's selected units are in NONE of our candidate pools (46.1%
measured against an 8.6% instrument floor). Pool membership comes from the
VIN's prsl chunk, so no cost re-weighting can reach those units. This widens
the pools and asks whether S4's choices become reachable, and if so whether
our existing costs then pick them.

Widening rule -- context backoff, using prsl's OWN groups as the source, so
it needs no phone_ctx decoding and no generation rule:

    new(L,C,R) = orig(L,C,R)                     [S3's set, kept FIRST]
               u {members of every (L,C,*)}      [relax the right context]
               u {members of every (*,C,R)}      [relax the left context]

Every added unit therefore already served the same CENTRE halfphone with one
matching neighbour, so it is a legal candidate by construction -- no reliance
on the 3.5%-residual half rule, and no risk of putting a unit in a group for
the wrong phone.

S3's members are kept at the head so that when the 512 runtime cap truncates,
what survives is S3's set plus as much widening as fits. The result is a
superset-with-cap, never a replacement.

NEVER writes tom.vin. Emits a separate artifact; the byte-exact audit keeps
running on stock. spfy_synth takes the VIN path as argv[1], so testing needs
no code change at all.

    python prsl_build.py --out /home/wags/ctmp/tom_s4.vin [--cap 512]
"""
import argparse
from collections import defaultdict
from pathlib import Path

import numpy as np

TOM = Path(r"/home/wags/Documents/Speechify/en-US/tom")
XOR = 0xCE
RUNTIME_CAP = 512          # MAX_CANDS_PER_SLOT in spfy_synth.c


def chunks(buf, start, end):
    out = []
    i = start
    while i + 8 <= end:
        cid = buf[i:i + 4].tobytes()
        sz = int.from_bytes(buf[i + 4:i + 8].tobytes(), "little")
        out.append((cid, i, i + 8, sz))
        i += 8 + sz + (sz & 1)
    return out


def parse_prsl(raw, off, size):
    gc = int.from_bytes(raw[off:off + 4].tobytes(), "little")
    p = off + 4
    groups = []
    for _ in range(gc):
        n = int.from_bytes(raw[p:p + 4].tobytes(), "little")
        key = int.from_bytes(raw[p + 4:p + 8].tobytes(), "little")
        nc = max(0, n - 1)
        c = np.frombuffer(raw[p + 8:p + 8 + 4 * nc].tobytes(), dtype="<u4")
        groups.append((key, c.tolist()))
        p += 8 + 4 * nc
    if p != off + size:
        raise SystemExit(f"prsl misparse: ended {p}, chunk ends {off+size}")
    return groups


def build_prsl_bytes(groups):
    out = bytearray()
    out += len(groups).to_bytes(4, "little")
    for key, cands in groups:
        out += (len(cands) + 1).to_bytes(4, "little")
        out += key.to_bytes(4, "little")
        out += np.asarray(cands, dtype="<u4").tobytes()
    return bytes(out)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=r"/home/wags/ctmp/tom_s4.vin")
    ap.add_argument("--cap", type=int, default=RUNTIME_CAP)
    ap.add_argument("--mode",
                    choices=["backoff", "left", "right", "center"],
                    default="backoff")
    args = ap.parse_args()

    src = TOM / "tom.vin"
    raw = np.fromfile(str(src), dtype=np.uint8) ^ XOR
    top = chunks(raw, 12, len(raw))
    prsl = next(c for c in top if c[0] == b"prsl")
    groups = parse_prsl(raw, prsl[2], prsl[3])
    print(f"{len(groups)} groups, "
          f"{sum(len(c) for _, c in groups)} candidates")

    by_lc = defaultdict(list)      # (left, center) -> uids
    by_cr = defaultdict(list)      # (center, right) -> uids
    by_c = defaultdict(list)       # center -> uids   ('center' mode)
    for key, cands in groups:
        left, cen, right = key // 10000, (key // 100) % 100, key % 100
        by_lc[(left, cen)].extend(cands)
        by_cr[(cen, right)].extend(cands)
        by_c[cen].extend(cands)
    for d in (by_lc, by_cr, by_c):
        for k in d:
            d[k] = list(dict.fromkeys(d[k]))
    if args.mode == "center":
        print("center mode: every unit sharing the centre halfphone, no "
              "context filter at all")
        print(f"   centre classes: {len(by_c)}, "
              f"largest {max(len(v) for v in by_c.values())}")

    new_groups = []
    grew = 0
    for key, cands in groups:
        left, cen, right = key // 10000, (key // 100) % 100, key % 100
        seen = dict.fromkeys(cands)          # preserves S3 order, dedups
        extra = []
        if args.mode == "center":
            extra = by_c.get(cen, [])
        else:
            if args.mode in ("backoff", "right"):
                extra += by_lc.get((left, cen), [])
            if args.mode in ("backoff", "left"):
                extra += by_cr.get((cen, right), [])
        for u in extra:
            if len(seen) >= args.cap:
                break
            if u not in seen:
                seen[u] = None
        merged = list(seen)[:args.cap]
        if len(merged) > len(cands):
            grew += 1
        new_groups.append((key, merged))

    old_n = sum(len(c) for _, c in groups)
    new_n = sum(len(c) for _, c in new_groups)
    sizes = np.array([len(c) for _, c in new_groups])
    print(f"widened {grew} of {len(groups)} groups")
    print(f"candidates {old_n} -> {new_n} ({new_n/old_n:.2f}x)")
    print(f"new sizes: median {int(np.median(sizes))} mean {sizes.mean():.1f} "
          f"max {sizes.max()} (runtime cap {RUNTIME_CAP})")

    body = build_prsl_bytes(new_groups)
    print(f"prsl chunk {prsl[3]} -> {len(body)} bytes")

    # Reassemble: same chunks in the same order, prsl's payload replaced.
    out = bytearray(raw[:12].tobytes())
    for cid, hdr, data, sz in top:
        payload = body if cid == b"prsl" else raw[data:data + sz].tobytes()
        out += cid
        out += len(payload).to_bytes(4, "little")
        out += payload
        if len(payload) & 1:
            out += b"\x00"
    out[4:8] = (len(out) - 8).to_bytes(4, "little")
    arr = np.frombuffer(bytes(out), dtype=np.uint8) ^ XOR
    Path(args.out).write_bytes(arr.tobytes())
    print(f"\nwrote {args.out} ({len(arr)} bytes; source {len(raw)})")

    # Re-read it the way the loader will, as a self-check.
    chk = np.fromfile(args.out, dtype=np.uint8) ^ XOR
    if chk[:4].tobytes() != b"RIFF" or chk[8:12].tobytes() != b"svin":
        raise SystemExit("output is not a valid RIFF/svin after XOR")
    ctop = chunks(chk, 12, len(chk))
    print("chunks:", ", ".join(c[0].decode('latin1') for c in ctop))
    cp = next(c for c in ctop if c[0] == b"prsl")
    g2 = parse_prsl(chk, cp[2], cp[3])
    ok = (len(g2) == len(new_groups)
          and all(a[0] == b[0] for a, b in zip(g2, new_groups)))
    keys = [k for k, _ in g2]
    mono = all(keys[i] < keys[i + 1] for i in range(len(keys) - 1))
    print(f"re-parsed {len(g2)} groups, keys match: {ok}, monotonic: {mono}")
    if not (ok and mono):
        raise SystemExit("SELF-CHECK FAILED — do not use this file")
    print("\nself-check OK. Test with:")
    print(f"  spfy_synth.exe {args.out} tom8.vdb tom.vcf \"text\" out.wav")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
