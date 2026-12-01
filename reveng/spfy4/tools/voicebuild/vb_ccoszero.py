#!/usr/bin/env python3
"""Write a copy of a VIN whose `ccos` costs are all ZERO, keeping its `labl`.

This is the third candidate in the ccos question, and the only one that is
unambiguously honest: we have not reproduced the quantity (r=0.146 against a
split-half ceiling of 0.82), so the options are the donor's numbers, our
unvalidated ones, or NO CONTEXT COST AT ALL. Zero is what `--no-template`
already ships, and it deserves to be heard against the other two on an
otherwise identical voice.

⚠ Keeps the label list and every validator, so the chunk stays the exact same
LENGTH and the engine's loader still accepts it -- only the float payload
changes. A shorter ccos makes the RIFF header a lie and the voice is refused.

    py vb_ccoszero.py --in ...\\crsmara.vin --out ...\\crsmara.vin
"""
import argparse
import os
import struct
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, HERE)

import vb_vin as V      # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--in", dest="src", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()

    riff = V.Riff(V.read_encoded(a.src))
    body = riff.get(b"ccos")
    if body is None:
        raise SystemExit("no ccos chunk")

    out = bytearray()
    p = 0
    n_zeroed = 0
    while p + 8 <= len(body):
        cid = body[p:p + 4]
        sz = struct.unpack_from("<I", body, p + 4)[0]
        data = body[p + 8:p + 8 + sz]
        pad = body[p + 8 + sz:p + 8 + sz + (sz & 1)]
        if cid == b"data":
            # u32 hp, u32 slot, f32[tri] per table. The two validators must
            # survive -- the loader refuses the voice if they disagree with
            # the position they are read at.
            nd = bytearray(data)
            n = len(nd)
            # Table stride is discoverable from the labl count, but it is
            # simpler and safer to zero every float that is NOT one of the two
            # leading u32s of a table. Recover the stride from the header
            # sequence itself: the first table's slot validator is at +4.
            tri = None
            for cand in range(1, 4096):
                per = 8 + cand * 4
                if n % per == 0:
                    hp1, s1 = struct.unpack_from("<II", nd, per)
                    if hp1 == 0 and s1 == 1:
                        tri = cand
                        break
            if tri is None:
                raise SystemExit("could not recover the ccos table stride")
            per = 8 + tri * 4
            for off in range(0, n, per):
                for k in range(tri):
                    struct.pack_into("<f", nd, off + 8 + k * 4, 0.0)
                    n_zeroed += 1
            data = bytes(nd)
            print(f"  {n // per} tables of {tri} cells; {n_zeroed} zeroed")
        out += cid + struct.pack("<I", len(data)) + data + pad
        p += 8 + sz + (sz & 1)

    assert len(out) == len(body), (len(out), len(body))
    riff.set(b"ccos", bytes(out))
    V.write_encoded(a.out, riff.to_bytes())
    print(f"  wrote {a.out}")


if __name__ == "__main__":
    main()
