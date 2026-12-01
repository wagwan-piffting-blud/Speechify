"""Prosody transplant for a skin voice: copy the skin's VIN with chosen chunks taken from a donor VIN (default
crsmara's f0tr, durt, mean, hist), and every unit's f0 start/end/mid bytes re-encoded from the Crystal half-phone it
plays (skin_feat.py edge F0), quantile-mapped onto the donor's own f0 byte distribution. Units Tom marks unvoiced stay
0 (the DP's voicing bit). VDBs and VCF are hard-linked from the source voice dir.
  python vin_transplant.py SRC_VOICE_DIR TILES.json JOIN.npz OUT_VOICE_DIR NAME [--donor crsmara] [--chunks f0tr,durt,mean,hist]
                           [--keep-f0]
A native voice (CrysMara) runs with --keep-f0, which never reads the skin files: pass - - for TILES.json JOIN.npz."""
import json
import os
import struct
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from skin_bake import SPFY, xor  # noqa: E402

sys.path.insert(0, str(SPFY / "spfy" / "tools"))
from gen_pitchmarks_real import parse_unit_table, vin_chunks  # noqa: E402

DUMP = r"/home/wags/ctmp/spfy_build_linux32/src/cli/spfy_dump_voice"


def riff_chunks(buf):
    out, p = [], 12
    while p + 8 <= len(buf):
        fcc, sz = buf[p:p + 4], struct.unpack_from("<I", buf, p + 4)[0]
        out.append((fcc, buf[p + 8:p + 8 + sz]))
        p += 8 + sz + (sz & 1)
    return out


def donor_f0_bytes(vin):
    import subprocess
    rows = subprocess.run([DUMP, "--index", str(vin)], capture_output=True, text=True, check=True).stdout
    v = np.array([int(ln.split("\t")[9]) for ln in rows.splitlines()[1:]])
    return np.sort(v[v > 0])


def main():
    src, out, name = Path(sys.argv[1]), Path(sys.argv[4]), sys.argv[5]
    tiles = json.loads(Path(sys.argv[2]).read_text()) if sys.argv[2] != "-" else None
    jn = np.load(sys.argv[3]) if sys.argv[3] != "-" else None
    if (tiles is None or jn is None) and "--keep-f0" not in sys.argv and "--requant" not in sys.argv:
        sys.exit("TILES.json and JOIN.npz are needed unless --keep-f0 or --requant")
    donor = sys.argv[sys.argv.index("--donor") + 1] if "--donor" in sys.argv else "crsmara"
    take = (sys.argv[sys.argv.index("--chunks") + 1] if "--chunks" in sys.argv else "f0tr,durt,mean,hist").split(",")
    out.mkdir(parents=True, exist_ok=True)
    dvin = Path(donor) if donor.lower().endswith(".vin") else SPFY / "en-US" / donor / f"{donor}.vin"
    dch = {f.decode("latin-1"): p for f, p in riff_chunks(xor(dvin.read_bytes()))}
    sbuf = xor((src / f"{name}.vin").read_bytes())
    chunks = riff_chunks(sbuf)
    body = bytearray(sbuf[8:12])
    for fcc, payload in chunks:
        key = fcc.decode("latin-1")
        if key in take:
            payload = dch[key]
        body += fcc + struct.pack("<I", len(payload)) + payload + (b"\0" if len(payload) & 1 else b"")
    vin = bytearray(b"RIFF" + struct.pack("<I", len(body)) + bytes(body))
    if "--requant" in sys.argv:
        # native build: map the voice's own non-zero f0 bytes onto the donor's byte distribution by quantile
        _, _, rs, uoff, f0_off = parse_unit_table(bytes(vin), *vin_chunks(bytes(vin))["unit"])
        n = (len(vin) - uoff) // rs
        n = min(n, struct.unpack_from("<I", bytes(vin), uoff - 4)[0] // rs)
        cols = np.array([[vin[uoff + u * rs + f0_off + k] for k in range(3)] for u in range(n)])
        own = np.sort(cols[cols > 0])
        dq = donor_f0_bytes(dvin)
        qs = np.linspace(0, 1, 201)
        oq, bq = np.quantile(own, qs), np.quantile(dq, qs)
        for u in range(n):
            for k in range(3):
                p = uoff + u * rs + f0_off + k
                if vin[p]:
                    vin[p] = int(np.clip(np.round(np.interp(vin[p], oq, bq)), 21, 255))
        print(f"requantised f0 bytes: own p10/50/90 {np.quantile(own, [.1, .5, .9])} -> "
              f"donor {np.quantile(dq, [.1, .5, .9])}")
    elif "--keep-f0" not in sys.argv:
        FS, FE = jn["fs"], jn["fe"]
        src_of = {}
        for ts in tiles.values():
            for t_uid, L, c0 in ts:
                src_of[t_uid] = c0
        # tiles hold the first crystal index of each run; walk runs through skin_tile's sequences
        from skin_tile import crystal_seqs
        seqs = crystal_seqs()
        pos = {i: (f, p) for f, s in seqs.items() for p, i in enumerate(s[1])}
        uid_c = {}
        for ts in tiles.values():
            for t_uid, L, c0 in ts:
                f, p = pos[c0]
                for k in range(L):
                    uid_c[t_uid + k] = seqs[f][1][p + k]
        cf = np.concatenate([FS[:, 13], FE[:, 13]])
        cf = np.sort(cf[cf > 0])
        dq = donor_f0_bytes(dvin)
        qs = np.linspace(0, 1, 201)
        hz_q, by_q = np.quantile(cf, qs), np.quantile(dq, qs)
        enc = lambda hz: int(np.clip(np.round(np.interp(hz, hz_q, by_q)), 21, 255))
        _, _, rs, uoff, f0_off = parse_unit_table(bytes(vin), *vin_chunks(bytes(vin))["unit"])
        changed = 0
        for u, c in uid_c.items():
            p = uoff + u * rs + f0_off
            s, e, m = vin[p], vin[p + 1], vin[p + 2]
            a, b = float(FS[c, 13]), float(FE[c, 13])
            mid = np.mean([x for x in (a, b) if x > 0]) if (a > 0 or b > 0) else 0.0
            for off, old, hz in ((0, s, a or mid), (1, e, b or mid), (2, m, mid)):
                if old == 0:
                    continue
                vin[p + off] = enc(hz) if hz > 0 else int(np.clip(np.round(np.interp(old, [100, 150], [by_q[20], by_q[180]])), 21, 255))
                changed += 1
        print(f"f0 bytes rewritten: {changed:,}; crystal Hz p10/50/90 {np.quantile(cf, [.1, .5, .9]).round(0)} -> "
              f"donor bytes {np.quantile(dq, [.1, .5, .9])}")
    (out / f"{name}.vin").write_bytes(xor(bytes(vin)))
    for f in (f"{name}16.vdb", f"{name}8.vdb", f"{name}.vcf"):
        if (src / f).exists() and not (out / f).exists():
            os.link(src / f, out / f)
    print(f"wrote {out} (chunks from {donor}: {', '.join(take)})")


if __name__ == "__main__":
    main()
