"""P0 of the restore plan: the final audio of every gap 2.1.5 plays through. Scratch output only.
The voice file keeps 20 ms of the original recording past each edge of a gap (PAD = 160 samples after unit U, 160
before unit U+1). That gives, with no decode involved:
  - exact pins: the run of units before the gap PLUS those 20 ms is located in the clip as one piece (and likewise on
    the far side), so the gap's length H comes out to the sample; it must be a whole number of ms (unit positions are
    stored in ms) or the gap is refused
  - original-quality seams: the first and last 20 ms of the gap are taken from the voice file; clip audio is only
    blended in INSIDE the gap, between two copies of the same signal
  - gaps of 40 ms or less need no clip audio at all: the two 20 ms pieces overlap, H is the overlap at which they
    are sample-identical, and the gap is rebuilt from the file alone
Per gap -> OUT/<recording>_<U>.npy (int16, 8 kHz, exactly H samples) and one row in OUT/p0.json.
  source tom_env.sh; MTCUF_DATA=/home/wags/Documents/mtcuf/data python hole_final.py [OUT]"""
import json
import sys
from collections import Counter
from pathlib import Path

import numpy as np
import soundfile as sf

sys.path.insert(0, "/home/wags/Documents/mtcuf")
from mtcuf import paths, voicedb  # noqa: E402

from hole_restore import WAV, locate, ncc, scan  # noqa: E402
from rank_fit import Voice  # noqa: E402
from tom_choice import VD  # noqa: E402

SR = 8000
PAD = 160
XF = 24


def locate_fine(y, seg, guess):
    """locate() to a fraction of a sample: the correlation peak of 8 kHz speech is several samples wide and the clip's
    sample grid sits anywhere against the voice's, so the vertex of a parabola through the peak and its neighbours is
    used -> (start as a float, correlation)"""
    o, c = locate(y, seg, guess)
    if o - 1 < 0 or o + 1 + len(seg) > len(y):
        return float(o), c
    cm, cp = ncc(y[o - 1:o - 1 + len(seg)], seg), ncc(y[o + 1:o + 1 + len(seg)], seg)
    den = cm - 2 * c + cp
    d = 0.5 * (cm - cp) / den if den < -1e-9 else 0.0
    return o + (d if np.isfinite(d) and abs(d) <= 1 else 0.0), c


def to_ms_grid(x, n_out):
    """x stretched to n_out samples (a gap measured at x.5 ms goes onto the voice's whole-ms grid: 4 samples in
    hundreds, a pitch change of a few cents)"""
    from scipy.signal import resample
    return x if len(x) == n_out else resample(x.astype(np.float64), n_out).astype(np.float32)


def frac_cut(y, a, n):
    """n samples of y starting at the fractional position a (8x band-limited interpolation)"""
    from scipy.signal import resample_poly
    i0 = int(np.floor(a)) - 32
    up = resample_poly(y[i0:i0 + n + 64].astype(np.float64), 8, 1)
    k = int(round((a - i0) * 8))
    return up[k:k + 8 * n:8].astype(np.float32)


def file_only(pcm, e_u, s_v):
    """H <= 320 from the voice file alone: the kept 320 samples are [first 160 after U][last 160 before U+1] of the
    original; where the gap is shorter than 40 ms they overlap and repeat each other exactly -> (H, audio) or None"""
    pl, pr = pcm[e_u:e_u + PAD], pcm[s_v - PAD:s_v]
    for h in range(4, 321, 4):
        ov = 2 * PAD - h
        if ov <= 0:
            continue
        a, b = pl[PAD - min(ov, PAD):], pr[:min(ov, PAD)]
        # identical samples only mean something where there is a signal: silence repeats itself at any offset
        live = lambda x: len(x) >= 32 and float(np.ptp(x)) > 0.02 and len(np.unique(x)) >= 12  # noqa: E731
        if h < PAD:
            # the gap ends inside the first piece: pr holds the last h samples of the gap, preceded by audio before it
            if live(pl[:h]) and np.array_equal(pl[:h], pr[PAD - h:]):
                return h, pl[:h].copy()
            continue
        if live(a) and np.array_equal(a, b):
            return h, np.concatenate([pl, pr[ov:]])
    return None


