"""Test two encoding hypotheses for the bytes of the en-US FE blob tables.

H-A  0x80/0x81/0x82 are TWO-BYTE ESCAPES (byte after one is an operand,
     not a symbol).
H-B  0xc7 is a STANDALONE PLACEHOLDER (a symbol in its own right, does NOT
     consume the following byte).

They make OPPOSITE predictions about what follows each byte, which is what
makes this a real test rather than a story:

  if X is an escape      -> the byte after X is an operand. It need not be a
                            valid vocabulary symbol, and its distribution
                            should look like an index, not like text.
  if X is a placeholder  -> the byte after X is an ordinary symbol. It should
                            be mapped at ~the base rate and its distribution
                            should look like ordinary letters.

Falsifiers, stated before running:
  A1 an escape must never be the final byte of a block (nothing to consume).
  A2 removing escape+operand pairs must RAISE the share of remaining bytes
     that decode to known vocabulary symbols, by more than a matched-
     frequency random control does. The permutation null is mandatory --
     dropping any bytes removes some unmapped ones by luck.
  B1 0xc7 must NOT be adjacent to itself if it stands for one key letter.
  B2 bytes following 0xc7 must be mapped at ~the base rate, while bytes
     following 0x80/0x81/0x82 must be mapped markedly LESS.
  If B2 comes out the same for both, the two bytes are the same kind of
  thing and at least one hypothesis is wrong.

    /home/wags/.venvs/speechify/bin/python fe_escape_test.py
"""
import argparse
import json
import random
import struct
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(r"/home/wags/Documents/Speechify")
sys.path.insert(0, str(Path(__file__).parent))
import fe_dir_multilang as M

ESC = (0x80, 0x81, 0x82)
PLACE = 0xC7
STRIDE = 30


def load_vocab():
    v = {}
    for e in json.loads((ROOT / "spfy/build/fe_symbol_table.json")
                        .read_text(encoding="utf-8")):
        if e["name"]:
            v[e["idx"]] = e["name"]
    return v


def blocks_for(dll):
    """Return the list of carved table blocks for an FE DLL."""
    dat, _va, _vs = M.get_data(ROOT / "bin" / dll)
    if dat is None:
        return None, None
    runs = M.scan(dat, 8)
    best = None
    for at, run in runs:
        srt = sorted(run, key=lambda r: r[3])
        ab = sum(1 for a, b in zip(srt, srt[1:]) if b[3] == a[3] + a[2])
        if 100.0 * ab / max(1, len(srt) - 1) > 90.0:
            best = run
            break
    if best is None:
        return None, None
    return [dat[p:p + s] for _f, _c, s, p in best], dat


def strip_escapes(blk, escset):
    """Walk a block treating escset as 2-byte escapes.
    Returns (symbols, operands, dangling)."""
    syms, ops = [], []
    i, n, dangling = 0, len(blk), 0
    while i < n:
        b = blk[i]
        if b in escset:
            if i + 1 >= n:
                dangling += 1
                i += 1
                continue
            ops.append(blk[i + 1])
            i += 2
        else:
            syms.append(b)
            i += 1
    return syms, ops, dangling


