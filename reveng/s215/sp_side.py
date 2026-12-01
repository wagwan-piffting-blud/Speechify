"""The 3.0.5 engine's per-slot target features for a clip (<stem>.sp sidecar: five position values per half-phone),
lined up with the clip's own sound sequence (the .fe file). The two come from different text passes and disagree on
some words ("and" as ae n / ax n d), so they are aligned as sequences; slots with no partner get None.
  load(stem, st) -> list, one entry per FE half-phone slot: [five values] or None
  syllables(sp)  -> syllable number per slot (-1 where None)"""
import difflib
import json
import struct
from pathlib import Path

import numpy as np

SP = Path("/mnt/d/__crs/wayback_by_speaker/tom")
VIN = Path("/home/wags/Documents/Speechify/en-US/tom/tom.vin")
_names = {}


def class_names():
    """half-phone class id -> sound name, from the voice's feat chunk"""
    if not _names:
        buf = (np.fromfile(VIN, np.uint8) ^ np.uint8(0xCE)).tobytes()
        p = buf.find(b"feat") + 8
        if struct.unpack_from("<H", buf, p)[0] > 64:
            p += 4
        ln = struct.unpack_from("<H", buf, p)[0]
        assert buf[p + 2:p + 2 + ln] == b"name"
        p += 2 + ln
        cnt = struct.unpack_from("<I", buf, p)[0]
        p += 4
        for _ in range(cnt):
            ln = struct.unpack_from("<H", buf, p)[0]
            _names[struct.unpack_from("<I", buf, p + 2 + ln)[0]] = buf[p + 2:p + 2 + ln].decode("latin-1")[:-1]
            p += 6 + ln
    return _names


def load(stem, st):
    f = SP / f"{stem}.sp"
    out = [None] * (2 * len(st))
    if not f.exists():
        return out
    nm = class_names()
    raw = [x for x in json.loads(f.read_text()) if nm.get(x["ctx"][2]) != "pau"]
    a = [nm.get(x["ctx"][2], "?") for x in raw[::2]]
    b = [s[0] for s in st]
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if tag == "equal" or (tag == "replace" and i2 - i1 == j2 - j1):
            for k in range(i2 - i1):
                out[2 * (j1 + k)] = raw[2 * (i1 + k)]["sp"]
                out[2 * (j1 + k) + 1] = raw[2 * (i1 + k) + 1]["sp"]
    return out


def syllables(sp):
    """a new syllable starts on a first half whose fifth value says first sound (1 or 2), or where the four position
    values change"""
    out, k = [], 0
    for i, s in enumerate(sp):
        if s is None:
            out.append(-1)
            continue
        prev = sp[i - 1] if i else None
        if prev is None or s[:4] != prev[:4] or (i % 2 == 0 and s[4] in (1, 2)):
            k += 1
        out.append(k)
    return out
