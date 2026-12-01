"""SPZ1 / SPZ2: lossless (qstep=1) or near-lossless closed-loop quantized (qstep>1) coding of one VDB entry's PCM16
samples, keeping only listed spans (the rest decodes as zeros).
Per span, blocks of 256 samples: 2-bit fixed-predictor order (0-3, FLAC's fixed predictors) + 4-bit Rice parameter,
then the Rice-coded zigzag residuals (unary quotient as 1-bits ended by a 0, then k low bits; a quotient of 32 or
more is an escape: 32 ones, a 0, then the zigzag value in 21 raw bits). The predictor history runs on across blocks
within a span and starts from zeros at each span start. Bits are packed MSB first.
Entry blob: u32 n_samples, u16 n_spans, n_spans x (u32 start, u32 len), u32 n_bits, packed bits.
  encode_entry(x, spans, qstep=1) -> bytes;  decode_entry(blob, qstep=1) -> int16 array"""
import ctypes
import os
import struct
import subprocess
from pathlib import Path

import numpy as np

BLOCK = 256
ESC = 32
RAW = 21
_FAST_LIB = None


def _get_fast_lib():
    global _FAST_LIB
    if _FAST_LIB is not None:
        return _FAST_LIB
    try:
        cdir = Path("/home/wags/ctmp/spfy_vdb_cache_tools")
        cdir.mkdir(parents=True, exist_ok=True)
        so = cdir / "_spz2_fast_v1.so"
        if not so.exists():
            src = cdir / f"_spz2_fast_v1_{os.getpid()}.c"
            tmp = cdir / f"_spz2_fast_v1_{os.getpid()}.so"
            src.write_text(r"""
#include <stdint.h>
void spz2_quant_span(const int16_t *x, int n, int qstep, uint8_t *hdrs, uint32_t *z_out) {
    int32_t h0 = 0, h1 = 0, h2 = 0;
    int half = qstep >> 1;
    for (int o0 = 0, bi = 0; o0 < n; o0 += 256, ++bi) {
        int bl = (n - o0 < 256) ? (n - o0) : 256;
        int best_b = 0x7fffffff, best_k = 0, best_ord = 0;
        int32_t best_h0 = 0, best_h1 = 0, best_h2 = 0;
        uint32_t cand_z[4][256];
        for (int ord = 0; ord < 4; ++ord) {
            int32_t c0 = h0, c1 = h1, c2 = h2;
            for (int i = 0; i < bl; ++i) {
                int32_t pred = ord == 0 ? 0 : ord == 1 ? c2 : ord == 2 ? (2 * c2 - c1) : (3 * c2 - 3 * c1 + c0);
                int32_t diff = (int32_t)x[o0 + i] - pred;
                int32_t rq = diff >= 0 ? (diff + half) / qstep : -((-diff + half) / qstep);
                int32_t val = pred + rq * qstep;
                if (val > 32767) val = 32767;
                else if (val < -32768) val = -32768;
                c0 = c1; c1 = c2; c2 = val;
                cand_z[ord][i] = rq >= 0 ? (uint32_t)(2 * rq) : (uint32_t)(-2 * rq - 1);
            }
            for (int k = 0; k < 16; ++k) {
                int b = 0;
                for (int i = 0; i < bl; ++i) {
                    uint32_t q = cand_z[ord][i] >> k;
                    b += (q >= 32u) ? (32 + 1 + 21) : ((int)q + 1 + k);
                }
                if (b < best_b) {
                    best_b = b; best_k = k; best_ord = ord;
                    best_h0 = c0; best_h1 = c1; best_h2 = c2;
                }
            }
        }
        hdrs[bi] = (uint8_t)((best_ord << 4) | best_k);
        for (int i = 0; i < bl; ++i) z_out[o0 + i] = cand_z[best_ord][i];
        h0 = best_h0; h1 = best_h1; h2 = best_h2;
    }
}
""")
            subprocess.run(["gcc", "-O3", "-shared", "-fPIC", str(src), "-o", str(tmp)], check=True)
            src.unlink(missing_ok=True)
            tmp.replace(so)
        lib = ctypes.CDLL(str(so))
        lib.spz2_quant_span.argtypes = [
            ctypes.POINTER(ctypes.c_int16), ctypes.c_int, ctypes.c_int,
            ctypes.POINTER(ctypes.c_uint8), ctypes.POINTER(ctypes.c_uint32),
        ]
        _FAST_LIB = lib
    except Exception:
        _FAST_LIB = False
    return _FAST_LIB


