#!/usr/bin/env python3
"""Emit spfy/src/vb/vb_vcf_enus.c -- the VCF and sidecar XML the builder
writes, so a voice no longer ships a copied binary config it cannot read.

⚠ WHAT THIS DOES AND DOES NOT CLAIM. The `.vcf` is not a container we decode
and rebuild; it is ISO-8859-1 XML behind a 2:1 nibble cipher. Putting the
PLAINTEXT in a source file makes every weight legible, diffable in git and
overridable from the command line -- which an opaque 53 KB copy is not. It
does NOT make the numbers ours: they are the donor's tuning, and the honest
statement is that they are now a NAMED DEFAULT rather than an inherited blob.
Several are known inert or corpus-scoped already
([[project_vcf_is_the_selection_lever]], [[project_join_rate_is_not_a_vcf_lever]]).

The sidecar `<voice>8.xml` is plain XML and is the file that actually carries
identity -- name, format, language, server port. Measured: jill's and
crsmara's differ ONLY in `tts.server.port` and `tts.voice.name`, so it is a
template with two substitutions, exactly as expected.

    py vb_genvcf.py --vcf ..\\..\\..\\en-US\\jill\\jill.vcf \\
                    --sidecar ..\\..\\..\\en-US\\crsmara\\crsmara8.xml \\
                    --out ..\\..\\..\\spfy\\src\\vb\\vb_vcf_enus.c
"""
import argparse
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), ".."))

ENC_TABLE = [0xDD, 0xDC, 0xDF, 0xDE, 0xD9, 0xD8, 0xDB, 0xDA,
             0xD5, 0xD4, 0xAC, 0xAF, 0xAE, 0xA9, 0xA8, 0xAB]
DEC = {v: i for i, v in enumerate(ENC_TABLE)}

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass


def vcf_decrypt(data):
    out = bytearray()
    for i in range(0, len(data) - 1, 2):
        hi, lo = DEC.get(data[i]), DEC.get(data[i + 1])
        if hi is None or lo is None:
            break
        out.append((hi << 4) | lo)
    return bytes(out)


def vcf_encrypt(text):
    out = bytearray()
    for b in text:
        out.append(ENC_TABLE[(b >> 4) & 0xF])
        out.append(ENC_TABLE[b & 0xF])
    return bytes(out)


def c_char_array(name, text, per=18):
    """Emit as a NUL-terminated char ARRAY, not a string literal.

    ⚠ A 26 KB string literal trips -Woverlength-strings: C99 only guarantees
    4095 characters, and the repo runs a zero-warning policy. An array has no
    such limit. The printable characters are shown in the trailing comment so
    the file is still readable next to the XML it came from.
    """
    b = text.encode("latin1") + b"\0"
    lines = [f"static const char {name}[{len(b)}] = {{"]
    for i in range(0, len(b), per):
        chunk = b[i:i + per]
        hexs = "".join(f"0x{c:02x}," for c in chunk)
        shown = "".join(chr(c) if 32 <= c < 127 else "." for c in chunk)
        shown = shown.replace("*/", "..")
        lines.append(f"    {hexs}  /* {shown} */")
    lines.append("};")
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--vcf", required=True)
    ap.add_argument("--sidecar", required=True)
    ap.add_argument("--out")
    a = ap.parse_args()

    with open(a.vcf, "rb") as f:
        raw = f.read()
    xml = vcf_decrypt(raw).decode("latin1")
    # Round-trip proof: re-encrypting the plaintext must reproduce the file.
    again = vcf_encrypt(xml.encode("latin1"))
    ok = again == raw[:len(again)]
    print(f"  vcf {len(raw)} B -> {len(xml)} chars plaintext; "
          f"re-encrypt {'MATCHES' if ok else 'DIFFERS'}")
    if not ok:
        raise SystemExit("cipher round-trip failed -- do not generate")

    # ⚠ BINARY. The vendors' sidecars are CRLF, and a text-mode read applies
    # universal newlines and silently drops all 73 CRs -- which then makes the
    # generated file differ from the one it replaces for a reason that has
    # nothing to do with content.
    with open(a.sidecar, "rb") as f:
        side = f.read().decode("latin1")
    # The two substitutions the vendors' own sidecars differ by.
    n_before = side.count("crsmara")
    side_t = side.replace("crsmara", "%%VOICE%%")
    side_t = re.sub(r'(name="tts\.server\.port">\s*\n\s*<value>)\s*\d+\s*(</value>)',
                    r"\1 %%PORT%% \2", side_t)
    side_t = re.sub(r'(name="tts\.voice\.format">\s*\n\s*<value>)\s*\d+\s*(</value>)',
                    r"\1 %%FORMAT%% \2", side_t)
    side_t = re.sub(r'(name="tts\.voice\.language">\s*\n\s*<value>)\s*[\w-]+\s*(</value>)',
                    r"\1 %%LANG%% \2", side_t)
    print(f"  sidecar {len(side)} chars; {n_before} name substitution(s), "
          f"port/format/language templated")

    if not a.out:
        print("  (nothing written; pass --out)")
        return 0

    src = []
    src.append("/* VCF and sidecar XML for the voice builder -- GENERATED,")
    src.append(" * do not hand-edit. Regenerate with")
    src.append(" * reveng/spfy4/tools/voicebuild/vb_genvcf.py.")
    src.append(" *")
    src.append(" * ⚠ THE PLAINTEXT IS OURS TO WRITE; THE NUMBERS ARE NOT OURS")
    src.append(" * TO CLAIM. A `.vcf` is ISO-8859-1 XML behind a 2:1 nibble")
    src.append(" * cipher, and holding it here as text makes every weight")
    src.append(" * legible, diffable and overridable, which a copied 53 KB")
    src.append(" * blob is not. The VALUES are still the donor's tuning --")
    src.append(" * a named default now, not an inherited binary. Several are")
    src.append(" * measured inert or corpus-scoped; see the memory notes on")
    src.append(" * vcf_is_the_selection_lever and join_rate_is_not_a_vcf_lever.")
    src.append(" *")
    src.append(" * The sidecar carries the identity. jill's and crsmara's")
    src.append(" * differ ONLY in tts.server.port and tts.voice.name.")
    src.append(" */")
    src.append("")
    src.append('#include "vb_vcf.h"')
    src.append("")
    src.append(c_char_array("ENUS_VCF", xml))
    src.append("")
    src.append(c_char_array("ENUS_SIDECAR", side_t))
    src.append("")
    src.append("const char *spfy_vb_vcf_plaintext(void)")
    src.append("{")
    src.append("    return ENUS_VCF;")
    src.append("}")
    src.append("")
    src.append("const char *spfy_vb_sidecar_template(void)")
    src.append("{")
    src.append("    return ENUS_SIDECAR;")
    src.append("}")
    src.append("")
    # ⚠ The XML is ISO-8859-1 but the surrounding source comments are UTF-8,
    # like every other file here. Refuse rather than silently transcode if the
    # payload ever carries a byte the two disagree on -- a mangled VCF would
    # parse and just weight something wrong.
    hi = [c for c in xml + side_t if ord(c) > 126]
    if hi:
        raise SystemExit(f"payload has {len(hi)} non-ASCII char(s); "
                         f"the latin-1/UTF-8 split needs handling first")
    with open(a.out, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(src))
    print(f"  wrote {a.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
