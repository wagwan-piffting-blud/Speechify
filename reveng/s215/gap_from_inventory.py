"""A gap's audio taken from ScanSoft / RealSpeak Tom instead of a NOAA clip, in the form hole_final.py writes
(int16, 8 kHz, exactly H samples, the file's own 20 ms kept at each edge, inventory audio blended in between).
For gaps the clips could not settle. Per gap, measured in the inventory at its own 22.05 kHz:
  where the retail audio before the gap ends and where the retail audio after it starts (400 ms each, plus the
  20 ms the file keeps past each edge) -> the gap's true length; it must sit on the 0.5 ms grid
  the file's 20 ms at each edge against the inventory's audio at the same place (the file IS the original there)
  the inventory's gap against the NOAA clip's audio between the same two units, whole and end by end
Nothing existing is overwritten: OUT_DIR/<rec>_<unit>.npy, .wav (listening: 1 s before, gap, 2 s after) and rows.json.
  source tom_env.sh; MTCUF_DATA=/home/wags/Documents/mtcuf/data python gap_from_inventory.py OUT_DIR REC:UNIT:INVENTORY ..."""
import json
import sys
from pathlib import Path

import numpy as np
import soundfile as sf
from scipy.signal import butter, resample_poly, sosfiltfilt

sys.path.insert(0, "/home/wags/Documents/mtcuf")
from mtcuf import voicedb  # noqa: E402

from gap_in_scansoft import CLIPS, INV, P0  # noqa: E402
from hole_final import PAD, XF, frac_cut, to_ms_grid  # noqa: E402

LP = butter(6, 3700, btype="low", fs=22050, output="sos")
CTX = 3200


def ncc(a, b):
    return float((a * b).sum() / np.sqrt((a * a).sum() * (b * b).sum() + 1e-12))


def locate(seg, t):
    """t inside seg -> (start as a float, by a parabola through the correlation peak; ncc)"""
    cc = np.correlate(seg, t, "valid")
    en = np.sqrt(np.convolve(seg ** 2, np.ones(len(t)), "valid") * (t ** 2).sum() + 1e-12)
    c = cc / en
    i = int(np.argmax(c))
    d = 0.0
    if 0 < i < len(c) - 1:
        den = c[i - 1] - 2 * c[i] + c[i + 1]
        d = 0.5 * (c[i - 1] - c[i + 1]) / den if den < -1e-12 else 0.0
    return i + float(np.clip(d, -1, 1)), float(c[i])


