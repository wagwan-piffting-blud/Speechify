"""Where a filler unit would go for each odd gap of restore/p1.json, and how many kept units change odd/even position.
A filler may sit only at a chain break: before a unit that does not continue its predecessor (flag_b == 0 or a new
recording), never at a gap being restored. Prints, per odd gap, the units flipped with the filler at the previous
break, at the next break, and at the recording's end; and how many word / syllable spans start or end on flipped units.
  source tom_env.sh; python filler_plan.py"""
import json
import struct
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, "/home/wags/Documents/Speechify/reveng/spfy4/tools/voicebuild")
import vb_vin as V  # noqa: E402

SRC = Path("/home/wags/Documents/Speechify/en-US/tom")
RST = Path("/home/wags/ctmp/s2lab/restore")


def breaks(U, L, fidx, restored):
    """bool per old uid: a filler may be inserted before it"""
    n = len(U)
    b = np.zeros(n + 1, bool)
    b[0] = b[n] = True
    b[1:n] = (U[1:, L["flag_b"]] == 0) | (fidx[1:] != fidx[:-1])
    for u in restored:
        b[u + 1] = False
    return b


def spans(R):
    b = R.get(b"ckls")
    out, p = [], 4
    for _ in range(struct.unpack_from("<I", b, 0)[0]):
        p += 2 + struct.unpack_from("<H", b, p)[0]
        cnt = struct.unpack_from("<I", b, p)[0]
        p += 4
        for _ in range(cnt):
            p += 4
            p += 2 + struct.unpack_from("<H", b, p)[0]
            out.append(struct.unpack_from("<II", b, p))
            p += 8
            p += 2 + struct.unpack_from("<H", b, p)[0]
    return np.array(out, np.int64)


def plan(gaps, U, L, fidx, sp):
    """old uids a filler goes before, so that only short stretches change odd/even position; and those stretches
    as (first old uid, one past last, (span ends hit, units)). Two odd gaps close together need no filler."""
    n = len(U)
    br = breaks(U, L, fidx, [g["unit"] for g in gaps])
    br[0] = br[n] = False
    bpos = np.flatnonzero(br)
    sp = sp[(sp[:, 0] < n) & (sp[:, 1] < n)]

    def cost(a, z):
        return (int((((sp[:, 0] >= a) & (sp[:, 0] < z)) | ((sp[:, 1] >= a) & (sp[:, 1] < z))).sum()), int(z - a))

    def single(u):
        i = np.searchsorted(bpos, u, side="right")
        j = np.searchsorted(bpos, u + 1, side="right")
        opts = []
        if i > 0:
            opts.append((cost(bpos[i - 1], u + 1), int(bpos[i - 1]), int(bpos[i - 1]), u + 1))
        if j < len(bpos):
            opts.append((cost(u + 1, bpos[j]), int(bpos[j]), u + 1, int(bpos[j])))
        return min(opts)

    odd = sorted(g["unit"] for g in gaps if g["k"] % 2)
    out, flips, i = [], [], 0
    while i < len(odd):
        c1 = single(odd[i])
        if i + 1 < len(odd):
            c2 = single(odd[i + 1])
            cp = cost(odd[i] + 1, odd[i + 1] + 1)
            if cp <= (c1[0][0] + c2[0][0], c1[0][1] + c2[0][1]):
                flips.append((odd[i] + 1, odd[i + 1] + 1, cp))
                i += 2
                continue
        out.append(c1[1])
        flips.append((c1[2], c1[3], c1[0]))
        i += 1
    assert len(set(out)) == len(out)
    return out, flips


def main():
    p1 = json.loads((RST / "p1.json").read_text())
    R = V.Riff((np.fromfile(SRC / "tom.vin", np.uint8) ^ np.uint8(0xCE)).tobytes())
    ver, data = V.unit_version(R)
    L = V.UNIT_LAYOUT[ver]
    n = len(data) // L["size"]
    U = np.frombuffer(data, np.uint8).reshape(n, L["size"])
    fidx = U[:, 4].astype(np.int64) | (U[:, 5].astype(np.int64) << 8)
    br = breaks(U, L, fidx, [g["unit"] for g in p1])
    bpos = np.flatnonzero(br)
    sp = spans(R)
    sp = sp[(sp[:, 0] < n) & (sp[:, 1] < n)]
    tot = [0, 0, 0]
    for g in sorted(p1, key=lambda g: g["unit"]):
        if g["k"] % 2 == 0:
            continue
        u = g["unit"]
        prev = bpos[np.searchsorted(bpos, u, side="right") - 1]
        nxt = bpos[np.searchsorted(bpos, u + 1, side="right")]
        end = u + 1
        while end < n and fidx[end] == fidx[u]:
            end += 1
        opts = {"prev": (prev, u + 1), "next": (u + 1, nxt), "end": (u + 1, end)}
        txt = []
        for i, (nm, (a, z)) in enumerate(opts.items()):
            hit = int((((sp[:, 0] >= a) & (sp[:, 0] < z)) | ((sp[:, 1] >= a) & (sp[:, 1] < z))).sum())
            txt.append(f"{nm} {z - a:4d} units, {hit:3d} spans")
            tot[i] += z - a
        print(f"{g['rec']:15} {u:7d} k={g['k']:2d} plays {g['plays']:4d}: " + " | ".join(txt))
    print(f"total flipped: prev {tot[0]}, next {tot[1]}, end {tot[2]}")
    cross = int(((br[np.minimum(sp[:, 0] + 1, n)] == 0).all()))
    inner = sum(int(br[a + 1:z + 1].any()) for a, z in sp)
    print(f"{len(sp)} spans; {inner} contain a break inside (cross = {cross})")


if __name__ == "__main__":
    main()
