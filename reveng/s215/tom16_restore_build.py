"""The 16 kHz file for a voice built by tom_restore_build.py: VOICE_DIR/NAME16.vdb (SPZ storage, like tom16.vdb).
Each recording that got a gap back is taken from the built 8 kHz file, run whole through the Tom-trained expander
(as tom16.vdb was made), and only the gap is taken from the result, cross-faded over 20 ms into the installed
tom16.vdb's audio on each side. Every other recording's coded entry is copied untouched.
  source tom_env.sh; MTCUF_DATA=/home/wags/Documents/mtcuf/data python tom16_restore_build.py VOICE_DIR [--name tomnoaa] [--ckpt PATH]"""
import json
import struct
import sys
from pathlib import Path

import numpy as np
import torch
from scipy import signal as sg

import hole_restore16 as H16
from hole_restore16 import HP_PAD, HP_SOS, MIN_LEN, Tom16, limit
from tom_choice import arg
from tom_restore_build import rd, ulaw_tables, wr

sys.path.insert(0, "/home/wags/Documents/Speechify/reveng/spfy4/tools/voicebuild")
import vb_vin as V  # noqa: E402

from spz import decode_entry, encode_entry  # noqa: E402

FADE = 320


def expander(ck):
    h = H16.AttrDict(json.loads((ck.parent / "config.json").read_text()))
    model = H16.APNet_BWE_Model(h).to("cuda")
    model.load_state_dict(torch.load(ck, map_location="cuda", weights_only=False)["generator"])
    model.eval()

    def expand(x8):
        n = 2 * len(x8)
        up = sg.resample_poly(np.asarray(x8, np.float64), 2, 1)[:n]
        if n < MIN_LEN:
            y = up
        else:
            with torch.no_grad():
                xi = torch.tensor(up, dtype=torch.float32, device="cuda")[None]
                m, p, _ = H16.amp_pha_stft(xi, h.n_fft, h.hop_size, h.win_size)
                mg, pg, _ = model(m, p)
                full = H16.amp_pha_istft(mg, pg, h.n_fft, h.hop_size, h.win_size)[0].cpu().numpy()
            full = np.pad(full, (0, max(0, len(up) - len(full))))[:len(up)]
            y = H16.with_sbr(full, low=up)
        if len(y) > 3 * HP_PAD:
            y = sg.sosfiltfilt(HP_SOS, y, padtype="even", padlen=HP_PAD)
        return np.clip(np.round(limit(y * 32768)), -32768, 32767).astype(np.int16)

    return expand