def main():
    out = Path(sys.argv[1])
    out.mkdir(parents=True, exist_ok=True)
    st, du = (x.astype(np.int64) for x in voicedb.units()[:2])
    pcm = voicedb.tom8_pcm()
    gaps = {(g["rec"], g["unit"]): g for g in json.loads((P0 / "p0.json").read_text())}
    rep = json.loads(Path("/home/wags/ctmp/s2lab/scansoft/report2.json").read_text())
    rows = []
    for spec in sys.argv[2:]:
        rec, unit, name = spec.split(":")
        u = int(unit)
        G = gaps[(rec, u)]
        at = next((x.get("at_s") for x in rep[name]["gaps"] if x["rec"] == rec and x["unit"] == u), None)
        if at is None:
            print(f"\n{rec} after unit {u}: the search did not place it in {name}; skipped")
            continue
        e_u, s_v = int(st[u] + du[u]), int(st[u + 1])
        info = sf.info(INV[name])
        a0 = int(at * 22050) - 22050
        seg, _ = sf.read(INV[name], start=a0, frames=int(3.5 * 22050), dtype="float64")
        seg = sosfiltfilt(LP, seg)
        up = lambda x: resample_poly(np.asarray(x, np.float64), 441, 160)  # noqa: E731
        left = up(pcm[e_u - CTX:e_u + PAD])
        right = up(pcm[s_v - PAD:s_v + CTX])
        pl_, cl = locate(seg, left)
        pr_, cr = locate(seg, right)
        g0 = pl_ + CTX * 441 / 160
        g1 = pr_ + PAD * 441 / 160
        h_ms = (g1 - g0) / 22.05
        H4 = int(4 * round(h_ms * 8 / 4))
        H = int(8 * np.ceil(H4 / 8))
        off = h_ms - H4 / 8
        print(f"\n{rec} after unit {u}, from {name} (at {(a0 + g0) / 22050:.3f} s of {info.duration / 3600:.2f} h)")
        print(f"   retail before the gap found at {cl:.3f}, after it at {cr:.3f}; gap {h_ms:.3f} ms -> {H4 / 8:.1f} ms on the 0.5 ms grid "
              f"(off by {off:+.3f} ms), {H // 8} ms in the voice; the clips had said {G['h_median'] / 8:.2f} ms ({G['status'][:70]})")
        # the inventory around the gap at 8 kHz, gap start at a known fractional index
        m0 = int(np.floor(g0)) - 4410
        y8 = resample_poly(seg[m0:int(np.ceil(g1)) + 4410], 160, 441).astype(np.float32)
        a8 = (g0 - m0) * 160 / 441
        raw = frac_cut(y8, a8, H4)
        pl, pr = pcm[e_u:e_u + PAD].astype(np.float32), pcm[s_v - PAD:s_v].astype(np.float32)
        row = {"rec": rec, "unit": u, "inventory": name, "h_ms_measured": h_ms, "hole_true": H4, "hole": H, "c_left": cl, "c_right": cr}
        if H4 >= 2 * PAD:
            row["pad_l"], row["pad_r"] = ncc(raw[:PAD], pl), ncc(raw[-PAD:], pr)
            print(f"   the file's own 20 ms at each edge against the inventory there: {row['pad_l']:.2f} / {row['pad_r']:.2f}")
        # against the NOAA clip's audio between the same two units
        if G.get("ref_stem"):
            clip, _ = sf.read(str(CLIPS / f"{G['ref_stem']}.wav"), dtype="float32")
            cg = clip[int(G["ref_a"]) - 80:int(G["ref_b"]) + 80]
            n = min(320, H4 // 2)
            if len(cg) >= len(raw):
                p, c = locate(cg.astype(np.float64), raw.astype(np.float64))
                row["clip_whole"] = c
            (ps, cs), (pe, ce) = locate(cg.astype(np.float64), raw[:n].astype(np.float64)), locate(cg.astype(np.float64), raw[-n:].astype(np.float64))
            row.update({"clip_start": cs, "clip_end": ce, "clip_ends_apart_ms": (pe + n - ps) / 8})
            print(f"   against the NOAA clip ({G['ref_stem']}, {len(cg) / 8 - 20:.1f} ms between its pins): whole gap "
                  f"{'%.2f' % row['clip_whole'] if 'clip_whole' in row else 'n/a (clip stretch shorter)'}; first {n / 8:.0f} ms {abs(cs):.2f}, last {n / 8:.0f} ms {abs(ce):.2f}, "
                  f"found {row['clip_ends_apart_ms']:.1f} ms apart end to end (the gap is {H4 / 8:.1f})")
        # Through the speech codec a place is good to about a quarter ms (a gap known to the sample came out 0.005 ms
        # off in ScanSoft, 0.22 in RealSpeak), so the length needs a second witness unless it lands on the grid:
        # the NOAA clips' own measurement, within half a ms.
        clip_agrees = abs(G["h_median"] / 8 - H4 / 8) <= 0.5
        len_ok = abs(off) <= 0.05 or (abs(off) <= 0.25 and clip_agrees)
        pads_ok = min(row.get("pad_l", 0), row.get("pad_r", 0)) >= 0.5
        ok = min(cl, cr) >= 0.6 and len_ok and H4 > 2 * PAD and pads_ok
        row["status"] = "ok" if ok else "REFUSED: " + (
            "40 ms or less" if H4 <= 2 * PAD else "an edge does not match the file's 20 ms" if not pads_ok
            else "a side is weak" if min(cl, cr) < 0.6 else f"length {h_ms:.2f} ms is off the grid and the clips say {G['h_median'] / 8:.1f} ms")
        print(f"   -> {row['status']}")
        if ok:
            den = float(np.sqrt(np.mean(raw[:PAD] ** 2) + np.mean(raw[-PAD:] ** 2)) + 1e-9)
            gain = float(np.sqrt(np.mean(pl ** 2) + np.mean(pr ** 2))) / den
            m = to_ms_grid(raw[PAD - XF:H4 - PAD + XF] * gain, H - 2 * PAD + 2 * XF)
            r = np.linspace(0.0, 1.0, XF, dtype=np.float32)
            g = np.empty(H, np.float32)
            g[:PAD - XF] = pl[:PAD - XF]
            g[PAD - XF:PAD] = pl[PAD - XF:] * (1 - r) + m[:XF] * r
            g[PAD:H - PAD] = m[XF:-XF]
            g[H - PAD:H - PAD + XF] = m[-XF:] * (1 - r) + pr[:XF] * r
            g[H - PAD + XF:] = pr[XF:]
            audio = np.clip(g * 32768, -32768, 32767).round().astype(np.int16)
            np.save(out / f"{rec}_{u}.npy", audio)
            full = np.concatenate([(pcm[e_u - 8000:e_u] * 32768).round().astype(np.int16), audio, (pcm[s_v:s_v + 16000] * 32768).round().astype(np.int16)])
            sf.write(out / f"{rec}_{u}.wav", full, 8000, subtype="PCM_16")
            row["gain"] = gain
            print(f"   written: {out / (rec + '_' + str(u) + '.npy')} ({H} samples, gain {gain:.2f}) and the listening file beside it")
        rows.append(row)
    (out / "rows.json").write_text(json.dumps(rows, indent=1))


if __name__ == "__main__":
    main()
