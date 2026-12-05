"""AT&T Tom archive (dbpcmbec) -> the same archive with the Tom-BWE SBR top band, sample-for-sample in place, so Tom.dat,
its unit table and every utab / ftab / rulebook pick stay valid. Writes a NEW file; the source (hard-linked into many
packs) is only read.

- tomfrag_NNNNN records (exact copies of old tom16.vdb spans, + a pad): the span (and the pad, when it still equals the
  old vdb) is copied from NEW.vdb, as vdb_swap_pack.py does; a record whose speech no longer equals OLD.vdb is skipped.
- every other record (the Mike-script spfy renders, file id < 2080): its low band through 16 -> 8 -> 16 kHz is the model
  input; out = LP4k(record) + gated SBR band (sbr.with_sbr), 50 Hz high-pass, limiter.
- pause units in every record get pau_clean's treatment again (< 120 Hz high-pass, PAD_MS beyond the unit, 4 ms ramps).

  python att_bwe_pack.py SRC_DBPCMBEC DAT OUT_DBPCMBEC CHECKPOINT OLD.vdb NEW.vdb"""
import json
import os
import sys
from pathlib import Path

import numpy as np
import torch
from scipy import signal as sg
from scipy.signal import butter, sosfiltfilt
from tqdm import tqdm

os.environ.setdefault("ATTTOMMARA_SPFY_BASE", str(Path.home() / "Documents" / "Speechify"))
R = Path.home() / "Documents" / "ATTTomMara"
for p in ("", "lib", "lib/spfy", "tools", "build/stage"):
    sys.path.insert(0, str(R / p))
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(1, str(HERE / "AP-BWE"))
import repo_paths  # noqa: E402,F401
import vdb16  # noqa: E402
from arch_hpf import decode, encode  # noqa: E402
from pau_clean import PAD_MS, PAU, entries, file_id, units  # noqa: E402

from build_vdb import HP_PAD, HP_SOS, MIN_LEN, limit  # noqa: E402
from datasets.dataset import amp_pha_istft, amp_pha_stft  # noqa: E402
from env import AttrDict  # noqa: E402
from models.model import APNet_BWE_Model  # noqa: E402
from sbr import _HP, with_sbr  # noqa: E402

PU = np.load(R / "voices" / "pack_uids_data_tom_2002_tzn.npy")
SOS120 = butter(4, 120.0, "hp", fs=16000, output="sos")
RAMP = 64
FADE = 0.5 - 0.5 * np.cos(np.linspace(0, np.pi, RAMP))