def mapped_frac(syms, vocab):
    if not syms:
        return 0.0
    return sum(1 for s in syms if s in vocab) / len(syms)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dll", default="SWIttsFe-en-US.dll")
    ap.add_argument("--trials", type=int, default=500)
    ap.add_argument("--seed", type=int, default=20260805)
    args = ap.parse_args()

    vocab = load_vocab()
    blks, _dat = blocks_for(args.dll)
    if blks is None:
        print(f"no directory in {args.dll}")
        return 1
    allb = b"".join(blks)
    freq = Counter(allb)
    n = len(allb)
    print(f"{args.dll}: {len(blks)} tables, {n} bytes")
    print(f"vocabulary: {len(vocab)} named symbols\n")

    base = mapped_frac(list(allb), vocab)
    print(f"BASELINE mapped fraction (no escape rule): {100*base:.2f}%")

    # ---------------- H-A ------------------------------------------------
    print("\n" + "=" * 66)
    print("H-A: 0x80/0x81/0x82 are two-byte escapes")
    print("=" * 66)

    dang = sum(1 for b in blks if b and b[-1] in ESC)
    print(f"A1  blocks ENDING in an escape byte (must be 0): {dang}")
    if dang:
        print("    -> FALSIFIED: an escape cannot dangle at a block end.")

    syms, ops, d2 = strip_escapes(allb, set(ESC))
    real = mapped_frac(syms, vocab)
    print(f"A2  mapped fraction after stripping escape+operand: "
          f"{100*real:.2f}%  (baseline {100*base:.2f}%, "
          f"delta {100*(real-base):+.2f} pts)")
    print(f"    escapes found: {sum(freq[e] for e in ESC)}, "
          f"operands: {len(ops)}, dangling: {d2}")

    # permutation null: matched-frequency random byte triples
    want = sum(freq[e] for e in ESC)
    pool = [b for b in freq if b not in ESC and b != PLACE]
    rng = random.Random(args.seed)
    nulls = []
    for _ in range(args.trials):
        for _try in range(60):
            pick = rng.sample(pool, 3)
            tot = sum(freq[p] for p in pick)
            if 0.5 * want <= tot <= 2.0 * want:
                break
        s, _o, _d = strip_escapes(allb, set(pick))
        nulls.append(mapped_frac(s, vocab))
    nulls.sort()
    mu = sum(nulls) / len(nulls)
    p95 = nulls[int(0.95 * len(nulls)) - 1]
    beat = sum(1 for x in nulls if x >= real)
    print(f"    NULL (matched-frequency random triples, "
          f"{args.trials} trials):")
    print(f"      mean {100*mu:.2f}%   p95 {100*p95:.2f}%   "
          f"max {100*nulls[-1]:.2f}%")
    print(f"      trials matching or beating the real triple: "
          f"{beat}/{args.trials}  (p = {beat/args.trials:.3f})")
    verdict_a = ("SUPPORTED" if (dang == 0 and real > p95)
                 else "NOT SUPPORTED")
    print(f"    VERDICT H-A: {verdict_a}")

    # ---------------- H-B ------------------------------------------------
    print("\n" + "=" * 66)
    print("H-B: 0xc7 is a standalone placeholder, not an escape")
    print("=" * 66)

    adj = sum(1 for a, b in zip(allb, allb[1:]) if a == PLACE and b == PLACE)
    print(f"B1  0xc7 immediately followed by 0xc7 (expect ~0): {adj}")

    def after(byteset):
        out = []
        for blk in blks:
            for i in range(len(blk) - 1):
                if blk[i] in byteset:
                    out.append(blk[i + 1])
        return out

    a_place = after({PLACE})
    a_esc = after(set(ESC))
    fp = mapped_frac(a_place, vocab)
    fe = mapped_frac(a_esc, vocab)
    print(f"B2  bytes AFTER 0xc7        : n={len(a_place):6d}  "
          f"mapped {100*fp:.2f}%")
    print(f"    bytes AFTER 0x80/81/82  : n={len(a_esc):6d}  "
          f"mapped {100*fe:.2f}%")
    print(f"    baseline                : {100*base:.2f}%")
    print(f"    separation (placeholder - escape): {100*(fp-fe):+.2f} pts")

    print("\n    top 8 bytes following 0xc7 (should look like text):")
    for b, c in Counter(a_place).most_common(8):
        print(f"      0x{b:02x} {c:6d}  {vocab.get(b, '<unmapped>')!r}")
    print("    top 8 bytes following an escape (should look like indices):")
    for b, c in Counter(a_esc).most_common(8):
        print(f"      0x{b:02x} {c:6d}  {vocab.get(b, '<unmapped>')!r}")

    verdict_b = ("SUPPORTED" if (adj == 0 and fp > fe + 0.05)
                 else "NOT SUPPORTED")
    print(f"\n    VERDICT H-B: {verdict_b}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
