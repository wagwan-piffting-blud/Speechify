#!/usr/bin/env python3
r"""Read or change one VCF parameter, in place, without touching the rest.

The VCF is ISO-8859-1 XML under a 2:1 nibble-substitution cipher, transcribed
from spfy/src/voice/vcf_loader.c. Each plaintext byte becomes two cipher bytes
(high nibble then low), each nibble through a 16-entry table.

⚠ The old `reveng/vcf_edit.py` (since removed) killed Speechify.exe on import
and needed elevation. This does not: it is a pure file transform, so it can run
against a copy while the server is up.

    py vb_vcfset.py --voice crstom2 --list
    py vb_vcfset.py --voice crstom2 --get MISSING_JOIN_COST
    py vb_vcfset.py --vcf in.vcf --out out.vcf --set MISSING_JOIN_COST=30
    py vb_vcfset.py --self-test

SPDX-License-Identifier: GPL-3.0-or-later
"""
import argparse
import os
import re
import sys
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import vb_listen as L                                     # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

ENC = bytes([0xDD, 0xDC, 0xDF, 0xDE, 0xD9, 0xD8, 0xDB, 0xDA,
             0xD5, 0xD4, 0xAC, 0xAF, 0xAE, 0xA9, 0xA8, 0xAB])
DEC = {c: i for i, c in enumerate(ENC)}

PARAM = re.compile(
    r'<param\s+name="([^"]+)"\s*>\s*<value>(.*?)</value>\s*</param>', re.S)


def decrypt(raw):
    if len(raw) % 2:
        raise SystemExit(f"odd VCF size {len(raw)} (cipher requires even)")
    out = bytearray(len(raw) // 2)
    for i in range(len(out)):
        hi, lo = DEC.get(raw[2 * i]), DEC.get(raw[2 * i + 1])
        if hi is None or lo is None:
            raise SystemExit(f"invalid cipher byte at offset {2 * i}")
        out[i] = (hi << 4) | lo
    return bytes(out)


def encrypt(plain):
    out = bytearray(len(plain) * 2)
    for i, b in enumerate(plain):
        out[2 * i] = ENC[b >> 4]
        out[2 * i + 1] = ENC[b & 0x0F]
    return bytes(out)


def self_test():
    s = b'<param name="X"><value>1.0</value></param>\n\xe9'
    assert decrypt(encrypt(s)) == s
    # Every byte value must survive, not just the ASCII the schema happens
    # to use -- the plaintext is ISO-8859-1, not ASCII.
    allb = bytes(range(256))
    assert decrypt(encrypt(allb)) == allb
    print("  self-test: cipher round-trips all 256 byte values  ✅")
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--voice")
    ap.add_argument("--vcf")
    ap.add_argument("--out")
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--get")
    ap.add_argument("--set", action="append", default=[],
                    metavar="KEY=VALUE")
    ap.add_argument("--grep", default=None)
    ap.add_argument("--self-test", action="store_true")
    a = ap.parse_args()
    if a.self_test:
        return self_test()
    if a.voice:
        a.vcf = a.vcf or str(L.VOICES[a.voice] / f"{a.voice}.vcf")
    if not a.vcf:
        ap.error("need --voice or --vcf")

    plain = decrypt(Path(a.vcf).read_bytes())
    txt = plain.decode("latin-1")
    params = dict(PARAM.findall(txt))

    def resolve(name):
        """⛔ MATCH THE SUFFIX, NOT THE WHOLE KEY. Every param is stored as
        `tts.voiceCfg.X` while the engine looks it up as `X`
        (spfy_vcf_f32(&v->vcf, "MISSING_JOIN_COST", ...)). An exact-match
        lookup reported MISSING_JOIN_COST as ABSENT -- i.e. as "the 1000.0
        default applies" -- on four voices that all set it to 1.0. A false
        ABSENT is the worst answer this tool can give, because it reads as
        the vendor default being in force."""
        if name in params:
            return name
        hits = [k for k in params if k.rsplit(".", 1)[-1] == name]
        if len(hits) == 1:
            return hits[0]
        if len(hits) > 1:
            raise SystemExit(f"{name!r} is ambiguous: {hits}")
        return None
    if a.list or a.grep:
        pat = a.grep.lower() if a.grep else ""
        n = 0
        for k in sorted(params):
            if pat and pat not in k.lower():
                continue
            print(f"  {k:<44s} {params[k]}")
            n += 1
        print(f"  {n} of {len(params)} parameter(s)")
    if a.get:
        k = resolve(a.get)
        if k is None:
            print(f"  {a.get} = <ABSENT -- engine default applies>")
        else:
            print(f"  {k} = {params[k]}")
    if not a.set:
        return 0

    for kv in a.set:
        name, _, val = kv.partition("=")
        k = resolve(name) or name
        old = params.get(k)
        if old is None:
            # ⚠ Adding a param is NOT the same as changing one: the engine's
            # default applies only while it is absent, and the defaults are
            # not always what the docs say. Insert before </lang> so the flat
            # schema stays valid.
            ins = f'      <param name="{k}">\n        <value>{val}</value>\n' \
                  f'      </param>\n'
            if "</lang>" not in txt:
                raise SystemExit("no </lang> in the VCF; refusing to guess")
            txt = txt.replace("</lang>", ins + "    </lang>", 1)
            print(f"  {k}: ABSENT -> {val}  (was the engine default)")
        else:
            txt = re.sub(
                r'(<param\s+name="' + re.escape(k) + r'"\s*>\s*<value>)'
                r'(.*?)(</value>)',
                lambda m: m.group(1) + val + m.group(3), txt, count=1,
                flags=re.S)
            print(f"  {k}: {old} -> {val}")

    out = a.out or a.vcf
    if out == a.vcf and not os.path.exists(out + ".bak"):
        Path(out + ".bak").write_bytes(Path(a.vcf).read_bytes())
        print(f"  backup: {out}.bak")
    Path(out).write_bytes(encrypt(txt.encode("latin-1")))
    # Read back through the same decode the engine uses.
    chk = dict(PARAM.findall(decrypt(Path(out).read_bytes()).decode("latin-1")))
    for kv in a.set:
        name, _, val = kv.partition("=")
        hits = [v for k2, v in chk.items()
                if k2 == name or k2.rsplit(".", 1)[-1] == name]
        if val not in hits:
            print(f"  ⛔ round-trip failed for {name}: {hits!r}",
                  file=sys.stderr)
            return 1
    print(f"  wrote {out}  ({len(chk)} parameters, round-trip ok)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
