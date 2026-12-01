"""The hole_restore.py ear check at 16 kHz: the restored 8 kHz recording goes through the same Tom-trained expander
that made tom16.vdb (VocalizerVE/tombwe build_vdb.py: tom8 x2 below 4 kHz + the model's SBR top band, 50 Hz
high-pass, limiter), as a WHOLE recording so the model sees real audio across both seams.
First the recording as the voice stores it is run through and compared with the installed tom16.vdb, to show this
is the same processing. Then, in DIR (hole_restore.py's output folder, needs its restore.json):
  <rec>_16k_1_retail.wav            straight from the installed tom16.vdb
  <rec>_16k_2_restored.wav          the restored recording, expanded
  phrase_16k_1_noaa_2.1.5.wav       the original clip (16 kHz mp3)
  phrase_16k_2_selector_now.wav     the selector's units from tom16.vdb, butted together
  phrase_16k_3_selector_restored.wav   the same, this recording's units and the hole taken from the restored one
  source tom_env.sh; MTCUF_DATA=/home/wags/Documents/mtcuf/data python hole_restore16.py DIR [--ckpt PATH]"""
import json
import struct
import subprocess
import sys
from pathlib import Path

import numpy as np
import soundfile as sf
import torch
from scipy import signal as sg
from scipy.ndimage import minimum_filter1d

TB = Path("/home/wags/Documents/VocalizerVE/tombwe")
sys.path.insert(0, str(TB / "AP-BWE"))
sys.path.insert(0, str(TB))
sys.path.insert(0, "/home/wags/Documents/mtcuf")
sys.path.insert(0, "/home/wags/Documents/Speechify/en-US/crysmara/build_tools")
from spz import decode_entry  # noqa: E402

from datasets.dataset import amp_pha_istft, amp_pha_stft  # noqa: E402
from env import AttrDict  # noqa: E402
from models.model import APNet_BWE_Model  # noqa: E402
from mtcuf import voicedb  # noqa: E402
from sbr import with_sbr  # noqa: E402

from tom_choice import arg  # noqa: E402

TOM16 = Path("/home/wags/Documents/Speechify/en-US/tom/tom16.vdb")
MP3 = Path("/mnt/d/__crs/wayback_by_speaker/tom")
HP_SOS = sg.butter(4, 50, "high", fs=16000, output="sos")
HP_PAD = 1600
MIN_LEN = 2048


def limit(y, ceil=32000.0, L=64):
    need = np.minimum(1.0, ceil / np.maximum(np.abs(y), 1e-9))
    if need.min() >= 1.0:
        return y
    g = minimum_filter1d(need, 2 * L + 1, mode="nearest")
    w = np.hanning(2 * L + 3)[1:-1]
    g = np.convolve(np.pad(g, L, mode="edge"), w / w.sum(), mode="valid")
    return y * np.minimum(g, 1.0)