def main():
    out = Path(sys.argv[1] if len(sys.argv) > 1 else "/home/wags/ctmp/s2lab/restore/p0")
    out.mkdir(parents=True, exist_ok=True)
    vo = Voice(VD)
    st, du = (x.astype(np.int64) for x in voicedb.units()[:2])
    pcm = voicedb.tom8_pcm()
    vb = voicedb.load_vin_plain(paths.VOICE_TOM / "tom.vin")
    names = voicedb.parse_feat_filenames(vb, *voicedb.vin_chunks(vb)["feat"])
    plays = scan(None, vo, st, du)
    rows = []
    print(f"{'recording':15} {'unit':>7} {'plays':>5} {'agree':>5} {'hp':>3} {'ms':>6} {'measured':>8} {'edges L / R':>11} {'source':>9}  status")
    for u in sorted(plays, key=lambda x: -len(plays[x])):
        rec = names[int(vo.file_idx[u])]
        e_u, s_v = int(st[u] + du[u]), int(st[u + 1])
        k = Counter(p["k"] for p in plays[u]).most_common(1)[0][0]
        P = [p for p in plays[u] if p["k"] == k]
        text = P[0]["text"]
        row = {"rec": rec, "unit": int(u), "k": int(k), "plays": len(P), "text": text, "e_u": e_u, "s_v": s_v}
        fo = file_only(pcm, e_u, s_v)
        for p in P:
            y, _ = sf.read(WAV / f"{p['stem']}.wav", dtype="float32")
            if y.ndim > 1:
                y = y.mean(axis=1)
            y = p["sign"] * y
            run_l = pcm[st[u - p["nb"]]:e_u]
            run_r = pcm[s_v:st[u + p["nf"]] + du[u + p["nf"]]]
            o, p["cl"] = locate_fine(y, np.concatenate([run_l, pcm[e_u:e_u + PAD]]), p["q0"])
            p["af"] = o + len(run_l)
            o, p["cr"] = locate_fine(y, np.concatenate([pcm[s_v - PAD:s_v], run_r]), p["b0"] - PAD)
            p["bf"] = o + PAD
            p["a"], p["b"] = int(round(p["af"])), int(round(p["bf"]))
            p["y"] = y
            # the 20 ms alone, at the pinned place
            p["pl"] = ncc(y[p["a"]:p["a"] + PAD], pcm[e_u:e_u + PAD])
            p["pr"] = ncc(y[p["b"] - PAD:p["b"]], pcm[s_v - PAD:s_v])
        # Each pin is good to about a sample, so no single play decides the length: the plays vote. Measured lengths
        # of well-attested gaps land within 0.03 ms of a multiple of HALF a ms (100.0, 144.0, 562.0 ... but also
        # 394.5, 148.5, 109.5, 91.5): 2.1.5's voice kept positions on a 0.5 ms grid, ours stores whole ms. So the
        # median must sit on the 0.5 ms grid; H4 is that true length, H the whole-ms length it gets in our voice.
        hs = np.array([p["bf"] - p["af"] for p in P])
        hs = hs[np.isfinite(hs)]
        core = hs[np.abs(hs - np.median(hs)) <= 12] if len(hs) else np.array([float(s_v - e_u)])
        if not len(core):
            # two plays that disagree widely: no vote possible, the gates below refuse it
            core = hs[:1]
        hmed = float(np.median(core))
        H4 = int(4 * round(hmed / 4))
        H = int(8 * np.ceil(H4 / 8))
        off = hmed - H4
        agree = [p for p in P if abs(p["bf"] - p["af"] - H4) <= 3]
        ref = max(agree or P, key=lambda p: min(p["cl"], p["cr"]))
        row.update({"agree": len(agree), "hole": H, "hole_true": H4, "h_median": round(hmed, 2), "h_iqr": round(float(np.subtract(*np.percentile(core, [75, 25]))), 2),
                    "c_left": ref["cl"], "c_right": ref["cr"], "pad_l": ref["pl"], "pad_r": ref["pr"], "ref_stem": ref["stem"],
                    "ref_a": int(ref["a"]), "ref_b": int(ref["b"])})
        status, audio, src = "ok", None, "clip"
        if fo is not None and (fo[0] == H4 or len(agree) < 2 or H4 <= 2 * PAD):
            # the file settles it by itself; the clips only have to not contradict it
            if abs(fo[0] - hmed) > 4:
                status = f"REFUSED: file says {fo[0] / 8:.1f} ms, the clip says {hmed / 8:.1f} ms"
            else:
                H4 = fo[0]
                H = int(8 * np.ceil(H4 / 8))
                audio, src = (to_ms_grid(fo[1], H) * 32768).round().astype(np.int16), "file only"
                row["hole"], row["hole_true"] = H, H4
        if audio is None and status == "ok":
            if abs(off) > (0.8 if len(agree) >= 3 else 0.5):
                status = f"REFUSED: length {hmed / 8:.3f} ms over {len(core)} plays is not on the 0.5 ms grid"
            elif not agree:
                status = "REFUSED: no play agrees with the voted length"
            elif H4 <= 2 * PAD:
                status = "REFUSED: 40 ms or less but the file's two 20 ms pieces do not overlap identically"
            elif len(agree) < 2 and min(ref["pl"], ref["pr"]) < 0.7:
                status = "REFUSED: one play only and an edge does not match the file"
            elif min(ref["cl"], ref["cr"]) < 0.6:
                status = "REFUSED: a pin is weak"
            elif max(ref["pl"], ref["pr"]) < 0.5:
                status = "REFUSED: neither edge matches the file's 20 ms"
            else:
                # anchor on the surer pin, give the gap its voted length, and cut the clip at that fractional place
                y = ref["y"]
                af = ref["bf"] - H4 if ref["cr"] >= ref["cl"] else ref["af"]
                raw = frac_cut(y, af, H4)
                pl, pr = pcm[e_u:e_u + PAD], pcm[s_v - PAD:s_v]
                den = float(np.sqrt(np.mean(raw[:PAD] ** 2) + np.mean(raw[-PAD:] ** 2)) + 1e-9)
                gain = float(np.sqrt(np.mean(pl ** 2) + np.mean(pr ** 2))) / den
                row["pad_l"], row["pad_r"] = ncc(raw[:PAD], pl), ncc(raw[-PAD:], pr)
                # the stretch between the two 20 ms pieces, with XF samples of overlap into each; onto the ms grid if needed
                m = to_ms_grid(raw[PAD - XF:H4 - PAD + XF] * gain, H - 2 * PAD + 2 * XF)
                r = np.linspace(0.0, 1.0, XF, dtype=np.float32)
                g = np.empty(H, np.float32)
                g[:PAD - XF] = pl[:PAD - XF]
                g[PAD - XF:PAD] = pl[PAD - XF:] * (1 - r) + m[:XF] * r
                g[PAD:H - PAD] = m[XF:-XF]
                g[H - PAD:H - PAD + XF] = m[-XF:] * (1 - r) + pr[:XF] * r
                g[H - PAD + XF:] = pr[XF:]
                audio = np.clip(g * 32768, -32768, 32767).round().astype(np.int16)
                row["gain"] = gain
                same = [ncc(raw, frac_cut(p["y"], p["bf"] - H4 if p["cr"] >= p["cl"] else p["af"], H4)) for p in agree[:20] if p is not ref]
                row["same_min"] = min(same) if same else None
        row.update({"status": status, "source": src})
        if audio is not None:
            np.save(out / f"{rec}_{u}.npy", audio)
            full = np.concatenate([(pcm[recs_start(rec, names, vo, st, u):e_u] * 32768).round().astype(np.int16), audio,
                                   (pcm[s_v:s_v + 16000] * 32768).round().astype(np.int16)])
            sf.write(out / f"{rec}_{u}.wav", full, SR, subtype="PCM_16")
        rows.append(row)
        print(f"{rec:15} {u:7d} {len(P):5d} {len(agree):5d} {k:3d} {H / 8:6.1f} {hmed / 8:8.3f} {row.get('pad_l', 0):5.2f} / {row.get('pad_r', 0):4.2f} {src:>9}  {status}  [{text}]")
    (out / "p0.json").write_text(json.dumps(rows))
    ok = [r for r in rows if r["status"] == "ok"]
    print(f"{len(ok)} of {len(rows)} gaps accepted ({sum(r['source'] == 'file only' for r in ok)} from the voice file alone); "
          f"{sum(r['plays'] for r in ok)} of {sum(r['plays'] for r in rows)} plays; {sum(r['hole'] for r in ok) / SR:.2f} s; {sum(r['k'] for r in ok)} half-phones; "
          f"odd half-phone counts among the accepted: {sum(r['k'] % 2 for r in ok)}")


def recs_start(rec, names, vo, st, u):
    """a little of the recording before the gap, for the listening file"""
    return int(max(st[u] - 8000, st[np.flatnonzero(vo.file_idx == vo.file_idx[u])[0]]))


if __name__ == "__main__":
    main()
