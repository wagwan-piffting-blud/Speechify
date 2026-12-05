"""Build a tom16.vdb: per recording, tom8 x2 below 4 kHz + the SBR high band from the Tom-BWE model ("SBR top only",
picked by ear 2026-10-29). Header and indx are copied byte-for-byte from the AudioSR tom16.vdb; only data changes.
  python build_vdb.py CHECKPOINT [OUT=<TOMBWE_SCRATCH>/tom16_sbr<steps//1000>k.vdb]
Needs that AudioSR bank (tb_paths.ASR) and TOM8 (python tb_paths.py tom8). build_vdb_8k.py does the same from any
8 kHz bank alone and is the one to use now."""
import json
import shutil
import sys
from pathlib import Path

import numpy as np
import torch
from scipy import signal as sg
from scipy.ndimage import minimum_filter1d
from tqdm import tqdm

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "AP-BWE"))
from datasets.dataset import amp_pha_istft, amp_pha_stft  # noqa: E402
from env import AttrDict  # noqa: E402
from models.model import APNet_BWE_Model  # noqa: E402

from sbr import with_sbr  # noqa: E402
from tb_paths import ASR, SCRATCH, TOM8  # noqa: E402

MIN_LEN = 2048
# tom8 is already high-passed near 65 Hz, but carries occasional slow pressure drifts (5-40 Hz humps at -23 dBFS);
# a unit cut mid-drift steps straight into the following pause and clicks (2026-10-29, "forties." in s3).
HP_SOS = sg.butter(4, 50, "high", fs=16000, output="sos")
HP_PAD = 1600


def vdb_layout(path):
    """-> (data chunk file offset, data size in bytes, [(start sample at 16 kHz, name)])."""
    import struct
    raw = np.fromfile(path, dtype=np.uint8)
    buf = (raw ^ np.uint8(0xCE)).tobytes()
    out, p, end = {}, 12, 8 + struct.unpack_from("<I", buf, 4)[0]
    while p + 8 <= end:
        fcc, size = buf[p:p + 4], struct.unpack_from("<I", buf, p + 4)[0]
        out[fcc] = (p + 8, size)
        p += 8 + size + (size & 1)
    ip = out[b"indx"][0]
    n = struct.unpack_from("<I", buf, ip)[0]
    ip += 4
    ents = []
    for _ in range(n):
        o = struct.unpack_from("<I", buf, ip)[0]
        nl = struct.unpack_from("<H", buf, ip + 4)[0]
        ents.append((o // 2, buf[ip + 6:ip + 6 + nl].decode("latin-1")))
        ip += 6 + nl
    return out[b"data"][0], out[b"data"][1], ents


def limit(y, ceil=32000.0, L=64):
    """Look-ahead peak limiter (same as ssrs_re hybrid16_build.limit)."""
    need = np.minimum(1.0, ceil / np.maximum(np.abs(y), 1e-9))
    if need.min() >= 1.0:
        return y
    g = minimum_filter1d(need, 2 * L + 1, mode="nearest")
    w = np.hanning(2 * L + 3)[1:-1]
    g = np.convolve(np.pad(g, L, mode="edge"), w / w.sum(), mode="valid")
    return y * np.minimum(g, 1.0)


def main():
    ck = Path(sys.argv[1])
    steps = int(ck.name.split("_")[-1])
    dst = Path(sys.argv[2]) if len(sys.argv) > 2 else SCRATCH / f"tom16_sbr{steps // 1000}k.vdb"
    h = AttrDict(json.loads((ck.parent / "config.json").read_text()))
    dev = "cuda"
    model = APNet_BWE_Model(h).to(dev)
    model.load_state_dict(torch.load(ck, map_location=dev, weights_only=False)["generator"])
    model.eval()
    d0, dsize, ents = vdb_layout(ASR)
    n16 = dsize // 2
    starts = [s for s, _ in ents]
    ends = starts[1:] + [n16]
    t8 = np.load(TOM8, mmap_mode="r")
    shutil.copyfile(ASR, dst)
    short = 0
    with open(dst, "r+b") as f:
        for (s, nm), e in tqdm(list(zip(ents, ends)), desc=dst.name):
            if e <= s:
                continue
            x8 = np.asarray(t8[s // 2:(e + 1) // 2], np.float64) / 32768
            up = sg.resample_poly(x8, 2, 1)[:e - s]
            up = np.pad(up, (0, e - s - len(up)))
            if e - s < MIN_LEN:
                y = up
                short += 1
            else:
                with torch.no_grad():
                    xi = torch.tensor(up, dtype=torch.float32, device=dev)[None]
                    m, p, _ = amp_pha_stft(xi, h.n_fft, h.hop_size, h.win_size)
                    mg, pg, _ = model(m, p)
                    full = amp_pha_istft(mg, pg, h.n_fft, h.hop_size, h.win_size)[0].cpu().numpy()
                full = np.pad(full, (0, max(0, len(up) - len(full))))[:len(up)]
                y = with_sbr(full, low=up)
            if len(y) > 3 * HP_PAD:
                y = sg.sosfiltfilt(HP_SOS, y, padtype="even", padlen=HP_PAD)
            y = limit(y * 32768)
            b = np.clip(np.round(y), -32768, 32767).astype("<i2").view(np.uint8) ^ 0xCE
            f.seek(d0 + 2 * s)
            f.write(b.tobytes())
    print(f"wrote {dst}  ({len(ents)} recordings, {short} shorter than {MIN_LEN} samples kept as tom8 x2)")


if __name__ == "__main__":
    main()
