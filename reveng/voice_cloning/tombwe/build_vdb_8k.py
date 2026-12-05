"""A 16 kHz bank for any Speechify voice that only has an 8 kHz one, made the way tom16.vdb was ("SBR top only",
picked by ear 2026-10-29): per recording, the 8 kHz audio x2 below 4 kHz, plus the SBR high band from the Tom-BWE
model, the 50 Hz high-pass and the limiter. Same entry names; every 16 kHz entry is exactly twice its 8 kHz length,
so the voice's .vin addresses it unchanged. Written as PCM16, then re-coded losslessly as SPZ (checked entry by
entry before the file is kept). The default model is Tom-taught (checkpoint/g_00020000, male voices); for a female
voice use the Ava-taught one, --ckpt checkpoint/ava/g_00020000 (jill16.vdb, 2026-12-05).
  python build_vdb_8k.py VOICE8.vdb OUT16.vdb [--ckpt CHECKPOINT] [--pcm16]"""
import argparse
import json
import struct
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import torch
from scipy import signal as sg
from tqdm import tqdm

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "AP-BWE"))
sys.path.insert(0, str(HERE))
from tb_paths import BUILD_TOOLS, CKPT  # noqa: E402

sys.path.insert(0, str(BUILD_TOOLS))
from datasets.dataset import amp_pha_istft, amp_pha_stft  # noqa: E402
from env import AttrDict  # noqa: E402
from models.model import APNet_BWE_Model  # noqa: E402

from build_vdb import HP_PAD, HP_SOS, MIN_LEN, limit  # noqa: E402
from sbr import _HP, hb_gate, sbr_hb  # noqa: E402
from skin_bake import vdb_parts, write_vdb  # noqa: E402

PCM16_FMT = struct.pack("<HHIIHH", 1, 1, 16000, 32000, 2, 16)


def ulaw_table():
    u = ~np.arange(256, dtype=np.int32) & 0xFF
    t = (((u & 0x0F) << 3) + 0x84) << ((u & 0x70) >> 4)
    return np.where(u & 0x80, 0x84 - t, t - 0x84).astype(np.int16)