def pcm(path):
    buf, fmt, data, recs = vdb16.load(Path(path))
    return np.frombuffer(buf, dtype="<i2", count=data[1] // 2, offset=data[0]), recs, fmt[5] // 8


def pau_spans(u, ks):
    return [(int(u["start"][k]), int(u["dur"][k])) for k in ks if u["name"][k] // 2 == PAU]


def pau_clean(x, spans):
    if not spans:
        return x
    hp = sosfiltfilt(SOS120, x)
    w = np.zeros(len(x))
    for t0, d0 in spans:
        a0, a1 = max(0, (t0 - PAD_MS) * 16), min(len(x), (t0 + d0 + PAD_MS) * 16)
        w[a0:a1] = 1.0
        b0 = max(0, a0 - RAMP)
        w[b0:a0] = np.maximum(w[b0:a0], FADE[RAMP - (a0 - b0):])
        b1 = min(len(x), a1 + RAMP)
        w[a1:b1] = np.maximum(w[a1:b1], FADE[::-1][:b1 - a1])
    return x * (1 - w) + hp * w


def render_bwe(x, model, h):
    """x = one render record, int16 scale. Returns the converted record, same length."""
    lp = -_HP.copy()
    lp[127] += 1
    if len(x) < MIN_LEN:
        return sg.oaconvolve(x, lp, mode="same")
    f = x / 32768
    inp = sg.resample_poly(sg.resample_poly(f, 1, 2), 2, 1)[:len(f)]
    inp = np.pad(inp, (0, len(f) - len(inp)))
    with torch.no_grad():
        xi = torch.tensor(inp, dtype=torch.float32, device="cuda")[None]
        m, p, _ = amp_pha_stft(xi, h.n_fft, h.hop_size, h.win_size)
        mg, pg, _ = model(m, p)
        full = amp_pha_istft(mg, pg, h.n_fft, h.hop_size, h.win_size)[0].cpu().numpy()
    full = np.pad(full, (0, max(0, len(f) - len(full))))[:len(f)]
    y = with_sbr(full, low=f)
    if len(y) > 3 * HP_PAD:
        y = sosfiltfilt(HP_SOS, y, padtype="even", padlen=HP_PAD)
    return limit(y * 32768)


def main():
    src, dat, out, ck, old_vdb, new_vdb = sys.argv[1:7]
    h = AttrDict(json.loads((Path(ck).parent / "config.json").read_text()))
    model = APNet_BWE_Model(h).to("cuda")
    model.load_state_dict(torch.load(ck, map_location="cuda", weights_only=False)["generator"])
    model.eval()
    xo, recs, bps = pcm(old_vdb)
    xn, _, _ = pcm(new_vdb)
    st, du, _ = vdb16.units16(recs, bps)
    buf = np.fromfile(src, dtype=np.uint8)
    size0 = len(buf)
    u, fidmap = units(Path(dat))
    by_file = {}
    for k in range(len(u)):
        by_file.setdefault(int(u["file"][k]), []).append(k)
    names = {}
    stats = {"frag": 0, "frag_pad": 0, "frag_mismatch": 0, "frag_nounits": 0, "render": 0}
    ents = list(entries(buf))
    for nm, s, e in tqdm(ents, desc="records"):
        i1 = e - ((e - s) % 2)
        if i1 <= s:
            continue
        x = decode(buf[s:i1]).astype(np.float64)
        if nm.startswith("tomfrag_"):
            fid = file_id(fidmap, nm)
            ks = sorted(by_file.get(fid, []), key=lambda k: int(u["start"][k]))
            uids = [int(PU[k]) for k in ks if 0 <= k < len(PU) and PU[k] >= 0]
            if not uids or st[uids[0]] < 0:
                stats["frag_nounits"] += 1
                continue
            a, b = int(st[uids[0]]), int(st[uids[-1]] + du[uids[-1]])
            spans = pau_spans(u, ks)
            n = min(len(x), b - a)
            speech = np.ones(len(x), bool)
            for t0, d0 in spans:
                speech[max(0, (t0 - PAD_MS) * 16 - RAMP):min(len(x), (t0 + d0 + PAD_MS) * 16 + RAMP)] = False
            if not np.array_equal(x[:n][speech[:n]], xo[a:a + n].astype(np.float64)[speech[:n]]):
                stats["frag_mismatch"] += 1
                continue
            m = len(x) if a + len(x) <= len(xo) and np.array_equal(
                x[n:][speech[n:]], xo[a + n:a + len(x)].astype(np.float64)[speech[n:]]) else n
            stats["frag_pad"] += int(m > n)
            x[:m] = xn[a:a + m]
            x = pau_clean(x, spans)
            stats["frag"] += 1
        else:
            fid = file_id(fidmap, nm)
            ks = sorted(by_file.get(fid, []), key=lambda k: int(u["start"][k]))
            names[nm] = (fid, len(ks))
            x = pau_clean(render_bwe(x, model, h), pau_spans(u, ks))
            stats["render"] += 1
        buf[s:i1] = encode(np.clip(np.round(x), -32768, 32767))
    assert len(buf) == size0
    tmp = Path(out).with_suffix(".tmp")
    buf.tofile(tmp)
    os.replace(tmp, out)
    print(json.dumps(stats))
    zero = sum(1 for v in names.values() if v[1] == 0)
    print(f"render records: {len(names)} ({zero} with no units in the .dat, "
          f"{sum(1 for v in names.values() if v[0] < 0)} not in its name table)")
    print(f"wrote {out}")


if __name__ == "__main__":
    main()
