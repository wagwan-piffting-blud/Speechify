"""Speechify voice reader for the visualizer: one Voice object per <lang>/<voice>/ folder.

Layouts follow the readers that are proven by byte-exact round trip or by the engine itself:
  reveng/spfy4/tools/voicebuild/vb_vin.py   unit record per version (UNIT_LAYOUT / UNIT_FIELDS)
  reveng/spfy4/tools/voicebuild/vb_ckls.py  ckls / cklx
  reveng/spfy4/tools/voicebuild/vb_hashio.py, spfy/src/usel/hash.c   hash (validator + cost halves)
  spfy/src/voice/ccos.c                     ccos (2N half-phone classes x 4 slots x triangle)
  spfy/src/voice/vdb_loader.c               vdb indx, SPZ1 / SPZ2 storage
  en-US/crysmara/build_tools/spz.py         SPZ entry coding (reference decoder)
  en-US/crsmara/build_tools/vcf_variant.py  VCF nibble cipher
  spfy/src/cli/spfy_synth.c                 voice_extra / s2m_enable_file (16 kHz bank, Speechify 2 model)
Nothing here is English-only: phone labels, half-phone names and trees are read from the voice.
"""
import io
import json
import os
import re
import struct
import threading
import wave
from pathlib import Path

import numpy as np

XOR_KEY = 0xCE
LANG_RE = re.compile(r"^[a-z]{2}-[A-Z]{2}$")
MISSING_JOIN_COST = 1000.0
LFS_HEAD = b"version https://git-lfs.github.com/spec/"

# unit record geometry by version (vb_vin.UNIT_LAYOUT)
UNIT_LAYOUT = {
    100004: dict(size=23, phone_in_syl=None, f0=0x10, pc=0x14, half=0x15, ctx=None, flag_b=None, ccost=None),
    100005: dict(size=24, phone_in_syl=None, f0=0x10, pc=0x14, half=0x15, ctx=None, flag_b=None, ccost=0x17),
    100006: dict(size=29, phone_in_syl=None, f0=0x10, pc=0x14, half=0x15, ctx=0x17, flag_b=0x1B, ccost=0x1C),
    100007: dict(size=25, phone_in_syl=0x10, f0=0x11, pc=0x15, half=0x16, ctx=None, flag_b=None, ccost=0x18),
    100008: dict(size=30, phone_in_syl=0x10, f0=0x11, pc=0x15, half=0x16, ctx=0x18, flag_b=0x1C, ccost=0x1D),
}

FIELD_DOC = {
    "uid": "unit id = its index in the table; a join to uid+1 is free when that unit's `continues` flag is set",
    "file_idx": "recording, as the stored id of the feat `filename` entry (not the position in the vdb index)",
    "local_pos": "start inside the recording, ms",
    "dur": "length, ms",
    "sp_syl_in_phrase": "syllable position in phrase (column of the VCF proscost matrix)",
    "sp_syl_type": "syllable stress / accent type (column of the VCF proscost matrix)",
    "sp_word_in_phrase": "word position in phrase (column of the VCF proscost matrix)",
    "sp_syl_in_word": "syllable position in word (column of the VCF proscost matrix)",
    "phone_in_syl": "phone position in syllable (v100007+ only)",
    "f0_start": "stored pitch at the start, log scale, 0 = unvoiced",
    "f0_end": "stored pitch at the end",
    "f0_mid": "stored pitch in the middle",
    "dur_code": "quantised duration code used by the duration cost (the byte older notes call f0_context)",
    "phone_center": "sound, as an index into the voice's phone labels (ccos labl order)",
    "syl_start": "byte older notes call is_first_half; in practice marks a syllable start",
    "voice_const": "constant per voice, not read by the engine",
    "phone_ctx": "the two sounds recorded before and the two after this unit in the ORIGINAL studio recording, kept even where those units were later dropped",
    "continues": "flag_b: this unit continues uid-1 in the recording (0 after a cut or at a recording start)",
    "context_cost": "0 or 100, added through CONTEXT_COST_WEIGHT",
}


def _xor(path):
    return (np.fromfile(path, np.uint8) ^ np.uint8(XOR_KEY)).tobytes()


def _chunks(buf, start, end):
    """-> [(tag str, data offset, size)] of RIFF chunks in buf[start:end]"""
    out, p = [], start
    while p + 8 <= end:
        tag = buf[p:p + 4].decode("latin-1")
        size = struct.unpack_from("<I", buf, p + 4)[0]
        out.append((tag, p + 8, size))
        p += 8 + size + (size & 1)
    return out


def _lstr(buf, p):
    n = struct.unpack_from("<H", buf, p)[0]
    return buf[p + 2:p + 2 + n].decode("latin-1").rstrip("\x00"), p + 2 + n


def _ulaw_table():
    out = np.empty(256, np.int16)
    for i in range(256):
        u = ~i & 0xFF
        sign, exp, mant = u & 0x80, (u >> 4) & 7, u & 0x0F
        mag = (((mant << 3) + 0x84) << exp) - 0x84
        out[i] = -mag if sign else mag
    return out


ULAW = _ulaw_table()