class Expander:
    """hb_gain (dB) and hb_top (Hz, a low-pass on the added band) are per-voice adjustments; the defaults are
    tom16.vdb's recipe, sbr.with_sbr exactly."""

    def __init__(self, ck, dev="cuda", hb_gain=0.0, hb_top=None):
        self.h = AttrDict(json.loads((ck.parent / "config.json").read_text()))
        self.dev = dev
        self.gain = 10 ** (hb_gain / 20)
        self.top = sg.butter(8, hb_top, "low", fs=16000, output="sos") if hb_top else None
        self.lp = -_HP.copy()
        self.lp[len(self.lp) // 2] += 1
        self.model = APNet_BWE_Model(self.h).to(dev)
        self.model.load_state_dict(torch.load(ck, map_location=dev, weights_only=False)["generator"])
        self.model.eval()

    def __call__(self, x8):
        """x8: float audio at 8 kHz (full scale 1.0) -> int16 at 16 kHz, exactly 2 * len(x8) samples."""
        h, n = self.h, 2 * len(x8)
        if not n:
            return np.zeros(0, np.int16)
        up = sg.resample_poly(np.asarray(x8, np.float64), 2, 1)[:n]
        up = np.pad(up, (0, n - len(up)))
        if n < MIN_LEN:
            y = up
        else:
            with torch.no_grad():
                xi = torch.tensor(up, dtype=torch.float32, device=self.dev)[None]
                m, p, _ = amp_pha_stft(xi, h.n_fft, h.hop_size, h.win_size)
                mg, pg, _ = self.model(m, p)
                full = amp_pha_istft(mg, pg, h.n_fft, h.hop_size, h.win_size)[0].cpu().numpy()
            full = np.pad(full, (0, max(0, n - len(full))))[:n]
            base = sg.oaconvolve(up, self.lp, mode="same")
            hb = hb_gate(sbr_hb(full), base)
            if self.top is not None:
                hb = sg.sosfiltfilt(self.top, hb)
            y = base + hb * self.gain
        if len(y) > 3 * HP_PAD:
            y = sg.sosfiltfilt(HP_SOS, y, padtype="even", padlen=HP_PAD)
        return np.clip(np.round(limit(y * 32768)), -32768, 32767).astype(np.int16)


def bank8(path):
    """-> (raw buffer, chunk list, [(name, int16 samples at 8 kHz)]) of a u-law 8 kHz VDB."""
    buf, chunks, ents = vdb_parts(path)
    fmt = next(struct.unpack_from("<HHIIHH", buf, o) for f, o, s in chunks if f == b"fmt ")
    if fmt[0] != 7 or fmt[2] != 8000:
        sys.exit(f"{path}: expected 8 kHz u-law, got fmt {fmt}")
    d = next(o for f, o, s in chunks if f == b"data")
    raw = np.frombuffer(buf, np.uint8, count=ents[-1][0], offset=d)
    dec = ulaw_table()
    recs = [(ents[i][1], dec[raw[ents[i][0]:ents[i + 1][0]]]) for i in range(len(ents) - 1)]
    return buf, chunks, recs


def spz_one(a):
    from spz import decode_entry, encode_entry
    k, x = a
    blob = encode_entry(x, [(0, len(x))])
    y = np.asarray(decode_entry(blob), np.int16)
    return k, blob, len(y) == len(x) and bool(np.array_equal(y, x))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("src", type=Path)
    ap.add_argument("dst", type=Path)
    ap.add_argument("--ckpt", type=Path, default=CKPT)
    ap.add_argument("--pcm16", action="store_true", help="keep linear PCM16 instead of SPZ")
    ap.add_argument("--hb-gain", type=float, default=0.0, help="dB on the added band (default 0)")
    ap.add_argument("--hb-top", type=float, default=None, help="low-pass the added band at this many Hz")
    ap.add_argument("--limit", type=int, default=0, help="only the first N recordings (a test bank)")
    a = ap.parse_args()
    buf, chunks, recs = bank8(a.src)
    if a.limit:
        recs = recs[:a.limit]
    info = next(bytes(buf[o:o + s]) for f, o, s in chunks if f == b"LIST")
    ex = Expander(a.ckpt, hb_gain=a.hb_gain, hb_top=a.hb_top)
    out, short = [], 0
    for name, x in tqdm(recs, desc=a.src.name):
        y = ex(x.astype(np.float64) / 32768.0)
        short += len(y) < MIN_LEN
        out.append(y)
    names = [n for n, _ in recs]
    if a.pcm16:
        write_vdb(a.dst, a.src, names, {n: y.astype("<i2").tobytes() for n, y in zip(names, out)},
                  fmt=PCM16_FMT, info=info)
        print(f"wrote {a.dst}: {len(names)} entries PCM16, {short} shorter than {MIN_LEN} samples kept as 8 kHz x2")
        return
    from mara_cut import TAG_SPZ
    from mara_cut2 import write_vdb as write_spz_vdb
    with ProcessPoolExecutor(16) as pool:
        res = sorted(pool.map(spz_one, list(enumerate(out)), chunksize=16))
    bad = [names[k] for k, _, ok in res if not ok]
    if bad:
        sys.exit(f"{len(bad)} entries do not decode back (first {bad[0]}); nothing written")
    blobs = [b for _, b, _ in res]
    pcm = [y.astype("<i2").tobytes() for y in out]
    table, o = bytearray(), 0
    for b in blobs:
        table += struct.pack("<II", o, len(b))
        o += len(b)
    data = b"SPZ1" + struct.pack("<II", len(blobs), sum(len(p) for p in pcm)) + bytes(table) + b"".join(blobs)
    # indx keeps the PCM16 byte offsets, as in every SPZ bank; only data holds the coded entries
    write_spz_vdb(a.dst, chunks, buf, [n.encode("latin-1") for n in names], pcm,
                  fmt_payload=struct.pack("<H", TAG_SPZ) + PCM16_FMT[2:], data_override=data)
    print(f"wrote {a.dst}: {len(names)} entries, {sum(len(y) for y in out)} samples at 16 kHz, "
          f"{a.dst.stat().st_size / 1048576:.1f} MiB SPZ (every entry decodes back); "
          f"{short} shorter than {MIN_LEN} samples kept as 8 kHz x2")


if __name__ == "__main__":
    main()
