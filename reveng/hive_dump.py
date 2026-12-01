"""Dump a registry subtree from an offline hive as a .reg file (REG_SZ / REG_DWORD values only), keys rewritten under
a new root. Usage: python hive_dump.py HIVE SUBKEY NEW_ROOT OUT.reg"""
import sys

from regipy.registry import RegistryHive

hive, sub, root, out = sys.argv[1:5]
h = RegistryHive(hive)
lines = ["Windows Registry Editor Version 5.00", ""]


def esc(s):
    return s.replace("\\", "\\\\").replace('"', '\\"')


def walk(key, path):
    lines.append(f"[{path}]")
    for v in key.iter_values():
        name = "@" if v.name in ("(default)", "") else f'"{esc(v.name)}"'
        if v.value_type == "REG_DWORD":
            lines.append(f"{name}=dword:{int(v.value):08x}")
        elif isinstance(v.value, str):
            lines.append(f'{name}="{esc(v.value)}"')
    lines.append("")
    for s in key.iter_subkeys():
        walk(s, f"{path}\\{s.name}")


k = h.get_key(sub)
walk(k, root)
open(out, "w", encoding="utf-16").write("\r\n".join(lines) + "\r\n")
print(f"{sum(1 for l in lines if l.startswith('['))} keys -> {out}")