class Tom16:
    """The installed tom16.vdb is SPZ storage (lossless, one coded entry per recording, only the spans units use are
    kept). Recordings are decoded on demand; positions are tom8 samples (a tom16 recording starts at 2x its tom8 start)."""

    def __init__(self):
        self.buf = (np.fromfile(TOM16, np.uint8) ^ np.uint8(0xCE)).tobytes()
        p, end, ch = 12, 8 + struct.unpack_from("<I", self.buf, 4)[0], {}
        while p + 8 <= end:
            fcc, size = self.buf[p:p + 4], struct.unpack_from("<I", self.buf, p + 4)[0]
            ch[fcc] = (p + 8, size)
            p += 8 + size + (size & 1)
        ip = ch[b"indx"][0]
        n = struct.unpack_from("<I", self.buf, ip)[0]
        ip += 4
        offs = []
        for _ in range(n):
            offs.append(struct.unpack_from("<I", self.buf, ip)[0] // 4)
            ip += 6 + struct.unpack_from("<H", self.buf, ip + 4)[0]
        self.start8 = np.array(offs, np.int64)
        d0 = ch[b"data"][0]
        if self.buf[d0:d0 + 4] != b"SPZ1":
            raise ValueError("tom16.vdb is not SPZ storage")
        self.n = struct.unpack_from("<I", self.buf, d0 + 4)[0]
        self.tab = d0 + 12
        self.blobs = self.tab + 8 * self.n
        self.cache = {}

    def rec(self, k):
        if k not in self.cache:
            o, ln = struct.unpack_from("<II", self.buf, self.tab + 8 * k)
            self.cache[k] = np.asarray(decode_entry(self.buf[self.blobs + o:self.blobs + o + ln]), np.int16)
        return self.cache[k]

    def cut(self, a8, n8):
        """n8 tom8 samples from tom8 position a8 -> 2 * n8 samples at 16 kHz"""
        k = int(np.searchsorted(self.start8, a8, side="right") - 1)
        while k + 1 < len(self.start8) and self.start8[k + 1] == self.start8[k] and k + 1 < self.n:
            k += 1
        o = 2 * (a8 - int(self.start8[k]))
        return self.rec(k)[o:o + 2 * n8]


def main():
    root = Path(sys.argv[1])
    dirs = [root] if (root / "restore.json").exists() else sorted(p.parent for p in root.glob("*/restore.json"))
    ck = Path(arg("--ckpt", "/home/wags/ctmp/s2lab/tombwe_ckpt/g_00020000"))
    h = AttrDict(json.loads((ck.parent / "config.json").read_text()))
    dev = "cuda"
    model = APNet_BWE_Model(h).to(dev)
    model.load_state_dict(torch.load(ck, map_location=dev, weights_only=False)["generator"])
    model.eval()

    def expand(x8):
        """build_vdb.py's per-recording processing; x8 float in [-1, 1) at 8 kHz -> int16 at 16 kHz"""
        n = 2 * len(x8)
        up = sg.resample_poly(np.asarray(x8, np.float64), 2, 1)[:n]
        if n < MIN_LEN:
            y = up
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
        return np.clip(np.round(limit(y * 32768)), -32768, 32767).astype(np.int16)

    st, du, _, _ = voicedb.units()
    t8 = voicedb.tom8_pcm()
    t16 = Tom16()
    worst = (2.0, 0, "")
    rows = []
    for d in dirs:
        R = json.loads((d / "restore.json").read_text())
        rec, r0, rn, e_u, s_v, H = R["rec"], R["r0"], R["rn"], R["e_u"], R["s_v"], R["hole"]
        shipped = t16.cut(r0, rn)
        mine = expand(t8[r0:r0 + rn])
        # the installed file keeps only the spans units use; compare where it has audio
        keep = shipped != 0
        a, b = shipped[keep].astype(np.float64), mine[:len(shipped)][keep].astype(np.float64)
        worst = min(worst, (float(np.dot(a, b) / (np.linalg.norm(a) * np.linalg.norm(b))), int(np.abs(a - b).max()), rec))
        sf.write(d / "16k_1_retail.wav", shipped, 16000, subtype="PCM_16")
        x8, _ = sf.read(d / "2_restored.wav", dtype="float32")
        rest = expand(x8)
        sf.write(d / "16k_2_restored.wav", rest, 16000, subtype="PCM_16")
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-ss", f"{max(R['ref_a'] / 8000 - 0.6, 0):.3f}", "-t", f"{(R['ref_b'] - R['ref_a']) / 8000 + 1.2:.3f}",
                        "-i", str(MP3 / f"{R['ref_stem']}.mp3"), "-ar", "16000", "-ac", "1", str(d / "16k_3_noaa_2.1.5.wav")], check=True)
        rows.append((R, d.name))
        if "now" not in R:
            continue
        grow = H - (s_v - e_u)

        def unit16(u, restored):
            """a unit's audio at 16 kHz; units of the restored recording come from the restored one"""
            if restored and r0 <= st[u] < r0 + rn:
                o = st[u] - r0 + (grow if st[u] >= s_v else 0)
                return rest[2 * o:2 * (o + du[u])]
            return t16.cut(int(st[u]), int(du[u]))

        sf.write(d / "phrase_16k_2_selector_now.wav", np.concatenate([unit16(u, False) for u in R["now"]]), 16000, subtype="PCM_16")
        hole16 = rest[2 * (e_u - r0):2 * (e_u - r0 + H)]
        sf.write(d / "phrase_16k_3_selector_restored.wav",
                 np.concatenate([unit16(u, True) for u in R["before"]] + [hole16] + [unit16(u, True) for u in R["after"]]), 16000, subtype="PCM_16")
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-ss", f"{R['t_lo'] / 8000:.3f}", "-t", f"{(R['t_hi'] - R['t_lo']) / 8000:.3f}",
                        "-i", str(MP3 / f"{R['stem']}.mp3"), "-ar", "16000", "-ac", "1", str(d / "phrase_16k_1_noaa_2.1.5.wav")], check=True)
    print(f"{len(dirs)} recordings expanded. As stored, through the expander here against the installed tom16.vdb: lowest correlation {worst[0]:.5f} "
          f"({worst[2]}, largest difference {worst[1]} of 32768)")
    # new_piece.py folders: audio from a recording the voice lacks entirely, expanded with 100 ms of the clip either side
    # so the model sees real audio at both ends
    au = lambda p: f'<audio controls preload="none" src="{p}"></audio>'  # noqa: E731
    pieces = []
    for pj in sorted(root.glob("*/piece.json")):
        P = json.loads(pj.read_text())
        d = pj.parent
        y, _ = sf.read(f"/mnt/d/__crs/wayback_by_speaker/tom/{P['stem']}.wav", dtype="float32")
        p16 = expand(y[P["a"] - 800:P["b"] + 800] * P["gain"])[1600:-1600]
        sf.write(d / "16k_1_piece.wav", p16, 16000, subtype="PCM_16")
        cat = [t16.cut(int(st[u]), int(du[u])) for u in P["before"]] + [p16] + [t16.cut(int(st[u]), int(du[u])) for u in P["after"]]
        sf.write(d / "16k_2_phrase_restored.wav", np.concatenate(cat), 16000, subtype="PCM_16")
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-ss", f"{max(P['a'] / 8000 - 0.8, 0):.3f}", "-t", f"{(P['b'] - P['a']) / 8000 + 1.6:.3f}",
                        "-i", str(MP3 / f"{P['stem']}.mp3"), "-ar", "16000", "-ac", "1", str(d / "16k_3_noaa_2.1.5.wav")], check=True)
        pieces.append(f'<tr><td><b>NEW RECORDING</b><br>{d.name}<br>tier 3 test</td><td>{P["text"]}<br>{(P["b"] - P["a"]) / 8:.0f} ms</td>'
                      f'<td>{au(d.name + "/16k_1_piece.wav")}<br>the piece alone</td><td>{au(d.name + "/16k_2_phrase_restored.wav")}<br>between the voice\'s own units</td>'
                      f'<td>{au(d.name + "/16k_3_noaa_2.1.5.wav")}</td></tr>')
        print(f"new piece {d.name}: {len(p16) / 16:.0f} ms at 16 kHz")
    if len(dirs) > 1 or pieces:
        body = list(pieces)
        for R, name in sorted(rows, key=lambda x: (x[0]["check"], -x[0]["plays"])):
            body.append(f'<tr class="{"chk" if R["check"] else ""}"><td><b>{R["rec"]}</b><br>unit {R["unit"]}<br>{R["plays"]} plays{"<br>CHECK" if R["check"] else ""}</td>'
                        f'<td>{R["text"]}<br>{R["hole"] / 8:.0f} ms, {R["k"]} half-phones</td>'
                        f'<td>{au(name + "/16k_1_retail.wav")}</td><td>{au(name + "/16k_2_restored.wav")}</td><td>{au(name + "/16k_3_noaa_2.1.5.wav")}</td></tr>')
        (root / "index.html").write_text(
            "<!doctype html><meta charset=utf-8><title>Restored gaps</title><style>body{font:14px sans-serif;background:#16181d;color:#ddd;margin:16px}"
            "td,th{padding:6px 10px;border-bottom:1px solid #333;vertical-align:middle;text-align:left}tr.chk td:first-child{color:#e0a040}audio{width:260px;height:32px}</style>"
            "<h3>Gaps 2.1.5 plays through: stored recording, restored recording, 2.1.5 around the gap (16 kHz)</h3>"
            "<table><tr><th>recording</th><th>dropped sounds</th><th>as stored</th><th>restored</th><th>2.1.5</th></tr>" + "".join(body) + "</table>")
        print(f"listening page: {root / 'index.html'}")


if __name__ == "__main__":
    main()
