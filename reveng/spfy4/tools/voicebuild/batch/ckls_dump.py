#!/usr/bin/env python3
"""Parse ckls per its encoder and show a word's anchors with their spans.

Layout, from spfy_vb_encode_ckls / encode_ckls_group:
    u32 2
    group: pstr(name) u32 count u32 0
           count x [ pstr(text) u32 span_start u32 span_end pstr(file)
                     u32 index   -- absent on the LAST record ]
pstr = u16 length + bytes.
"""
import struct
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
T = Path(r"/home/wags/Documents/Speechify/reveng/spfy4/tools")
for p in (T, T / "wayback", T / "voicebuild"):
    sys.path.insert(0, str(p))
import vb_vin as V
from vb_uidsrc import Src

WANT = {w.lower() for w in (sys.argv[1:] or ["near"])}
VOICE = "crsmaraP10"
d = Path(r"/home/wags/Documents/Speechify/reveng/en-US") / VOICE
b = bytes(V.Riff(V.read_encoded(d / f"{VOICE}.vin")).get(b"ckls"))


class R:
    def __init__(self, buf):
        self.b, self.o = buf, 0

    def u16(self):
        v = struct.unpack_from("<H", self.b, self.o)[0]
        self.o += 2
        return v

    def u32(self):
        v = struct.unpack_from("<I", self.b, self.o)[0]
        self.o += 4
        return v

    def pstr(self):
        n = self.u16()
        s = self.b[self.o:self.o + n].decode("latin-1", "replace")
        self.o += n
        return s


r = R(b)
print(f"ckls version {r.u32()}")
src = Src(VOICE, tg=r"/home/wags/ctmp/donnast2_tg8_arpacanon_flat")
found = []
for _g in range(2):
    name = r.pstr()
    cnt = r.u32()
    r.u32()
    print(f"  group {name!r}: {cnt:,} anchors")
    for i in range(cnt):
        text = r.pstr()
        a = r.u32()
        z = r.u32()
        f = r.pstr()
        if i + 1 < cnt:
            r.u32()
        if name == "_WORD_" and text.lower() in WANT:
            found.append((text, a, z, f))

print(f"\n{len(found)} _WORD_ anchor(s) for {sorted(WANT)}:\n")
for text, a, z, f in found[:20]:
    print(f"  {text!r}  uids {a}..{z}  ({z - a} units)  file={f}")
    for u in (a, z - 1):
        if 0 <= u < src.n:
            w = src.where(u)
            nm = src.names.get(int(src.pc[u]))
            rec = src.at(u)
            print(f"     uid {u:>7} phone {nm:<4} "
                  f"{w[0] if w else '?'} @ {(w[1]/1000 if w else 0):.2f}s "
                  f"word={rec['word'] if rec else '?'!r}")
