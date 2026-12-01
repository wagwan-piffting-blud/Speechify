"""Put back audio the retail voice dropped, recovered from 2.1.5's own clips. Scratch output only: no voice file is
touched.
A hole = units U and U+1 of one recording where U+1 does not continue U. Every clip where 2.1.5 plays U, then only
unlabelled half-phones, then U+1 holds the dropped audio between the two. Both sides are pinned to the sample by
finding the voice's own audio (the run of units 2.1.5 played up to the hole, and the run after it) in the clip; the
decode's times are only good to a few ms. The hole audio is the stretch between the two, taken from the play whose
pins are surest among the plays that agree on its length; level is matched on the run before the hole.
Per hole, in OUT/<recording>_<U>/ (8 kHz):
  1_retail.wav            the recording as the voice stores it
  2_restored.wav          the same with the hole filled (24-sample crossfades at both seams)
  3_noaa_2.1.5.wav        2.1.5 around the hole, from the reference clip
  restore.json            everything hole_restore16.py and a later voice build need
and OUT/summary.json + a table on stdout. With PICKS STEM "phrase": also phrase_*.wav for that phrase in the folder of
the hole it crosses (the selector's units butted together, with and without the recovered audio).
  source tom_env.sh; MTCUF_DATA=/home/wags/Documents/mtcuf/data python hole_restore.py all|U[,U...] OUT [PICKS STEM "phrase"]"""
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np
import soundfile as sf

sys.path.insert(0, "/home/wags/Documents/mtcuf")
from mtcuf import paths, voicedb  # noqa: E402

from break_forms import parse  # noqa: E402
from rank_fit import Voice  # noqa: E402
from tom_choice import DENSE, FE, VD  # noqa: E402
from tom_decode import fe_struct  # noqa: E402

WAV = Path("/mnt/d/__crs/wayback_by_speaker/tom")
SR = 8000
M = 80
XF = 24


def xfade(a, b):
    """a then b, the last XF samples of a faded into the first XF of b"""
    r = np.linspace(0.0, 1.0, XF, dtype=np.float32)
    return np.concatenate([a[:-XF], a[-XF:] * (1 - r) + b[:XF] * r, b[XF:]])


def ncc(a, b):
    return float(np.dot(a, b) / (np.linalg.norm(a) * np.linalg.norm(b) + 1e-9))


def locate(y, seg, guess):
    """where seg (voice audio) sits in the clip, within 15 ms of the decode's own time -> (start, correlation)"""
    best = (-1.0, guess)
    for o in range(guess - 120, guess + 121):
        if o < 0 or o + len(seg) > len(y):
            continue
        best = max(best, (ncc(y[o:o + len(seg)], seg), o))
    return best[1], best[0]


