"""pefile survey of the Speechify 3.0.5 binaries, hunting leftovers of 2.x behaviour: version/build info, PDB paths,
exports, source-file names, and every config-key-like string, cross-checked against the keys ALL shipped VCFs set.
  python pe_survey.py OUT.txt"""
import re
import sys
from collections import defaultdict
from pathlib import Path

import pefile

sys.path.insert(0, "/home/wags/Documents/Speechify/en-US/crsmara/build_tools")
from vcf_variant import decrypt  # noqa: E402

BIN = Path("/home/wags/Documents/Speechify/bin")
DLLS = ["SWIttsUSel.dll", "SWIttsEngine_orig.dll", "SWIttsWsola.dll", "SWIttsConfig.dll", "SWIttsEngineUtil.dll",
        "SWItts.dll", "SWIttsServer.dll", "SWIttsutil.dll", "SWIttsSSML.dll", "SWIttsFe-en-US.dll", "Speechify.exe",
        "SAPI5Speechify.dll", "SWIttsLex.dll", "SWIttsPhoneConv.dll"]
HINT = re.compile(r"(?i)legacy|compat|obsolete|deprecat|old[ _]|version|v2|2\.[0-9]|speechify 2|eloquen|festival|"
                  r"diphone|syllab|anchor|psola|join|target|prosod|tobi|accent|boundary|unit sel|preselect|prsl|cart")


def strings(data, n=5):
    out = [(m.start(), m.group().decode("latin1")) for m in re.finditer(rb"[\x20-\x7e]{%d,}" % n, data)]
    out += [(m.start(), m.group().decode("utf-16le")) for m in re.finditer(rb"(?:[\x20-\x7e]\x00){%d,}" % n, data)]
    return out


def vcf_keys():
    keys = defaultdict(set)
    for p in Path("/home/wags/Documents/Speechify").glob("en-US/*/*.vcf"):
        try:
            xml = decrypt(p.read_bytes()).decode("latin1")
        except Exception:
            continue
        for k in re.findall(r'name="tts\.voiceCfg\.([A-Za-z0-9_]+)"', xml):
            keys[k].add(p.parent.name)
    return keys


def main():
    out = open(sys.argv[1], "w")
    vk = vcf_keys()
    out.write(f"== VCF keys set by shipped voices: {len(vk)}\n")
    for k in sorted(vk):
        out.write(f"   {k}: {', '.join(sorted(vk[k]))}\n")
    keylike = defaultdict(set)
    for name in DLLS:
        p = BIN / name
        if not p.exists():
            continue
        pe = pefile.PE(str(p))
        data = p.read_bytes()
        out.write(f"\n\n######## {name}  size {len(data)}  TimeDateStamp {pe.FILE_HEADER.TimeDateStamp:#x} "
                  f"({__import__('datetime').datetime.utcfromtimestamp(pe.FILE_HEADER.TimeDateStamp)})  "
                  f"ImageBase {pe.OPTIONAL_HEADER.ImageBase:#x}\n")
        for fi in getattr(pe, "FileInfo", []) or []:
            for e in fi:
                for st in getattr(e, "StringTable", []):
                    for k, v in st.entries.items():
                        out.write(f"   ver {k.decode(errors='replace')}: {v.decode(errors='replace')}\n")
        for d in getattr(pe, "DIRECTORY_ENTRY_DEBUG", []):
            e = d.entry
            pdb = getattr(e, "PdbFileName", None)
            if pdb:
                out.write(f"   PDB {pdb.decode(errors='replace').strip(chr(0))}\n")
        for s in pe.sections:
            out.write(f"   section {s.Name.decode(errors='replace').strip(chr(0)):8} va {s.VirtualAddress:#x} "
                      f"vsize {s.Misc_VirtualSize:#x} raw {s.SizeOfRawData:#x}\n")
        if hasattr(pe, "DIRECTORY_ENTRY_EXPORT"):
            ex = [(e.name or b"").decode(errors="replace") for e in pe.DIRECTORY_ENTRY_EXPORT.symbols]
            out.write(f"   exports ({len(ex)}): {' '.join(ex[:400])}\n")
        if hasattr(pe, "DIRECTORY_ENTRY_IMPORT"):
            for imp in pe.DIRECTORY_ENTRY_IMPORT:
                fn = [(i.name or b"#").decode(errors="replace") for i in imp.imports]
                out.write(f"   import {imp.dll.decode()}: {' '.join(fn[:60])}\n")
        ss = strings(data)
        src = sorted({s for _, s in ss if re.search(r"\.(cpp|c|h|hpp)\b", s, re.I) and len(s) < 200})
        if src:
            out.write("   source-ish strings:\n" + "".join(f"      {s}\n" for s in src[:200]))
        for off, s in ss:
            for k in re.findall(r"\b[A-Z][A-Z0-9]*(?:_[A-Z0-9]+){1,}\b", s):
                if len(k) >= 6:
                    keylike[k].add(name)
        hints = [(off, s) for off, s in ss if HINT.search(s) and len(s) < 220]
        out.write(f"   hint strings ({len(hints)}):\n" + "".join(f"      {off:#08x} {s}\n" for off, s in hints[:600]))
    out.write("\n\n== key-like strings in binaries that NO shipped VCF sets\n")
    for k in sorted(keylike):
        if k not in vk:
            out.write(f"   {k:45} {', '.join(sorted(keylike[k]))}\n")
    out.write("\n== VCF keys that appear in no binary as a string\n")
    for k in sorted(vk):
        if k not in keylike:
            out.write(f"   {k}\n")
    out.close()


if __name__ == "__main__":
    main()