def wav_bytes(pcm, rate):
    bio = io.BytesIO()
    with wave.open(bio, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(np.asarray(pcm, "<i2").tobytes())
    return bio.getvalue()


def lfs_pointer(path):
    """True for the ~130-byte Git LFS pointer a checkout without LFS leaves where a large file belongs"""
    try:
        with open(path, "rb") as f:
            return f.read(len(LFS_HEAD)) == LFS_HEAD
    except OSError:
        return False


def spz_decode(blob, qstep=1):
    """One SPZ entry -> int16 samples; samples outside the stored spans stay 0.
    Entry: u32 n_samples, u16 n_spans, n_spans x (u32 start, u32 len), u32 n_bits, bits (MSB first). Per span, blocks
    of 256: 6-bit header (2-bit fixed predictor order, 4-bit Rice k), then per sample a unary quotient ended by a 0 and
    k low bits; 32 ones then a 0 is an escape followed by the zigzag value in 21 raw bits. SPZ2 scales each residual by
    qstep and clamps to int16. Same results as decode_entry() in en-US/crysmara/build_tools/spz.py."""
    n, ns = struct.unpack_from("<IH", blob, 0)
    spans = [struct.unpack_from("<II", blob, 6 + 8 * i) for i in range(ns)]
    o = 6 + 8 * ns + 4
    m = max(len(blob) - o, 0)
    b = np.zeros(m + 16, np.uint64)
    b[:m] = np.frombuffer(blob, np.uint8, count=m, offset=min(o, len(blob)))
    # 40 bits from every byte on, so any 32-bit field starting at bit p is (win[p >> 3] >> (8 - (p & 7))) & M
    win = ((b[:-4] << np.uint64(32)) | (b[1:-3] << np.uint64(24)) | (b[2:-2] << np.uint64(16))
           | (b[3:-1] << np.uint64(8)) | b[4:]).tolist()
    M = 0xFFFFFFFF
    y = np.zeros(n, np.int16)
    p = 0
    try:
        for a, ln in spans:
            if a + ln > n:
                break
            out = [0] * ln
            h0 = h1 = h2 = 0
            for o0 in range(0, ln, 256):
                w = (win[p >> 3] >> (8 - (p & 7))) & M
                order, k = w >> 30, (w >> 26) & 15
                p += 6
                for i in range(o0, min(o0 + 256, ln)):
                    w = (win[p >> 3] >> (8 - (p & 7))) & M
                    if w == M:
                        p += 33
                        z = ((win[p >> 3] >> (8 - (p & 7))) & M) >> 11
                        p += 21
                    else:
                        q = 32 - (w ^ M).bit_length()
                        p += q + 1
                        if k:
                            z = (q << k) | (((win[p >> 3] >> (8 - (p & 7))) & M) >> (32 - k))
                            p += k
                        else:
                            z = q
                    r = (-((z + 1) >> 1) if z & 1 else z >> 1) * qstep
                    if order == 0:
                        v = r
                    elif order == 1:
                        v = r + h2
                    elif order == 2:
                        v = r + 2 * h2 - h1
                    else:
                        v = r + 3 * h2 - 3 * h1 + h0
                    if qstep > 1:
                        v = -32768 if v < -32768 else 32767 if v > 32767 else v
                    out[i] = v
                    h0, h1, h2 = h1, h2, v
            # lossless values are carried unclamped and wrap to int16 on output, as the C decoder's cast does
            y[a:a + ln] = np.asarray(out, np.int64).astype(np.int16)
    except IndexError:
        pass
    return y


class Vdb:
    """One audio file of a voice: u-law (fmt tag 7), PCM16 (1) or our SPZ storage (0x535A, SPZ1 or SPZ2).
    The file is mapped, not read: the header chunks are decoded up front, the audio one recording at a time."""

    def __init__(self, path):
        self.path = Path(path)
        self.raw = np.memmap(self.path, np.uint8, mode="r")
        if self._x(0, 4) != b"RIFF":
            raise ValueError(f"{path}: not a RIFF file after decoding")
        ch, p = {}, 12
        while p + 8 <= len(self.raw):
            h = self._x(p, 8)
            size = struct.unpack_from("<I", h, 4)[0]
            ch[h[:4].decode("latin-1")] = (p + 8, size)
            p += 8 + size + (size & 1)
        self.fmt_tag, _, self.rate = struct.unpack_from("<HHI", self._x(ch["fmt "][0], 8))
        self.data_off, self.data_size = ch["data"]
        ix = self._x(*ch["indx"])
        n = struct.unpack_from("<I", ix, 0)[0]
        p = 4
        ents = []
        for _ in range(n + 1):
            if p + 6 > len(ix):
                break
            off = struct.unpack_from("<I", ix, p)[0]
            name, p = _lstr(ix, p + 4)
            ents.append((off, name))
        self.bps = 1 if self.fmt_tag == 7 else 2
        self.spz = self.fmt_tag == 0x535A
        self.spz_version, self.spz_qstep = None, 1
        total = self.data_size
        if self.spz:
            hd = self._x(self.data_off, 16)
            if hd[:4] not in (b"SPZ1", b"SPZ2"):
                raise ValueError(f"{path}: SPZ data starts with {hd[:4]!r}")
            self.spz_version = hd[:4].decode("latin-1")
            self.spz_n, total = struct.unpack_from("<II", hd, 4)
            if self.spz_version == "SPZ2":
                self.spz_qstep = struct.unpack_from("<I", hd, 12)[0]
                if not 1 <= self.spz_qstep <= 64:
                    raise ValueError(f"{path}: SPZ2 qstep {self.spz_qstep}")
            self.spz_tab = self.data_off + (16 if self.spz_version == "SPZ2" else 12)
            self.spz_blobs = self.spz_tab + 8 * self.spz_n
        self.entries = []
        for i, (off, name) in enumerate(ents):
            nxt = ents[i + 1][0] if i + 1 < len(ents) else total
            if name:
                self.entries.append({"pos": i, "name": name, "offset": off, "size": max(nxt - off, 0),
                                     "duration_ms": int(max(nxt - off, 0) / self.bps * 1000 / self.rate)})
        self.by_name = {e["name"]: e for e in self.entries}
        self.by_pos = {e["pos"]: e for e in self.entries}
        self._cache = {}

    def _x(self, off, n):
        return (self.raw[off:off + n] ^ np.uint8(XOR_KEY)).tobytes()

    @property
    def kind(self):
        if self.spz:
            return "SPZ1 (lossless, cut)" if self.spz_qstep == 1 else f"{self.spz_version} (qstep {self.spz_qstep}, cut)"
        return {7: "u-law", 1: "PCM16"}.get(self.fmt_tag, f"fmt {self.fmt_tag:#x}")

    def pcm(self, name):
        """int16 samples of one recording (empty array if it has no audio)"""
        e = self.by_name.get(name)
        if e is None:
            return None
        if e["size"] <= 0:
            return np.zeros(0, np.int16)
        if self.spz:
            x = self._cache.get(name)
            if x is None:
                o, ln = struct.unpack_from("<II", self._x(self.spz_tab + 8 * e["pos"], 8))
                blob = self._x(self.spz_blobs + o, ln)
                x = spz_decode(blob, self.spz_qstep) if len(blob) >= 10 else np.zeros(e["size"] // 2, np.int16)
                if len(self._cache) > 64:
                    self._cache.clear()
                self._cache[name] = x
            return x
        raw = self._x(self.data_off + e["offset"], e["size"])
        return ULAW[np.frombuffer(raw, np.uint8)] if self.fmt_tag == 7 else np.frombuffer(raw[:len(raw) & ~1], "<i2")


class Voice:
    def __init__(self, root, lang, name):
        self.root, self.lang, self.name = Path(root), lang, name
        self.dir = self.root / lang / name
        self.vin_path = self.dir / f"{name}.vin"
        self.plain = _xor(self.vin_path)
        if self.plain[:4] != b"RIFF" or self.plain[8:12] != b"svin":
            raise ValueError(f"{self.vin_path}: not a VIN file")
        self.chunk_list = _chunks(self.plain, 12, len(self.plain))
        self._c = {}
        for t, o, s in self.chunk_list:
            self._c.setdefault(t, (o, s))
        self._memo = {}
        self._load_feat()
        self._load_labels()
        self._load_units()
        self.vdbs = {}
        for p in sorted(self.dir.glob("*.vdb")):
            try:
                self.vdbs[p.name] = Vdb(p)
            except (ValueError, KeyError, OSError, struct.error) as e:
                print(f"  skipping {p.name}: {e}")
        d8 = [k for k, v in self.vdbs.items() if v.rate == 8000]
        self.default_vdb = (f"{name}8.vdb" if f"{name}8.vdb" in self.vdbs else d8[0] if d8 else next(iter(self.vdbs), None))

    # ---- chunks ----
    def chunk(self, tag):
        o, s = self._c.get(tag, (None, None))
        return None if o is None else self.plain[o:o + s]

    def sub(self, tag):
        b = self.chunk(tag)
        return {} if b is None else {t: b[o:o + s] for t, o, s in _chunks(b, 0, len(b))}

    def memo(self, key, fn):
        if key not in self._memo:
            self._memo[key] = fn()
        return self._memo[key]

    def chunks(self):
        return [{"tag": t, "offset": o - 8, "data_offset": o, "size": s} for t, o, s in self.chunk_list]

    # ---- feat ----
    def _load_feat(self):
        b = self.chunk("feat")
        self.feat = []
        p = 0
        # layout: per key { u16 len, key, u32 count, count x { u16 len, value, u32 id } }, optionally led by a u32 key count
        if b and len(b) >= 4 and struct.unpack_from("<H", b, 0)[0] > 64:
            p = 4
        try:
            while b and p + 6 <= len(b):
                key, p = _lstr(b, p)
                n = struct.unpack_from("<I", b, p)[0]
                p += 4
                vals = []
                for _ in range(n):
                    s, p = _lstr(b, p)
                    vals.append((struct.unpack_from("<I", b, p)[0], s))
                    p += 4
                self.feat.append({"key": key, "values": vals})
        except (struct.error, UnicodeDecodeError):
            pass
        fk = {f["key"]: f["values"] for f in self.feat}
        self.filenames = {i: s for i, s in fk.get("filename", [])}
        self.file_id = {s: i for i, s in self.filenames.items()}
        self.hp_names = {i: s for i, s in fk.get("name", [])}

    def _load_labels(self):
        self.labels = []
        b = self.sub("ccos").get("labl")
        if b:
            n = struct.unpack_from("<I", b, 0)[0]
            p = 4
            for _ in range(n):
                if p + 2 > len(b):
                    break
                s, p = _lstr(b, p)
                self.labels.append(s)

    def label(self, i):
        i = int(i)
        return self.labels[i] if 0 <= i < len(self.labels) else ("" if i == 255 else f"?{i}")

    # ---- units ----
    def _load_units(self):
        s = self.sub("unit")
        self.unit_ver = struct.unpack_from("<I", s["vers"], 0)[0] if "vers" in s else 100006
        L = UNIT_LAYOUT.get(self.unit_ver)
        if L is None:
            raise ValueError(f"unit table version {self.unit_ver} not known")
        self.layout = L
        raw = np.frombuffer(s["data"], np.uint8)
        self.n = len(raw) // L["size"]
        R = raw[:self.n * L["size"]].reshape(self.n, L["size"])
        u16 = lambda o: R[:, o].astype(np.int64) | (R[:, o + 1].astype(np.int64) << 8)  # noqa: E731
        self.file_idx, self.lp, self.dur = u16(4), u16(6), u16(10)
        self.sp = R[:, 0x0C:0x10]
        self.phone_in_syl = R[:, L["phone_in_syl"]] if L["phone_in_syl"] is not None else None
        f0 = L["f0"]
        self.f0_start, self.f0_end, self.f0_mid, self.dur_code = R[:, f0], R[:, f0 + 1], R[:, f0 + 2], R[:, f0 + 3]
        self.pc, self.syl_start, self.voice_const = R[:, L["pc"]], R[:, L["half"]], R[:, L["half"] + 1]
        self.ctx = R[:, L["ctx"]:L["ctx"] + 4] if L["ctx"] is not None else None
        self.flag_b = R[:, L["flag_b"]] if L["flag_b"] is not None else None
        self.ccost = R[:, L["ccost"]] if L["ccost"] is not None else None
        same = np.r_[False, self.file_idx[1:] == self.file_idx[:-1]]
        end_prev = np.r_[0, self.lp[:-1] + self.dur[:-1]]
        self.gap_before = np.where(same, self.lp - end_prev, 0)
        if self.flag_b is not None:
            self.cont = same & (self.flag_b != 0)
        else:
            self.cont = same & (self.gap_before == 0)
        # a hole = same recording, not continuing, audio position jumps
        self.hole_before = same & ~self.cont & (self.gap_before > 0)
        # which half of its sound a unit is, read from the recording itself: two units of one sound in a row are the
        # left then the right half; a single one opening a fragment lost its left half, one closing it lost its right.
        # The engine's own class uses uid parity instead, and the two disagree after a cut of an odd number of units.
        same_ph = self.cont & np.r_[False, self.pc[1:] == self.pc[:-1]]
        idx = np.arange(self.n)
        run0 = np.maximum.accumulate(np.where(~same_ph, idx, 0))
        half = (idx - run0) & 1
        lone = ~same_ph & ~np.r_[same_ph[1:], False]
        half = np.where(lone, np.where(~self.cont, 1, np.where(~np.r_[self.cont[1:], False], 0, idx & 1)), half)
        self.half = half.astype(np.int64)
        order = np.argsort(self.file_idx, kind="stable")
        self._rec_order = order
        self._rec_sorted = self.file_idx[order]

    @staticmethod
    def f0_hz(b):
        """stored pitch byte -> Hz. Fitted on Tom (950k half-phones): stored = -3.49 + 25.53 ln(Hz); approximate elsewhere."""
        return 0.0 if b <= 20 else round(float(np.exp((float(b) + 3.49) / 25.53)), 1)

    def units_of_file(self, fid):
        a, b = np.searchsorted(self._rec_sorted, [fid, fid + 1])
        return np.sort(self._rec_order[a:b])

    def unit(self, u):
        u = int(u)
        if not 0 <= u < self.n:
            return None
        fid = int(self.file_idx[u])
        d = {
            "uid": u, "idx": u, "file_idx": fid, "rec_name": self.filenames.get(fid, "?"),
            "local_pos": int(self.lp[u]), "dur": int(self.dur[u]), "dur_like": int(self.dur[u]),
            "phone_center": int(self.pc[u]), "phone": self.label(self.pc[u]),
            "half": int(self.half[u]), "half_name": "R" if self.half[u] else "L",
            "parity_half": int(u & 1), "parity_differs": bool(int(self.half[u]) != (u & 1)),
            "sp_syl_in_phrase": int(self.sp[u, 0]), "sp_syl_type": int(self.sp[u, 1]),
            "sp_word_in_phrase": int(self.sp[u, 2]), "sp_syl_in_word": int(self.sp[u, 3]),
            "f0_start": int(self.f0_start[u]), "f0_mid": int(self.f0_mid[u]), "f0_end": int(self.f0_end[u]),
            "f0_start_hz": self.f0_hz(self.f0_start[u]), "f0_mid_hz": self.f0_hz(self.f0_mid[u]), "f0_end_hz": self.f0_hz(self.f0_end[u]),
            "dur_code": int(self.dur_code[u]), "syl_start": int(self.syl_start[u]), "voice_const": int(self.voice_const[u]),
            "continues": bool(self.cont[u]), "gap_before_ms": int(self.gap_before[u]), "after_hole": bool(self.hole_before[u]),
        }
        if self.phone_in_syl is not None:
            d["phone_in_syl"] = int(self.phone_in_syl[u])
        if self.ctx is not None:
            d["ctx"] = [self.label(x) for x in self.ctx[u]]
        if self.flag_b is not None:
            d["flag_b"] = int(self.flag_b[u])
        if self.ccost is not None:
            d["context_cost"] = int(self.ccost[u])
        return d

    def unit_fields(self):
        L = self.layout
        rows = [("uid", 0, 4), ("file_idx", 4, 2), ("local_pos", 6, 2), ("(zero)", 8, 2), ("dur", 0x0A, 2),
                ("sp_syl_in_phrase", 0x0C, 1), ("sp_syl_type", 0x0D, 1), ("sp_word_in_phrase", 0x0E, 1), ("sp_syl_in_word", 0x0F, 1)]
        if L["phone_in_syl"] is not None:
            rows.append(("phone_in_syl", L["phone_in_syl"], 1))
        f0 = L["f0"]
        rows += [("f0_start", f0, 1), ("f0_end", f0 + 1, 1), ("f0_mid", f0 + 2, 1), ("dur_code", f0 + 3, 1),
                 ("phone_center", L["pc"], 1), ("syl_start", L["half"], 1), ("voice_const", L["half"] + 1, 1)]
        if L["ctx"] is not None:
            rows.append(("phone_ctx", L["ctx"], 4))
        if L["flag_b"] is not None:
            rows.append(("continues", L["flag_b"], 1))
        if L["ccost"] is not None:
            rows.append(("context_cost", L["ccost"], 1))
        return {"version": self.unit_ver, "record_size": L["size"], "n_units": self.n,
                "fields": [{"name": n, "offset": o, "size": s, "doc": FIELD_DOC.get(n, "")} for n, o, s in rows]}

    def units_page(self, page=0, per_page=100, phone=None, fid=None, lo=None, hi=None, after_hole=False):
        m = np.ones(self.n, bool)
        if phone:
            ids = [i for i, s in enumerate(self.labels) if s == phone]
            m &= np.isin(self.pc, ids)
        if fid is not None:
            m &= self.file_idx == fid
        if lo is not None:
            m &= np.arange(self.n) >= lo
        if hi is not None:
            m &= np.arange(self.n) <= hi
        if after_hole:
            m &= self.hole_before
        idx = np.flatnonzero(m)
        sel = idx[page * per_page:(page + 1) * per_page]
        return {"items": [self.unit(u) for u in sel], "total": int(len(idx)), "page": page, "per_page": per_page}

    # ---- recordings ----
    def vdb(self, which=None):
        return self.vdbs.get(which or self.default_vdb)

    def recordings(self):
        def build():
            v = self.vdb()
            n_units = np.bincount(self.file_idx, minlength=max(self.filenames, default=0) + 1)
            holes = np.bincount(self.file_idx[self.hole_before], minlength=len(n_units))
            out = []
            names = [e["name"] for e in v.entries] if v else sorted(self.file_id)
            for i, nm in enumerate(names):
                e = v.by_name[nm] if v else None
                fid = self.file_id.get(nm)
                out.append({"name": nm, "index": e["pos"] if e else i, "file_id": fid,
                            "offset": e["offset"] if e else 0, "size": e["size"] if e else 0,
                            "duration_ms": e["duration_ms"] if e else 0,
                            "n_units": int(n_units[fid]) if fid is not None and fid < len(n_units) else 0,
                            "n_holes": int(holes[fid]) if fid is not None and fid < len(holes) else 0})
            return out
        return self.memo("recordings", build)

    def recording(self, name):
        fid = self.file_id.get(name)
        us = self.units_of_file(fid) if fid is not None else np.zeros(0, np.int64)
        v = self.vdb()
        e = v.by_name.get(name) if v else None
        holes = []
        for u in us:
            if self.hole_before[u]:
                h = {"before_uid": int(u - 1), "after_uid": int(u), "at_ms": int(self.lp[u - 1] + self.dur[u - 1]), "gap_ms": int(self.gap_before[u])}
                if self.ctx is not None:
                    h["dropped_start"] = [self.label(x) for x in self.ctx[u - 1, 2:4]]
                    h["dropped_end"] = [self.label(x) for x in self.ctx[u, 0:2]]
                holes.append(h)
        tok = self.ckls_by_recording().get(name, {"_WORD_": [], "_SYL_": []})
        return {"name": name, "file_id": fid, "index": e["pos"] if e else None,
                "offset": e["offset"] if e else None, "size": e["size"] if e else None,
                "duration_ms": e["duration_ms"] if e else None,
                "uid_first": int(us[0]) if len(us) else None, "uid_last": int(us[-1]) if len(us) else None,
                "units": [self.unit(u) for u in us], "holes": holes,
                "words": tok.get("_WORD_", []), "syllables": tok.get("_SYL_", []),
                "vdbs": [{"file": k, "rate": x.rate, "kind": x.kind, "has": name in x.by_name and x.by_name[name]["size"] > 0} for k, x in self.vdbs.items()]}

    def resolve(self, q):
        """Any way of naming a recording or unit -> list of interpretations, best first.
        Accepts: a recording name, uid:N / u:N, id:N / f:N (stored file id), #N / idx:N (position in the vdb index),
        a bare number (every reading that exists is returned), part of a name, or a word / syllable."""
        q = (q or "").strip()
        out = []
        v = self.vdb()

        def rec(kind, label, name, uid=None):
            if name is not None:
                out.append({"kind": kind, "label": label, "rec_name": name, "uid": uid})

        m = re.match(r"^(uid|u|id|fid|f|idx|pos|name)\s*[:=]\s*(.+)$", q, re.I)
        if q.startswith("#"):
            m = re.match(r"^(#)\s*(.+)$", q)
        kind, val = (m.group(1).lower(), m.group(2).strip()) if m else (None, q)
        num = int(val) if re.fullmatch(r"\d+", val) else None
        if kind in ("uid", "u", None) and num is not None and num < self.n:
            rec("uid", f"unit {num} ({self.label(self.pc[num])})", self.filenames.get(int(self.file_idx[num])), num)
        if kind in ("id", "fid", "f", None) and num is not None and num in self.filenames:
            rec("file_id", f"stored file id {num}", self.filenames[num])
        if kind in ("#", "idx", "pos", None) and num is not None and v and num in v.by_pos:
            rec("index", f"vdb index position {num}", v.by_pos[num]["name"])
        if kind in ("name", None) and num is None:
            if val in self.file_id or (v and val in v.by_name):
                rec("name", "recording name", val)
            else:
                lo = val.lower()
                for nm in sorted(self.file_id):
                    if lo in nm.lower():
                        rec("name_part", "name contains", nm)
                        if len(out) >= 60:
                            break
                for g, recs in self.ckls().items():
                    for r in recs:
                        if r["text"].lower() == lo:
                            rec("word" if "WORD" in g else "syllable", f"{g} \"{r['text']}\" units {r['span_start']}-{r['span_end']}", r["filename"], r["span_start"])
                            if len(out) >= 200:
                                break
        return out

    def rec_pcm(self, name, which=None):
        v = self.vdb(which)
        return (None, 8000) if v is None else (v.pcm(name), v.rate)

    def unit_pcm(self, u, which=None, pad_ms=0):
        v = self.vdb(which)
        name = self.filenames.get(int(self.file_idx[u]))
        if v is None or name is None:
            return None, 8000
        x = v.pcm(name)
        if x is None:
            return None, v.rate
        k = v.rate // 1000
        a = max(0, (int(self.lp[u]) - pad_ms) * k)
        b = min(len(x), (int(self.lp[u]) + int(self.dur[u]) + pad_ms) * k)
        return x[a:b], v.rate

    def waveform(self, name, which=None, max_points=2400):
        x, rate = self.rec_pcm(name, which)
        if x is None:
            return None
        n = len(x)
        if n <= max_points:
            return {"samples": x.tolist(), "sample_rate": rate, "total_samples": n}
        bucket = max(1, n // (max_points // 2))
        m = (n // bucket) * bucket
        y = x[:m].reshape(-1, bucket)
        s = np.empty(2 * len(y), np.int16)
        s[0::2], s[1::2] = y.min(1), y.max(1)
        return {"samples": s.tolist(), "sample_rate": rate, "total_samples": n, "downsampled": True, "bucket_size": bucket}

    # ---- pitch marks ----
    def pitch_marks(self, us):
        """{uid: [mark positions in ms from the unit start]} from <name>8.pmindex / .pmdata (big-endian, spfy's own files)"""
        def load():
            pi, pd = self.dir / f"{self.name}8.pmindex", self.dir / f"{self.name}8.pmdata"
            if not pi.exists() or not pd.exists():
                return None
            raw = pi.read_bytes()
            rate = struct.unpack_from(">I", raw, 0)[0] or 8000
            return rate, np.frombuffer(raw, ">u4", (len(raw) - 12) // 4, 12).reshape(-1, 2), np.frombuffer(pd.read_bytes(), ">i2")
        pm = self.memo("pm", load)
        if pm is None:
            return None
        rate, idx, data = pm
        out = {}
        for u in us:
            if u < len(idx):
                o, c = int(idx[u, 0]), int(idx[u, 1])
                out[int(u)] = (np.cumsum(data[o:o + c].astype(np.int64)) * 1000.0 / rate).round(2).tolist()
        return out

    # ---- simple chunks ----
    def list_info(self):
        b = self.chunk("LIST")
        if b is None:
            return None
        return {"type": b[:4].decode("latin-1"), "fields": {t: b[o:o + s].decode("latin-1").rstrip("\x00") for t, o, s in _chunks(b, 4, len(b))}}

    def vers(self):
        b = self.chunk("vers")
        if b is None:
            return None
        n = struct.unpack_from("<H", b, 0)[0]
        s = b[2:2 + n].decode("latin-1") if 0 < n <= len(b) - 2 else b.rstrip(b"\x00").decode("latin-1", "replace")
        return s

    def cnts(self):
        b = self.chunk("cnts")
        if b is None:
            return None
        a, c, n = struct.unpack_from("<III", b, 0)
        return {"n_halfphone_names": a, "n_feat_keys": c, "n_units": n, "unit_table_records": self.n}

    def feat_summary(self):
        return [{"key": f["key"], "count": len(f["values"]), "sample": [s for _, s in f["values"][:12]]} for f in self.feat]

    def feat_values(self, key):
        for f in self.feat:
            if f["key"] == key:
                return [{"id": i, "value": s} for i, s in f["values"]]
        return None

    def mean(self):
        b = self.chunk("mean")
        if b is None:
            return None
        n, nf = struct.unpack_from("<II", b, 0)
        a = np.frombuffer(b, "<f4", n * nf, 8).reshape(n, nf)
        names = ["duration", "dur_z", "pitch", "pitch_z", "voice", "voice_z", "power", "power_z"]
        feats = [names[i] if i < len(names) else f"f{i}" for i in range(nf)]
        rows = []
        for i in range(n):
            r = {feats[k]: round(float(a[i, k]), 4) for k in range(nf)}
            r.update({"index": i, "halfphone": self.hp_names.get(i, f"?{i}")})
            rows.append(r)
        return {"n_classes": n, "n_features": nf, "features": feats, "rows": rows}

    def hist(self):
        s = self.sub("hist")
        if "head" not in s or "data" not in s:
            return None
        n, start = struct.unpack_from("<Ii", s["head"], 0)
        a = np.frombuffer(s["data"], "<f4", n)
        return {"n_bins": n, "range_start": start, "bins": [{"bin": i, "z_score": start + i, "neg_log_p": round(float(a[i]), 4)} for i in range(n)]}

    # ---- trees ----
    @staticmethod
    def _tree(b):
        n = struct.unpack_from("<I", b, 0)[0]
        p, nodes = 4, []
        for _ in range(n):
            if p + 8 > len(b):
                break
            idx, yes = struct.unpack_from("<Ii", b, p)
            if yes < 0:
                if p + 20 > len(b):
                    break
                mean, var = struct.unpack_from("<ff", b, p + 12)
                nodes.append({"node_index": idx, "is_leaf": True, "yes_child": yes, "mean": round(mean, 4), "variance": round(var, 6)})
                p += 20
            else:
                if p + 16 > len(b):
                    break
                no, q = struct.unpack_from("<iI", b, p + 8)
                nodes.append({"node_index": idx, "is_leaf": False, "yes_child": yes, "no_child": no, "question_idx": q})
                p += 16
        return n, nodes

    def trees(self, tag):
        def build():
            b = self.chunk(tag)
            if b is None:
                return None
            labels, ques, trees = [], [], []
            for t, o, s in _chunks(b, 0, len(b)):
                d = b[o:o + s]
                if t == "trhd":
                    for t2, o2, s2 in _chunks(d, 0, len(d)):
                        z = [x for x in d[o2:o2 + s2].decode("latin-1").split("\x00") if x]
                        if t2 == "labl":
                            labels = z
                        elif t2 == "ques":
                            ques = z
                elif t == "tree":
                    n, nodes = self._tree(d)
                    leaves = [x for x in nodes if x["is_leaf"]]
                    k = len(trees)
                    trees.append({"tree_idx": k, "phone": self.label(k) if tag == "durt" else "", "n_nodes": n, "nodes": nodes,
                                  "n_leaves": len(leaves), "depth": self._depth(nodes),
                                  "leaf_min": min((x["mean"] for x in leaves), default=None), "leaf_max": max((x["mean"] for x in leaves), default=None)})
            return {"labels": labels, "questions": ques, "trees": trees}
        return self.memo("tree_" + tag, build)

    @staticmethod
    def _depth(nodes):
        by = {x["node_index"]: x for x in nodes}
        best, stack = 0, [(nodes[0]["node_index"], 1)] if nodes else []
        while stack:
            i, d = stack.pop()
            x = by.get(i)
            if x is None:
                continue
            best = max(best, d)
            if not x["is_leaf"]:
                stack += [(x["yes_child"], d + 1), (x["no_child"], d + 1)]
        return best

    def tree_summary(self, tag):
        t = self.trees(tag)
        if t is None:
            return None
        used = {}
        for tr in t["trees"]:
            for x in tr["nodes"]:
                if not x["is_leaf"]:
                    used[x["question_idx"]] = used.get(x["question_idx"], 0) + 1
        ques = [{"idx": i, "text": q, "uses": used.get(i, 0)} for i, q in enumerate(t["questions"])]
        return {"labels": t["labels"], "n_questions": len(t["questions"]), "questions": ques,
                "trees": [{k: tr[k] for k in ("tree_idx", "phone", "n_nodes", "n_leaves", "depth", "leaf_min", "leaf_max")} for tr in t["trees"]]}

    # ---- hash ----
    def _hash(self):
        def build():
            s = self.sub("hash")
            if "rows" not in s or "cell" not in s:
                return None
            rows = np.frombuffer(s["rows"], "<u4")
            nc = len(s["cell"]) // 8
            return rows, np.frombuffer(s["cell"], "<u4", nc), np.frombuffer(s["cell"], "<f4", nc, nc * 4)
        return self.memo("hash", build)

    def _hash_pairs(self):
        def build():
            rows, a, cost = self._hash()
            idx = np.flatnonzero(a < len(rows))
            r = a[idx].astype(np.int64)
            left = idx.astype(np.int64) - rows[r].astype(np.int64)
            ok = (left >= 0) & (left < self.n)
            return left[ok], r[ok], cost[idx[ok]]
        return self.memo("hash_pairs", build)

    def hash_stats(self):
        h = self._hash()
        if h is None:
            return None
        left, right, cost = self._hash_pairs()
        return {"n_rows": int(len(h[0])), "n_cells": int(len(h[1])), "n_pairs": int(len(left)),
                "zero_cost_pairs": int((cost == 0).sum()), "adjacent_pairs": int((right == left + 1).sum()),
                "cost_median": round(float(np.median(cost)), 4), "cost_max": round(float(cost.max()), 4), "missing_join_cost": MISSING_JOIN_COST}

    def hash_lookup(self, left, right):
        h = self._hash()
        if h is None:
            return None
        rows, a, cost = h
        out = {"left": left, "right": right, "hit": False, "cost": None}
        if 0 <= right < len(rows):
            i = int(rows[right]) + left
            if 0 <= i < len(a) and int(a[i]) == right:
                out.update({"hit": True, "cost": round(float(cost[i]), 6), "cell": i})
        free = right == left + 1 and 0 <= right < self.n and bool(self.cont[right])
        out["free_join"] = free
        out["verdict"] = ("free join: consecutive units, the right one continues the left" if free
                          else f"stored pair, cost {out['cost']}" if out["hit"]
                          else f"not stored: the engine charges the missing-join cost ({MISSING_JOIN_COST:g})")
        return out

    def hash_partners(self, uid, limit=200):
        if self._hash() is None:
            return None
        left, right, cost = self._hash_pairs()

        def pack(m, other):
            i = np.flatnonzero(m)
            i = i[np.argsort(cost[i], kind="stable")][:limit]
            return [{"uid": int(other[k]), "cost": round(float(cost[k]), 4), "phone": self.label(self.pc[other[k]]),
                     "rec_name": self.filenames.get(int(self.file_idx[other[k]]), "?")} for k in i]
        ml, mr = left == uid, right == uid
        return {"uid": uid, "n_as_left": int(ml.sum()), "n_as_right": int(mr.sum()), "as_left": pack(ml, right), "as_right": pack(mr, left)}

    # ---- prsl ----
    def _prsl(self):
        def build():
            b = self.chunk("prsl")
            if b is None:
                return None
            a = np.frombuffer(b, "<u4", len(b) // 4)
            n = int(a[0])
            keys, starts, counts = np.empty(n, np.int64), np.empty(n, np.int64), np.empty(n, np.int64)
            p = 1
            for i in range(n):
                c = int(a[p])
                keys[i], starts[i], counts[i] = a[p + 1], p + 2, c - 1
                p += 1 + c
            return a, keys, starts, counts
        return self.memo("prsl", build)

    def hp_name(self, c):
        """half-phone class id -> name; the id one past the last name is the wildcard of the back-off groups"""
        return "*" if int(c) == len(self.hp_names) else self.hp_names.get(int(c), f"?{c}")

    def prsl_key(self, key):
        left, c, r = key // 10000, (key // 100) % 100, key % 100
        return {"key": int(key), "left": left, "center": c, "right": r, "left_name": self.hp_name(left), "center_name": self.hp_name(c), "right_name": self.hp_name(r)}

    def prsl_stats(self):
        p = self._prsl()
        if p is None:
            return None
        _, keys, _, counts = p
        return {"n_groups": int(len(keys)), "total_candidates": int(counts.sum()), "avg_candidates": round(float(counts.mean()), 1),
                "min_candidates": int(counts.min()), "max_candidates": int(counts.max()),
                "halfphone_names": [{"id": i, "name": s} for i, s in sorted(self.hp_names.items())]}

    def prsl_group(self, key, limit=400):
        p = self._prsl()
        if p is None:
            return None
        a, keys, starts, counts = p
        i = int(np.searchsorted(keys, key))
        if i >= len(keys) or keys[i] != key:
            hit = np.flatnonzero(keys == key)
            if not len(hit):
                return None
            i = int(hit[0])
        c = a[starts[i]:starts[i] + counts[i]]
        d = self.prsl_key(int(key))
        d.update({"n_candidates": int(counts[i]), "candidates": [int(x) for x in c],
                  "detail": [{"rank": k, "uid": int(u), "phone": self.label(self.pc[u]) if u < self.n else "?",
                              "rec_name": self.filenames.get(int(self.file_idx[u]), "?") if u < self.n else "?",
                              "dur": int(self.dur[u]) if u < self.n else 0, "f0_mid": int(self.f0_mid[u]) if u < self.n else 0}
                             for k, u in enumerate(c[:limit])]})
        return d

    def prsl_find(self, left=None, center=None, right=None, limit=300):
        """groups whose key matches the given half-phone ids (None = any)"""
        p = self._prsl()
        if p is None:
            return None
        _, keys, _, counts = p
        m = np.ones(len(keys), bool)
        if left is not None:
            m &= keys // 10000 == left
        if center is not None:
            m &= (keys // 100) % 100 == center
        if right is not None:
            m &= keys % 100 == right
        i = np.flatnonzero(m)
        return {"total": int(len(i)), "groups": [dict(self.prsl_key(int(keys[k])), n_candidates=int(counts[k])) for k in i[:limit]]}

    def prsl_of_uid(self, uid):
        p = self._prsl()
        if p is None:
            return None
        a, keys, starts, counts = p
        out = []
        hits = np.flatnonzero(a == uid)
        for h in hits:
            i = int(np.searchsorted(starts, h, side="right") - 1)
            if i >= 0 and starts[i] <= h < starts[i] + counts[i]:
                out.append(dict(self.prsl_key(int(keys[i])), n_candidates=int(counts[i]), rank=int(h - starts[i])))
        return {"uid": uid, "groups": out}

    def hp_id(self, s):
        """half-phone given as an id or a name -> id"""
        if s is None or s == "":
            return None
        if re.fullmatch(r"\d+", str(s)):
            return int(s)
        if s == "*":
            return len(self.hp_names)
        for i, nm in self.hp_names.items():
            if nm == s:
                return i
        return -1

    # ---- ccos ----
    def ccos(self):
        s = self.sub("ccos")
        n = len(self.labels)
        tri = n * (n - 1) // 2
        return {"n_labels": n, "labels": self.labels, "n_halfphone_classes": 2 * n, "n_slots": 4, "triangle": tri,
                "data_size": len(s.get("data", b"")), "expected_size": 2 * n * 4 * (8 + tri * 4),
                "description": "Context cost tables. For each half-phone class (label x left / right half) and each of the 4 context "
                               "slots (two sounds before, two after) one symmetric label x label table: the cost of a candidate whose "
                               "recorded neighbour in that slot is sound i when the target wants sound j. Stored as the lower triangle; "
                               "the engine uses (raw + 0.1) x a per-slot scale."}

    def ccos_matrix(self, hp, slot):
        s = self.sub("ccos")
        n = len(self.labels)
        tri = n * (n - 1) // 2
        per = 8 + tri * 4
        o = (hp * 4 + slot) * per
        b = s.get("data", b"")
        if o + per > len(b):
            return None
        vh, vs = struct.unpack_from("<II", b, o)
        t = np.frombuffer(b, "<f4", tri, o + 8)
        m = np.zeros((n, n), np.float32)
        il = np.tril_indices(n, -1)
        m[il] = t
        m = m + m.T
        return {"hp": hp, "slot": slot, "validator": [vh, vs], "phone": self.label(hp % n), "half": "L" if hp < n else "R",
                "labels": self.labels, "matrix": np.round(m, 4).tolist()}

    # ---- ckls / cklx ----
    def ckls(self):
        """{group: [{seq, text, span_start, span_end, filename}]}"""
        def build():
            b = self.chunk("ckls")
            out = {}
            if b is None:
                return out
            ng = struct.unpack_from("<I", b, 0)[0]
            p = 4
            try:
                for _ in range(ng):
                    g, p = _lstr(b, p)
                    n = struct.unpack_from("<I", b, p)[0]
                    p += 4
                    recs = []
                    for _ in range(n):
                        seq = struct.unpack_from("<I", b, p)[0]
                        text, p = _lstr(b, p + 4)
                        a, z = struct.unpack_from("<II", b, p)
                        fn, p = _lstr(b, p + 8)
                        recs.append({"seq": seq, "text": text, "span_start": a, "span_end": z, "filename": fn})
                    out[g] = recs
            except struct.error:
                pass
            return out
        return self.memo("ckls", build)

    def ckls_by_recording(self):
        def build():
            out = {}
            for g, recs in self.ckls().items():
                for r in recs:
                    out.setdefault(r["filename"], {}).setdefault(g, []).append({"text": r["text"], "span_start": r["span_start"], "span_end": r["span_end"], "seq": r["seq"]})
            return out
        return self.memo("ckls_rec", build)

    def span_of(self, uid):
        """the word / syllable span holding a unit, widest first -> {group, text, span_start, span_end} or None"""
        def build():
            out = {}
            for g, recs in self.ckls().items():
                a = np.array([r["span_start"] for r in recs], np.int64)
                o = np.argsort(a, kind="stable")
                out[g] = (a[o], np.array([recs[i]["span_end"] for i in o], np.int64), o)
            return out
        idx = self.memo("span_idx", build)
        best = None
        for g, (a, z, o) in idx.items():
            i = int(np.searchsorted(a, uid, side="right") - 1)
            if i >= 0 and z[i] >= uid:
                r = self.ckls()[g][int(o[i])]
                if best is None or r["span_end"] - r["span_start"] > best["span_end"] - best["span_start"]:
                    best = {"group": g, "text": r["text"], "span_start": r["span_start"], "span_end": r["span_end"]}
        return best

    def ckls_record(self, r):
        a, z = r["span_start"], r["span_end"]
        d = dict(r)
        if 0 <= a <= z < self.n:
            d["n_units"] = z - a + 1
            d["phones"] = " ".join(self.label(self.pc[u]) for u in range(a, z + 1, 2))
            d["start_ms"] = int(self.lp[a])
            d["dur_ms"] = int(self.lp[z] + self.dur[z] - self.lp[a])
            d["whole"] = bool(self.cont[a + 1:z + 1].all()) if z > a else True
        return d

    def ckls_page(self, group, page=0, per_page=50, q="", rec="", uid=None):
        recs = self.ckls().get(group, [])
        if q:
            ql = q.lower()
            recs = [r for r in recs if ql in r["text"].lower()]
        if rec:
            recs = [r for r in recs if r["filename"] == rec]
        if uid is not None:
            recs = [r for r in recs if r["span_start"] <= uid <= r["span_end"]]
        return {"group": group, "groups": {g: len(v) for g, v in self.ckls().items()}, "total": len(recs), "page": page, "per_page": per_page,
                "items": [self.ckls_record(r) for r in recs[page * per_page:(page + 1) * per_page]]}

    def cklx(self):
        """{group: [{key, postings:[ckls record positions]}]}"""
        def build():
            b = self.chunk("cklx")
            out = {}
            if b is None:
                return out
            ng = struct.unpack_from("<I", b, 0)[0]
            p = 4
            try:
                for _ in range(ng):
                    g, p = _lstr(b, p)
                    n = struct.unpack_from("<I", b, p)[0]
                    p += 4
                    ents = []
                    for _ in range(n):
                        key, p = _lstr(b, p)
                        c = struct.unpack_from("<I", b, p)[0]
                        ents.append({"key": key, "postings": list(struct.unpack_from(f"<{c}I", b, p + 4))})
                        p += 4 + 4 * c
                    out[g] = ents
            except struct.error:
                pass
            return out
        return self.memo("cklx", build)

    def cklx_page(self, group, page=0, per_page=50, q=""):
        ents = self.cklx().get(group, [])
        if q:
            ql = q.lower()
            ents = [e for e in ents if ql in e["key"].lower()]
        recs = self.ckls().get(group, [])
        items = []
        for e in ents[page * per_page:(page + 1) * per_page]:
            occ = [self.ckls_record(recs[i]) for i in e["postings"][:40] if i < len(recs)]
            items.append({"key": e["key"], "posting_count": len(e["postings"]), "postings": e["postings"][:40], "occurrences": occ})
        return {"group": group, "groups": list(self.cklx()), "group_counts": {g: len(v) for g, v in self.cklx().items()},
                "items": items, "total": len(ents), "page": page, "per_page": per_page}

    # ---- vcf and the other files of the folder ----
    def vcf(self):
        def build():
            p = self.dir / f"{self.name}.vcf"
            if not p.exists():
                c = sorted(self.dir.glob("*.vcf"))
                if not c:
                    return None
                p = c[0]
            enc = [0xDD, 0xDC, 0xDF, 0xDE, 0xD9, 0xD8, 0xDB, 0xDA, 0xD5, 0xD4, 0xAC, 0xAF, 0xAE, 0xA9, 0xA8, 0xAB]
            dec = {c: n for n, c in enumerate(enc)}
            raw = p.read_bytes()
            try:
                xml = bytes((dec[raw[i]] << 4) | dec[raw[i + 1]] for i in range(0, len(raw) - 1, 2)).decode("latin-1")
            except KeyError:
                xml = raw.decode("latin-1")
            scalars, lists, matrices = [], [], {}
            for name, body in re.findall(r'<param name="tts\.voiceCfg\.([^"]+)">(.*?)</param>', xml, re.S):
                named = re.findall(r'<namedValue name="([^"]*)">\s*([^<]*?)\s*</namedValue>', body)
                vals = [x.strip() for x in re.findall(r"<value>\s*([^<]*?)\s*</value>", body)]
                if named:
                    parts = name.split(".")
                    if len(parts) >= 3 and parts[0] == "proscost":
                        matrices.setdefault(".".join(parts[1:-1]), []).append({"row": parts[-1], "cells": [{"col": k, "value": v} for k, v in named]})
                    else:
                        lists.append({"name": name, "values": [{"name": k, "value": v} for k, v in named]})
                elif len(vals) == 1:
                    scalars.append({"name": name, "value": vals[0]})
                else:
                    lists.append({"name": name, "values": [{"name": str(i), "value": v} for i, v in enumerate(vals)]})
            mats = []
            for nm, rows in matrices.items():
                cols = [c["col"] for c in rows[0]["cells"]]
                mats.append({"name": nm, "cols": cols, "rows": [{"row": r["row"], "values": [dict((c["col"], c["value"]) for c in r["cells"]).get(k, "") for k in cols]} for r in rows]})
            return {"file": p.name, "size": len(raw), "scalars": scalars, "lists": lists, "matrices": mats, "xml": xml}
        return self.memo("vcf", build)

    def files(self):
        out = []
        for p in sorted(self.dir.iterdir()):
            if p.is_file():
                d = {"file": p.name, "size": p.stat().st_size}
                if p.name in self.vdbs:
                    v = self.vdbs[p.name]
                    d.update({"what": f"audio, {v.rate} Hz {v.kind}, {len(v.entries)} recordings"
                                      + (" (the 16 kHz option)" if p.name == f"{self.name}16.vdb" else ""),
                              "default": p.name == self.default_vdb})
                elif lfs_pointer(p):
                    d["what"] = "Git LFS pointer, not the file itself: counts as absent"
                else:
                    # .s2m-enable is a bare dot-file, which has no suffix of its own
                    ext = p.suffix.lower() or p.name.lower()
                    d["what"] = {".vin": "unit index", ".vcf": "voice config (selector weights, cost matrices)", ".pmindex": "pitch marks, per-unit index (spfy)",
                                 ".pmdata": "pitch marks, periods (spfy)", ".s2m": "2.x unit pins (retired)", ".s2r": "Speechify 2 mode phrase rules (spfy)",
                                 ".s215": "Speechify 2 mode: the voice's learned 2.1.5 selector model (spfy)",
                                 ".s2m-enable": "Speechify 2 mode on by default for this voice (spfy; contents ignored)",
                                 ".apat": "audio patches (retired Speechify 2 table)", ".xml": "engine config", ".json": "voice manifest", ".ftab": "final-word table (spfy)",
                                 ".utab": "unit table overrides (spfy)"}.get(ext, "")
                out.append(d)
        return out

    def synth_options(self):
        """What spfy_synth --list-voices --json reports beside the 8 kHz voice: the 16 kHz bank (--16k), the Speechify 2
        model (-2), and whether the voice turns that mode on by itself (.s2m-enable). File names, "" when absent; a Git
        LFS pointer counts as absent."""
        def have(fn):
            p = self.dir / fn
            return fn if p.is_file() and not lfs_pointer(p) else ""
        return {"vdb16": have(f"{self.name}16.vdb"), "s215": have(f"{self.name}.s215"), "s2r": have(f"{self.name}.s2r"),
                "s2m_default": (self.dir / ".s2m-enable").exists()}

    def overview(self):
        man = None
        p = self.dir / "voice.json"
        if p.exists():
            try:
                man = json.loads(p.read_text(encoding="utf-8", errors="replace"))
            except ValueError:
                man = None
        return {"lang": self.lang, "name": self.name, "n_units": self.n, "unit_version": self.unit_ver, "n_labels": len(self.labels), "labels": self.labels,
                "n_recordings": len(self.filenames), "n_holes": int(self.hole_before.sum()), "default_vdb": self.default_vdb,
                "vdbs": [{"file": k, "rate": v.rate, "kind": v.kind, "n": len(v.entries)} for k, v in self.vdbs.items()],
                "synth": self.synth_options(), "files": self.files(), "manifest": man, "info": self.list_info(), "version": self.vers()}


def discover(root):
    """[{lang, name}] for every <lang>/<voice>/<voice>.vin under root"""
    out = []
    root = Path(root)
    for ld in sorted(root.iterdir()):
        if not ld.is_dir() or not LANG_RE.match(ld.name):
            continue
        for vd in sorted(ld.iterdir()):
            if vd.is_dir() and (vd / f"{vd.name}.vin").exists() and not vd.name.startswith("__"):
                out.append({"lang": ld.name, "name": vd.name, "id": f"{ld.name}/{vd.name}", "vin": f"{ld.name}/{vd.name}/{vd.name}.vin"})
    return out


_voices = {}
_voices_lock = threading.Lock()


def get(root, voice_id):
    """voice_id = 'lang/name' or a bare name (first language that has it)"""
    if "/" not in voice_id:
        hit = [v for v in discover(root) if v["name"] == voice_id]
        if not hit:
            return None
        voice_id = hit[0]["id"]
    if voice_id not in _voices:
        lang, name = voice_id.split("/", 1)
        if not LANG_RE.match(lang) or not re.fullmatch(r"[A-Za-z0-9_]+", name) or not (Path(root) / lang / name / f"{name}.vin").exists():
            return None
        # the page asks for a new voice from several requests at once; load it once
        with _voices_lock:
            if voice_id not in _voices:
                _voices[voice_id] = Voice(root, lang, name)
    return _voices[voice_id]