def _zig(r):
    return np.where(r >= 0, 2 * r, -2 * r - 1).astype(np.int64)


def _bits_for(z):
    best = None
    for k in range(16):
        q = z >> k
        esc = q >= ESC
        b = int(np.sum(np.where(esc, ESC + 1 + RAW, q + 1 + k)))
        if best is None or b < best[0]:
            best = (b, k)
    return best


def _pack(fields):
    """fields: list of (value_array, width_array) in order -> packed bytes, n_bits"""
    vals = np.concatenate([f[0] for f in fields]).astype(np.uint64)
    wid = np.concatenate([f[1] for f in fields]).astype(np.int64)
    n_bits = int(wid.sum())
    out = np.zeros(n_bits, np.uint8)
    pos = np.concatenate([[0], np.cumsum(wid)[:-1]])
    maxw = int(wid.max()) if len(wid) else 0
    for b in range(maxw):
        sel = wid > b
        bit = (vals[sel] >> (wid[sel] - 1 - b).astype(np.uint64)) & 1
        out[pos[sel] + b] = bit.astype(np.uint8)
    return np.packbits(out).tobytes(), n_bits


def _span_fields(x):
    fields = []
    H = np.concatenate([np.zeros(3, np.int64), x.astype(np.int64)])
    for o0 in range(0, len(x), BLOCK):
        seg = H[o0:o0 + 3 + BLOCK]
        s = seg[3:]
        best = None
        for order in range(4):
            if order == 0:
                r = s
            elif order == 1:
                r = s - seg[2:-1]
            elif order == 2:
                r = s - 2 * seg[2:-1] + seg[1:-2]
            else:
                r = s - 3 * seg[2:-1] + 3 * seg[1:-2] - seg[:-3]
            z = _zig(r)
            b, k = _bits_for(z)
            if best is None or b < best[0]:
                best = (b, k, order, z)
        _, k, order, z = best
        fields.append((np.array([(order << 4) | k]), np.array([6])))
        q = z >> k
        esc = q >= ESC
        # unary: q ones then a zero == value (2^(q+1) - 2) in q+1 bits; escape: 32 ones, zero, raw
        un_v = np.where(esc, (1 << (ESC + 1)) - 2, (1 << (q + 1)) - 2)
        un_w = np.where(esc, ESC + 1, q + 1)
        lo_v = np.where(esc, z, z & ((1 << k) - 1))
        lo_w = np.where(esc, RAW, k)
        inter_v = np.empty(2 * len(z), np.int64)
        inter_w = np.empty(2 * len(z), np.int64)
        inter_v[0::2], inter_v[1::2] = un_v, lo_v
        inter_w[0::2], inter_w[1::2] = un_w, lo_w
        keep = inter_w > 0
        fields.append((inter_v[keep], inter_w[keep]))
    return fields


def _append_block_fields(fields, hdr_val, z):
    k = int(hdr_val) & 15
    fields.append((np.array([int(hdr_val)], np.int64), np.array([6], np.int64)))
    q = z >> k
    esc = q >= ESC
    un_v = np.where(esc, (1 << (ESC + 1)) - 2, (1 << (q + 1)) - 2)
    un_w = np.where(esc, ESC + 1, q + 1)
    lo_v = np.where(esc, z, z & ((1 << k) - 1))
    lo_w = np.where(esc, RAW, k)
    inter_v = np.empty(2 * len(z), np.int64)
    inter_w = np.empty(2 * len(z), np.int64)
    inter_v[0::2], inter_v[1::2] = un_v, lo_v
    inter_w[0::2], inter_w[1::2] = un_w, lo_w
    keep = inter_w > 0
    fields.append((inter_v[keep], inter_w[keep]))


