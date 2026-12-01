"""AT&T Natural Voices 1.4 Desktop .dat reader for any voice. Section offsets come from the table at 0x110 and the unit
fields from the file's own feature table, so it reads Mike (36-byte units, 32-bit `after`) as well as Crystal (32-byte
units). Recording names come from the `filename` enum: its value strings sit in section 1 from the enum's first
index, as (string offset, value) pairs.
  python att_dat14.py VOICE.dat"""
import struct
import sys
from pathlib import Path

import numpy as np

PHONES = ("aa ae ah ao aw ax ay b brth ch d dh dx eh el en er ey f g hh ih iy jh k l m n ng nx ow oy p pau "
          "q r s sh t th uh uw v w y z zh").split()
FTYPE = {0: "<i2", 1: "<u4", 3: "<u2", 4: "u1", 5: "<i2"}       # enums are signed: -1 = no value (pau's file)
FIELDS = {"start": "start", "duration": "dur", "name": "name", "filename": "file", "pitch": "pitch"}


class Dat14:
    def __init__(self, path):
        b = self.b = Path(path).read_bytes()
        assert b[:7] == b"#!VDATA", f"{path}: not a VDATA file"
        sec = [struct.unpack_from("<I", b, 0x110 + 4 * i)[0] for i in range(10)]
        self.strtab = struct.unpack_from("<I", b, 0x140)[0]
        n_units, n_feat, n_sec1 = struct.unpack_from("<3I", b, 0x94)
        stride = struct.unpack_from("<I", b, 0xB8)[0]
        self.feats = {}
        for i in range(n_feat):
            typ, name_off, _, off, scope, nval = struct.unpack_from("<6I", b, sec[0] + 24 * i)
            self.feats[self.cstr(self.strtab + name_off)] = (typ, off, scope, nval)
        names, formats, offsets = [], [], []
        for feat, col in FIELDS.items():
            typ, off, _, _ = self.feats[feat]
            names.append(col)
            formats.append(FTYPE[typ])
            offsets.append(off)
        dt = np.dtype({"names": names, "formats": formats, "offsets": offsets, "itemsize": stride})
        self.units = np.frombuffer(b, dtype=dt, count=n_units, offset=sec[7])
        s1 = np.frombuffer(b, dtype="<u4", count=n_sec1 * 2, offset=sec[1]).reshape(-1, 2)
        _, _, first, nval = self.feats["filename"]
        self.rec_names = {int(v): self.cstr(self.strtab + int(o)) for o, v in s1[first:first + nval]
                          if v != 0xFFFFFFFF}

    def cstr(self, p):
        return self.b[p:self.b.index(b"\0", p)].decode("latin-1")

    def halfphone(self, u):
        n = int(self.units["name"][u])
        return f"{PHONES[n // 2]}{n % 2 + 1}" if n // 2 < len(PHONES) else f"#{n}"


if __name__ == "__main__":
    d = Dat14(sys.argv[1])
    u = d.units
    print(f"units {len(u)}, recordings {len(d.rec_names)}, fields {u.dtype.names}")
    for i in range(0, len(u), len(u) // 5):
        print(f"  unit {i}: {d.halfphone(i)} rec {d.rec_names.get(int(u['file'][i]))} "
              f"start {int(u['start'][i])} dur {int(u['dur'][i])}")