def main():
    vd = Path(sys.argv[1])
    name = arg("--name", "tomnoaa")
    build = json.loads((vd / "build.json").read_text())
    st, du, _, _ = H16.voicedb.units()
    st, du = st.astype(np.int64), du.astype(np.int64)
    t16 = Tom16()
    # per gap: tom8 positions of the 40 ms the file kept, and the gap's length
    gaps = []
    for g in build["gaps"]:
        u = g["after_old_uid"]
        e_u, s_v = int(st[u] + du[u]), int(st[u + 1])
        k = int(np.searchsorted(t16.start8, e_u, side="right") - 1)
        while k + 1 < len(t16.start8) and t16.start8[k + 1] == t16.start8[k] and k + 1 < t16.n:
            k += 1
        gaps.append({"k": k, "e": e_u, "s": s_v, "H": 8 * g["hole_ms"], "rec": g["rec"]})
    gaps.sort(key=lambda g: g["e"])
    new_pos = lambda p: p + sum(g["H"] - (g["s"] - g["e"]) for g in gaps if g["s"] <= p)  # noqa: E731

    dec = ulaw_tables()
    new8 = dec[np.frombuffer(V.Riff(rd(vd / f"{name}8.vdb")).get(b"data"), np.uint8)]
    expand = expander(Path(arg("--ckpt", "/home/wags/ctmp/s2lab/tombwe_ckpt/g_00020000")))

    D = V.Riff((np.fromfile(H16.TOM16, np.uint8) ^ np.uint8(0xCE)).tobytes())
    data = D.get(b"data")
    n = struct.unpack_from("<I", data, 4)[0]
    tab = np.frombuffer(data, "<u4", 2 * n, 12).reshape(n, 2)
    b0 = 12 + 8 * n
    blobs = [data[b0 + int(o):b0 + int(o) + int(ln)] for o, ln in tab]
    for k in sorted({g["k"] for g in gaps}):
        mine = [g for g in gaps if g["k"] == k]
        old = np.asarray(decode_entry(blobs[k]), np.int16)
        nsp = struct.unpack_from("<H", blobs[k], 4)[0]
        spans = [struct.unpack_from("<II", blobs[k], 6 + 8 * i) for i in range(nsp)]
        r0 = int(t16.start8[k])
        n8 = len(old) // 2
        grow = sum(g["H"] - (g["s"] - g["e"]) for g in mine)
        a = new_pos(r0)
        full = expand(new8[a:a + n8 + grow].astype(np.float64) / 32768.0)
        loc = lambda p: 2 * (p - r0 + sum(g["H"] - (g["s"] - g["e"]) for g in mine if g["s"] <= p))  # noqa: E731
        out = np.zeros(2 * (n8 + grow), np.float64)
        cov = np.zeros(len(out), bool)
        prev = r0
        for g in mine + [None]:
            z = g["e"] if g else r0 + n8
            out[loc(prev):loc(prev) + 2 * (z - prev)] = old[2 * (prev - r0):2 * (z - r0)]
            prev = g["s"] if g else z
        nspans = []
        for s0, ln in spans:
            parts = [(r0 + s0 // 2, r0 + (s0 + ln) // 2)]
            for g in mine:
                parts = [q for p0, p1 in parts for q in ((p0, min(p1, g["e"])), (max(p0, g["s"]), p1))]
            for p0, p1 in parts:
                if p1 > p0:
                    nspans.append([loc(p0), loc(p0) + 2 * (p1 - p0)])
                    cov[nspans[-1][0]:nspans[-1][1]] = True
        w = np.linspace(0.0, 1.0, FADE, endpoint=False)
        for g in mine:
            g0 = loc(g["e"])
            g1 = g0 + 2 * g["H"]
            out[g0:g1] = full[g0:g1]
            lo, hi = max(g0 - FADE, 0), min(g1 + FADE, len(out))
            m = cov[lo:g0]
            out[lo:g0] = np.where(m, out[lo:g0] * (1 - w[FADE - (g0 - lo):]) + full[lo:g0] * w[FADE - (g0 - lo):], out[lo:g0])
            m = cov[g1:hi]
            out[g1:hi] = np.where(m, full[g1:hi] * (1 - w[:hi - g1]) + out[g1:hi] * w[:hi - g1], out[g1:hi])
            nspans.append([g0, g1])
        nspans.sort()
        merged = [nspans[0]]
        for s0, s1 in nspans[1:]:
            if s0 <= merged[-1][1]:
                merged[-1][1] = max(merged[-1][1], s1)
            else:
                merged.append([s0, s1])
        x = np.clip(np.round(out), -32768, 32767).astype(np.int16)
        blob = encode_entry(x, [(s0, s1 - s0) for s0, s1 in merged])
        back = np.asarray(decode_entry(blob), np.int16)
        keep = np.zeros(len(x), bool)
        for s0, s1 in merged:
            keep[s0:s1] = True
        assert len(back) == len(x) and np.array_equal(back[keep], x[keep]), "entry does not decode back"
        blobs[k] = blob
        print(f"{mine[0]['rec']:15} entry {k}: {len(mine)} gap(s), {len(old) / 16:.0f} -> {len(x) / 16:.0f} ms, {nsp} -> {len(merged)} kept spans")
    tb, o = bytearray(), 0
    for b in blobs:
        tb += struct.pack("<II", o, len(b))
        o += len(b)
    tot = struct.unpack_from("<I", data, 8)[0] + 4 * sum(g["H"] - (g["s"] - g["e"]) for g in gaps)
    D.set(b"data", b"SPZ1" + struct.pack("<II", n, tot) + bytes(tb) + b"".join(blobs))
    ix = D.get(b"indx")
    nix = bytearray(ix)
    p = 4
    for _ in range(struct.unpack_from("<I", ix, 0)[0]):
        if p + 6 > len(ix):
            break
        off = struct.unpack_from("<I", ix, p)[0]
        struct.pack_into("<I", nix, p, off + 4 * sum(g["H"] - (g["s"] - g["e"]) for g in gaps if g["e"] < off // 4))
        p += 6 + struct.unpack_from("<H", ix, p + 4)[0]
    D.set(b"indx", bytes(nix))
    wr(vd / f"{name}16.vdb", D.to_bytes())
    print(f"wrote {vd / f'{name}16.vdb'}: {len({g['k'] for g in gaps})} of {n} entries re-coded")


if __name__ == "__main__":
    main()