def _span_fields_q(x, qstep):
    x = np.ascontiguousarray(x, dtype=np.int16)
    n = len(x)
    if n == 0:
        return []
    fields = []
    lib = _get_fast_lib()
    if lib:
        nb = (n + BLOCK - 1) // BLOCK
        hdrs = np.empty(nb, dtype=np.uint8)
        z_all = np.empty(n, dtype=np.uint32)
        lib.spz2_quant_span(
            x.ctypes.data_as(ctypes.POINTER(ctypes.c_int16)), n, int(qstep),
            hdrs.ctypes.data_as(ctypes.POINTER(ctypes.c_uint8)),
            z_all.ctypes.data_as(ctypes.POINTER(ctypes.c_uint32)),
        )
        z64 = z_all.astype(np.int64)
        for bi, o0 in enumerate(range(0, n, BLOCK)):
            _append_block_fields(fields, int(hdrs[bi]), z64[o0:min(n, o0 + BLOCK)])
        return fields
    h0 = h1 = h2 = 0
    half = qstep // 2
    for o0 in range(0, n, BLOCK):
        bl = min(BLOCK, n - o0)
        best = None
        for order in range(4):
            c0, c1, c2 = h0, h1, h2
            rq_arr = np.empty(bl, np.int64)
            for i in range(bl):
                pred = 0 if order == 0 else c2 if order == 1 else (2 * c2 - c1) if order == 2 else (3 * c2 - 3 * c1 + c0)
                diff = int(x[o0 + i]) - pred
                rq = (diff + half) // qstep if diff >= 0 else -((-diff + half) // qstep)
                val = max(-32768, min(32767, pred + rq * qstep))
                c0, c1, c2 = c1, c2, val
                rq_arr[i] = rq
            z = _zig(rq_arr)
            b, k = _bits_for(z)
            if best is None or b < best[0]:
                best = (b, k, order, z, c0, c1, c2)
        _, k, order, z, h0, h1, h2 = best
        _append_block_fields(fields, (order << 4) | k, z)
    return fields


def encode_entry(x, spans, qstep=1):
    x = np.asarray(x, np.int16)
    qstep = int(qstep)
    fields = []
    for a, n in spans:
        fields += _span_fields(x[a:a + n]) if qstep == 1 else _span_fields_q(x[a:a + n], qstep)
    packed, n_bits = _pack(fields) if fields else (b"", 0)
    head = struct.pack("<IH", len(x), len(spans)) + b"".join(struct.pack("<II", a, n) for a, n in spans)
    return head + struct.pack("<I", n_bits) + packed


class _Bits:
    def __init__(self, data):
        self.b = np.unpackbits(np.frombuffer(data, np.uint8))
        self.p = 0

    def read(self, w):
        v = 0
        for i in range(w):
            v = (v << 1) | int(self.b[self.p + i])
        self.p += w
        return v

    def unary(self):
        q = 0
        while self.b[self.p]:
            q += 1
            self.p += 1
        self.p += 1
        return q


def decode_entry(blob, qstep=1):
    qstep = int(qstep)
    n, ns = struct.unpack_from("<IH", blob, 0)
    spans = [struct.unpack_from("<II", blob, 6 + 8 * i) for i in range(ns)]
    o = 6 + 8 * ns
    n_bits = struct.unpack_from("<I", blob, o)[0]
    br = _Bits(blob[o + 4:])
    y = np.zeros(n, np.int64)
    for a, ln in spans:
        h = [0, 0, 0]
        for o0 in range(0, ln, BLOCK):
            hdr = br.read(6)
            order, k = hdr >> 4, hdr & 15
            for i in range(min(BLOCK, ln - o0)):
                q = br.unary()
                if q >= ESC:
                    z = br.read(RAW)
                else:
                    z = (q << k) | br.read(k)
                r = ((z >> 1) if not (z & 1) else -((z + 1) >> 1)) * qstep
                if order == 0:
                    v = r
                elif order == 1:
                    v = r + h[2]
                elif order == 2:
                    v = r + 2 * h[2] - h[1]
                else:
                    v = r + 3 * h[2] - 3 * h[1] + h[0]
                if qstep > 1:
                    v = max(-32768, min(32767, v))
                y[a + o0 + i] = v
                h = [h[1], h[2], v]
    assert br.p == n_bits or br.p <= n_bits
    return y.astype(np.int16)