def scan(want, vo, st, du):
    """every play through a hole: {U: [play]}; want = set of U or None for all"""
    n = vo.n
    same = np.r_[False, vo.file_idx[1:] == vo.file_idx[:-1]]
    cont = same & (vo.flag_b != 0)
    hole_after = np.r_[same[1:] & ~cont[1:], False]
    joined = lambda x: st[x] + du[x] == st[x + 1]  # noqa: E731
    plays = defaultdict(list)
    for f in sorted(DENSE.glob("*.json")):
        d = json.loads(f.read_text())
        pos = {2 * q["p"] + q["h"]: q for q in d["positions"]}
        st_fe = None
        for s, q in pos.items():
            u = q["unit"]
            if q["conf"] < 1.0 or not 8 <= u < n - 8 or not hole_after[u] or (want is not None and u not in want):
                continue
            for k in range(1, 41):
                t = pos.get(s + k + 1)
                if t is None or t["chunk"] != q["chunk"]:
                    break
                if t["conf"] < 1.0:
                    continue
                if t["unit"] == u + 1:
                    nb = 0
                    while nb < 8 and pos.get(s - nb - 1, {"unit": -1})["unit"] == u - nb - 1 and pos[s - nb - 1]["conf"] >= 1.0 and joined(u - nb - 1):
                        nb += 1
                    nf = 1
                    while nf < 6 and pos.get(s + k + 1 + nf, {"unit": -1})["unit"] == u + 1 + nf and pos[s + k + 1 + nf]["conf"] >= 1.0 and joined(u + nf):
                        nf += 1
                    if st_fe is None:
                        st_fe = fe_struct(FE / f"{f.stem}.fe") if (FE / f"{f.stem}.fe").exists() else []
                    text = " ".join(st_fe[(s + j) // 2][0] for j in range(1, k + 1, 2)) if st_fe else ""
                    plays[u].append({"stem": f.stem, "s": s, "k": k, "nb": nb, "nf": nf, "q0": int(pos[s - nb]["start"]), "b0": int(t["start"]),
                                     "conf": min(q["conf"], t["conf"]), "sign": float(d.get("sign", 1.0)) or 1.0, "text": text})
                break
    return plays


def recover(u, plays, st, du, pcm):
    """-> dict with the hole audio (M samples of the clip's own audio kept either side) or None"""
    k = Counter(p["k"] for p in plays).most_common(1)[0][0]
    plays = [p for p in plays if p["k"] == k]
    for p in plays:
        y, _ = sf.read(WAV / f"{p['stem']}.wav", dtype="float32")
        if y.ndim > 1:
            y = y.mean(axis=1)
        y = p["sign"] * y
        left = pcm[st[u - p["nb"]]:st[u] + du[u]]
        right = pcm[st[u + 1]:st[u + p["nf"]] + du[u + p["nf"]]]
        o, p["c_left"] = locate(y, left, p["q0"])
        p["a"] = o + len(left)
        p["b"], p["c_right"] = locate(y, right, p["b0"])
        p["gain"] = float(np.sqrt(np.mean(left ** 2))) / float(np.sqrt(np.mean(y[o:p["a"]] ** 2)) + 1e-9)
        p["seg"] = y[p["a"] - M:p["b"] + M] if p["a"] - M >= 0 and p["b"] > p["a"] else None
        p["ctx"] = y[max(0, p["a"] - 4800):p["b"] + 4800]
    ok = [p for p in plays if p["seg"] is not None]
    if not ok:
        return None
    hlen = Counter(p["b"] - p["a"] for p in ok).most_common(1)[0][0]
    agree = [p for p in ok if abs(p["b"] - p["a"] - hlen) <= 2]
    ref = max(agree, key=lambda p: min(p["c_left"], p["c_right"]))
    fill = ref["seg"] * ref["gain"]
    same = [ncc(fill[M:-M][:min(len(fill), len(p["seg"])) - 2 * M], (p["seg"] * p["gain"])[M:-M][:min(len(fill), len(p["seg"])) - 2 * M])
            for p in agree if p is not ref and p["b"] - p["a"] == ref["b"] - ref["a"]]
    return {"fill": fill, "ref": ref, "k": k, "plays": len(plays), "agree": len(agree), "hole": ref["b"] - ref["a"],
            "same_min": min(same) if same else None, "same_n": len(same), "text": ref["text"]}


def main():
    vo = Voice(VD)
    st, du = (x.astype(np.int64) for x in voicedb.units()[:2])
    pcm = voicedb.tom8_pcm()
    want = None if sys.argv[1] == "all" else {int(x) for x in sys.argv[1].split(",")}
    root = Path(sys.argv[2])
    root.mkdir(parents=True, exist_ok=True)
    vb = voicedb.load_vin_plain(paths.VOICE_TOM / "tom.vin")
    names = voicedb.parse_feat_filenames(vb, *voicedb.vin_chunks(vb)["feat"])
    _, _, _, recs = voicedb.load_vdb(paths.VOICE_TOM / "tom8.vdb")
    plays = scan(want, vo, st, du)
    print(f"{len(plays)} holes 2.1.5 plays through")
    print(f"{'recording':16} {'unit':>7} {'plays':>6} {'agree':>6} {'half-ph':>8} {'ms':>7} {'pins L / R':>12} {'copies same':>12} {'20 ms L / R':>12}  dropped sounds")
    summary = []
    for u in sorted(plays, key=lambda x: -len(plays[x])):
        R = recover(u, plays[u], st, du, pcm)
        if R is None:
            print(f"{'?':16} {u:7d} {len(plays[u]):6d}  could not be cut out")
            continue
        rec = names[int(vo.file_idx[u])]
        r0, rn = recs[rec]
        e_u, s_v = int(st[u] + du[u]), int(st[u + 1])
        fill, ref = R["fill"], R["ref"]
        out = root / f"{rec}_{u}"
        out.mkdir(exist_ok=True)

        def filled(left, right):
            """left ends at the end of unit u, right starts at the start of u+1; fill carries M samples of overlap each side"""
            return xfade(xfade(left, fill[M - XF:len(fill) - M + XF]), right)

        sf.write(out / "1_retail.wav", pcm[r0:r0 + rn], SR, subtype="PCM_16")
        sf.write(out / "2_restored.wav", filled(pcm[r0:e_u], pcm[s_v:r0 + rn]), SR, subtype="PCM_16")
        sf.write(out / "3_noaa_2.1.5.wav", ref["ctx"], SR, subtype="PCM_16")
        ms_hp = R["hole"] / SR * 1000 / R["k"]
        # independent of the decode: the voice file keeps 20 ms past each edge of the hole; the recovered audio must
        # begin and end with exactly those
        P = min(160, R["hole"])
        hole_audio = fill[M:len(fill) - M]
        pad_l, pad_r = ncc(hole_audio[:P], pcm[e_u:e_u + P]), ncc(hole_audio[-P:], pcm[s_v - P:s_v])
        sure = (R["agree"] >= 2 and min(ref["c_left"], ref["c_right"]) >= 0.6) or min(pad_l, pad_r) >= 0.7
        flag = "" if sure and 12 <= ms_hp <= 160 and max(pad_l, pad_r) >= 0.5 else "  <-- CHECK"
        info = {"rec": rec, "r0": int(r0), "rn": int(rn), "e_u": e_u, "s_v": s_v, "hole": int(R["hole"]), "unit": int(u), "k": int(R["k"]),
                "plays": R["plays"], "agree": R["agree"], "c_left": ref["c_left"], "c_right": ref["c_right"], "same_min": R["same_min"],
                "text": R["text"], "ref_stem": ref["stem"], "ref_a": int(ref["a"]), "ref_b": int(ref["b"]), "gain": ref["gain"], "check": bool(flag),
                "pad_l": pad_l, "pad_r": pad_r}
        same = f"{R['same_min']:.2f} x{R['same_n']}" if R["same_min"] is not None else "-"
        print(f"{rec:16} {u:7d} {R['plays']:6d} {R['agree']:6d} {R['k']:8d} {R['hole'] / SR * 1000:7.1f} {ref['c_left']:5.2f} / {ref['c_right']:4.2f} {same:>12} "
              f"{pad_l:5.2f} / {pad_r:4.2f}  [{R['text']}]{flag}")

        if len(sys.argv) > 5:
            picks = json.loads(Path(sys.argv[3]).read_text())
            stem0, phrase = sys.argv[4], sys.argv[5].lower().split()
            words, _ = parse(FE / f"{stem0}.fe")
            wn = [w[0] for w in words]
            hit = next(i for i in range(len(wn)) if wn[i:i + len(phrase)] == phrase)
            lo = 2 * words[hit][4]
            hi = 2 * (words[hit + len(phrase) - 1][4] + len(words[hit + len(phrase) - 1][1]))
            pk = {int(a): b for a, b in picks[stem0]["model"].items()}
            slots = [s for s in range(lo, hi) if pk.get(s, -1) >= 0]
            s_u = next((s for s in slots if pk[s] == u), None)
            if s_u is not None:
                d = json.loads((DENSE / f"{stem0}.json").read_text())
                pos = {2 * q["p"] + q["h"]: q for q in d["positions"]}
                y, _ = sf.read(WAV / f"{stem0}.wav", dtype="float32")
                t_lo, t_hi = max(0, pos[lo]["start"] - 1200), min(len(y), pos[hi - 1]["start"] + 2400)
                cat = lambda us: np.concatenate([pcm[st[x]:st[x] + du[x]] for x in us])  # noqa: E731
                before = [pk[s] for s in slots if s <= s_u]
                after = [u + 1] + [pk[s] for s in slots if s > s_u + R["k"] + 1]
                sf.write(out / "phrase_1_noaa_2.1.5.wav", y[t_lo:t_hi], SR, subtype="PCM_16")
                sf.write(out / "phrase_2_selector_now.wav", cat([pk[s] for s in slots]), SR, subtype="PCM_16")
                sf.write(out / "phrase_3_selector_restored.wav", filled(cat(before), cat(after)), SR, subtype="PCM_16")
                info.update({"stem": stem0, "t_lo": int(t_lo), "t_hi": int(t_hi), "now": [int(pk[s]) for s in slots],
                             "before": [int(x) for x in before], "after": [int(x) for x in after]})
        (out / "restore.json").write_text(json.dumps(info))
        np.save(out / "fill.npy", fill.astype(np.float32))
        summary.append(info)
    (root / "summary.json").write_text(json.dumps(summary))
    print(f"{len(summary)} holes written under {root}; {sum(x['check'] for x in summary)} flagged to check; "
          f"audio put back: {sum(x['hole'] for x in summary) / SR:.2f} s, {sum(x['k'] for x in summary)} half-phones")


if __name__ == "__main__":
    main()
