"""Read-only look at the parts of a built Tom voice a new recording touches: counts, the file-name table, the audio
index's last entries, the pitch-mark header, the last recording's first unit, and the 16 kHz file's table.
  python voice_struct_probe.py VOICE_DIR [--name tomnoaa]"""
import struct
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, "/home/wags/Documents/Speechify/reveng/spfy4/tools/voicebuild")
import vb_vin as V  # noqa: E402


def rd(path):
    return (np.fromfile(path, np.uint8) ^ np.uint8(0xCE)).tobytes()


def main():
    vd = Path(sys.argv[1])
    name = sys.argv[sys.argv.index("--name") + 1] if "--name" in sys.argv else "tomnoaa"
    R = V.Riff(rd(vd / f"{name}.vin"))
    ver, data = V.unit_version(R)
    L = V.UNIT_LAYOUT[ver]
    S = L["size"]
    n = len(data) // S
    U = np.frombuffer(data, np.uint8).reshape(n, S)
    fidx = U[:, 4].astype(np.int64) | (U[:, 5].astype(np.int64) << 8)
    lp = U[:, 6].astype(np.int64) | (U[:, 7].astype(np.int64) << 8)
    dur = U[:, 10].astype(np.int64) | (U[:, 11].astype(np.int64) << 8)
    print(f"unit layout {ver}: {L}")
    print(f"{n} units; chunks: {[(t, len(b)) for t, b, _ in V.split_chunks(R.to_bytes(), 12, len(R.to_bytes()))][:20]}")
    c = R.get(b"cnts")
    print("cnts:", struct.unpack_from(f"<{len(c) // 4}I", c, 0))
    u0 = int(np.flatnonzero(fidx == fidx[-1])[0])
    print(f"last recording: file id {fidx[-1]}, units {u0}..{n - 1} ({n - u0} units); first local_pos {lp[u0]}, flag_b {U[u0, L['flag_b']]}; unit before: file {fidx[u0 - 1]} "
          f"local_pos {lp[u0 - 1]} dur {dur[u0 - 1]} flag_b {U[u0 - 1, L['flag_b']]}")
    print("   records u0-2..u0+2 (hex):")
    for u in range(u0 - 2, u0 + 3):
        print(f"      {u}: {U[u].tobytes().hex(' ')}")
    feat = R.get(b"feat")
    print(f"feat: {len(feat)} bytes, first 16: {feat[:16].hex(' ')}")
    p = 4 if struct.unpack_from("<H", feat, 0)[0] > 64 else 0
    while p < len(feat):
        kl = struct.unpack_from("<H", feat, p)[0]
        key = feat[p + 2:p + 2 + kl]
        cnt = struct.unpack_from("<I", feat, p + 2 + kl)[0]
        q = p + 6 + kl
        ents = []
        for _ in range(cnt):
            nl = struct.unpack_from("<H", feat, q)[0]
            ents.append((feat[q + 2:q + 2 + nl].decode("latin-1"), struct.unpack_from("<I", feat, q + 2 + nl)[0]))
            q += 6 + nl
        print(f"   key {key!r} at {p}: {cnt} entries; first {ents[:2]}, last {ents[-3:]}; ids max {max([e[1] for e in ents] or [-1])}; "
              f"in name order: {ents == sorted(ents)}; in id order: {[e[1] for e in ents] == sorted(e[1] for e in ents)}")
        p = q
    D = V.Riff(rd(vd / f"{name}8.vdb"))
    ix, dat = D.get(b"indx"), D.get(b"data")
    cnt = struct.unpack_from("<I", ix, 0)[0]
    p, ents = 4, []
    while p + 6 <= len(ix):
        o, nl = struct.unpack_from("<IH", ix, p)
        ents.append((o, ix[p + 6:p + 6 + nl].decode("latin-1")))
        p += 6 + nl
    print(f"8 kHz vdb: indx count {cnt}, entries parsed {len(ents)}, indx bytes {len(ix)} (parsed to {p}); data {len(dat)} bytes; last entries {ents[-3:]}; first {ents[:2]}")
    print(f"   names sorted: {[e[1] for e in ents[:cnt]] == sorted(e[1] for e in ents[:cnt])}; vdb chunks: {[(t, len(b)) for t, b, _ in V.split_chunks(D.to_bytes(), 12, len(D.to_bytes()))]}")
    pi = (vd / f"{name}8.pmindex").read_bytes()
    pdn = len((vd / f"{name}8.pmdata").read_bytes()) // 2
    print(f"pmindex: {len(pi)} bytes, header {pi[:12].hex(' ')} = {struct.unpack('>III', pi[:12])}; entries {(len(pi) - 12) // 8}; pmdata {pdn} values")
    pidx = np.frombuffer(pi, ">u4", (len(pi) - 12) // 4, 12).reshape(-1, 2).astype(np.int64)
    print(f"   offsets contiguous in uid order: {bool((pidx[1:, 0] == pidx[:-1, 0] + pidx[:-1, 1]).all())}; last {pidx[-2:].tolist()}")
    f16 = vd / f"{name}16.vdb"
    if f16.exists():
        D16 = V.Riff(rd(f16))
        d16 = D16.get(b"data")
        print(f"16 kHz vdb chunks: {[(t, len(b)) for t, b, _ in V.split_chunks(D16.to_bytes(), 12, len(D16.to_bytes()))]}")
        print(f"   data head: {d16[:12].hex(' ')} = {struct.unpack_from('<III', d16, 0)}")
        n16 = struct.unpack_from("<I", d16, 4)[0]
        tab = np.frombuffer(d16, "<u4", 2 * n16, 12).reshape(n16, 2)
        print(f"   {n16} entries; last table rows {tab[-3:].tolist()}; blob area {len(d16) - 12 - 8 * n16} bytes; last blob head {d16[12 + 8 * n16 + int(tab[-1, 0]):][:22].hex(' ')}")
        ix16 = D16.get(b"indx") if any(t == b"indx" for t, _, _ in V.split_chunks(D16.to_bytes(), 12, len(D16.to_bytes()))) else b""
        if ix16:
            c16 = struct.unpack_from("<I", ix16, 0)[0]
            p, e16 = 4, []
            while p + 6 <= len(ix16):
                o, nl = struct.unpack_from("<IH", ix16, p)
                e16.append((o, ix16[p + 6:p + 6 + nl].decode("latin-1")))
                p += 6 + nl
            print(f"   indx count {c16}, parsed {len(e16)}; last {e16[-3:]}; first {e16[:2]}")


if __name__ == "__main__":
    main()
