"""Which recording does 2.1.5 Tom take for a stretch, and do the vendor's own per-unit fields explain it?
Gold = mtcuf dense decode of the Tom Wayback clips (s2lab/dense/tom_v1, confidence >= 1). For every gold run of 4-8
units, every other stretch of the voice with the same half-phone classes is an alternative. Features per stretch:
  context cost at the two edges (voice's ccos: adjacent phones pp1 / pn1, and two away pp2 / pn2) against the
  front end's phones; how far the recording fits beyond the stretch; share of flagged units; for each vendor
  position label (sp_syl_in_word, sp_word_in_phrase, sp_syl_in_phrase, sp_syl_type) the log-likelihood ratio of the
  units' label values given where the slot sits in the front end's structure (learned on the training clips: a
  table over position categories, no unit identities); F0 / duration against the class; acoustic distance from the
  class centre. A conditional logit fitted on half the clips is scored on the other half.
  python tom_choice.py [--clips 500] [--alts 100]"""
import json
import os
import re
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, "/home/wags/Documents/Speechify/reveng/spfy4/tools/voicebuild")
import vb_vin as V  # noqa: E402

from ccos_cmp import load  # noqa: E402
from ccos_file import runtime  # noqa: E402
from offer_probe import unit_phone_names as phone_names  # noqa: E402
from prsl_audit import own_keys  # noqa: E402
from rank_fit import Voice  # noqa: E402

# S215_VD / S215_DENSE / S215_ACOUSTIC point every tool that imports these at another voice (a restored build, or
# Donna's CrysMara: its folder, the clip labels in its unit numbering, its per-unit acoustic table). MTCUF_DATA must
# match. S215_FE: the clips' front-end files. S215_SPLIT "A,B,C": the learned targets train on clips [0, A) of the
# shuffled list and are scored on [B, C); the selector's own clips must lie in [0, A) (default "1200,1230,1335").
SPLIT = tuple(int(x) for x in os.environ.get("S215_SPLIT", "1200,1230,1335").split(","))
VD = Path(os.environ.get("S215_VD", "/home/wags/ctmp/s215/tom/voice/tom"))
DENSE = Path(os.environ.get("S215_DENSE", "/home/wags/ctmp/s2lab/dense/tom_v1"))
FE = Path(os.environ.get("S215_FE", "/home/wags/ctmp/s2lab/swife/tom"))
ACOUSTIC = Path(os.environ.get("S215_ACOUSTIC", "/home/wags/ctmp/s2lab/acoustic/tom.npy"))
VOWELS = set("aa ae ah ao aw ax ay eh er ey ih ix iy ow oy uh uw el en em".split())
SP = ("sp_syl_in_word", "sp_word_in_phrase", "sp_syl_in_phrase", "sp_syl_type")
NAMES = ["context cost, adjacent phones at the edges", "context cost, phones two away at the edges",
         "extra units the recording fits on the left (max 8)", "extra units it fits on the right (max 8)",
         "share of flagged units"] + [f"position label fit: {k}" for k in SP] + [
         "|F0 - class mean|", "|duration - class mean|", "F0 - class mean (signed)", "duration - class mean (signed)",
         "acoustic distance from the class centre"]
SETS = [("edge context + how far the recording fits", [0, 1, 2, 3]), ("+ flag", [0, 1, 2, 3, 4]),
        ("+ vendor position labels", list(range(9))), ("+ F0 / duration / acoustic typicality (everything)", list(range(14)))]


def arg(name, default):
    return sys.argv[sys.argv.index(name) + 1] if name in sys.argv else default


def fe_struct(path):
    """Per phone of the .fe: (name, joint position category, phrase id)."""
    out, phrase = [], -1
    words = []
    for tok in re.findall(r"\{|\}|<[^>]*>", path.read_text(encoding="utf-8", errors="replace")):
        if tok == "{":
            phrase += 1
            words = []
        elif tok == "}":
            syl_total = sum(len(w) for w in words)
            si = 0
            for wi, w in enumerate(words):
                wip = 0 if len(words) == 1 else 1 if wi == 0 else 3 if wi == len(words) - 1 else 2
                for k, (stress, acc, tone, phones) in enumerate(w):
                    siw = 0 if len(w) == 1 else 1 if k == 0 else 3 if k == len(w) - 1 else 2
                    sip = 0 if syl_total == 1 else 1 if si == 0 else 3 if si == syl_total - 1 else 4 if si == syl_total - 2 else 2
                    styp = min(stress, 2) * 2 + acc + 6 * tone
                    cat = ((siw * 4 + wip) * 5 + sip) * 12 + styp
                    out += [(p, cat, phrase) for p in phones]
                    si += 1
            words = []
        else:
            body = tok[tok.find("[") + 1:tok.rfind("]")] if "[" in tok else ""
            syls = []
            for t in body.split():
                m = re.match(r"\.(\d)(.*)", t)
                if m:
                    syls.append((int(m[1]), int("," in m[2]), int(";" in m[2]), []))
                elif "(p" in t:
                    if not syls:
                        syls.append((0, 0, 0, []))
                    syls[-1][3].append(t[:t.index("(")])
            syls = [s for s in syls if s[3]]
            if syls:
                words.append(syls)
    return out


def main():
    max_clips, max_alts = int(arg("--clips", 500)), int(arg("--alts", 100))
    vo = Voice(VD)
    r = V.Riff(V.read_encoded(next(VD.glob("*.vin"))))
    ver, data = V.unit_version(r)
    stride = V.UNIT_LAYOUT[ver]["size"]
    off = {name: o for name, o, _ in V.UNIT_FIELDS[ver]}["phone_ctx"]
    ctx = np.frombuffer(data, np.uint8, vo.n * stride).reshape(vo.n, stride)[:, off:off + 4].astype(np.int64)
    labels, raw = load(next(VD.glob("*.vin")))
    T = runtime(raw)
    nl = len(labels)
    lab_of = {p: labels.index(nm) for p, nm in phone_names(VD).items() if nm in labels}
    key, _ = own_keys(vo)
    cls = np.where(key >= 0, (key // 100) % 100, -1)
    hc = np.array([(c & 1) * nl + lab_of.get(c // 2, 0) if c >= 0 and c // 2 in lab_of else -1 for c in cls])
    flag = (vo.context_cost > 0).astype(np.float32)
    zf, zd = np.zeros(vo.n, np.float32), np.zeros(vo.n, np.float32)
    ac = np.load(ACOUSTIC).astype(np.float64)
    dist = np.zeros(vo.n, np.float32)
    for c in np.unique(cls[cls >= 0]):
        m = np.flatnonzero(cls == c)
        zd[m] = (vo.dur_like[m] - vo.dur_like[m].mean()) / (vo.dur_like[m].std() + 1e-9)
        v = m[vo.f0_mid[m] > 0]
        if len(v) > 5:
            zf[v] = (vo.f0_mid[v] - vo.f0_mid[v].mean()) / (vo.f0_mid[v].std() + 1e-9)
        ok = m[~np.isnan(ac[m]).any(axis=1)]
        if len(ok) > 5:
            z = (ac[ok] - ac[ok].mean(0)) / (ac[ok].std(0) + 1e-9)
            dist[ok] = np.sqrt((z ** 2).mean(1))
    sp = [np.clip(getattr(vo, k), 0, 15) for k in SP]
    same_next = np.r_[(vo.file_idx[1:] == vo.file_idx[:-1]) & (cls[1:] >= 0) & (cls[:-1] >= 0), False]
    # stretch index: start units by class sequence, per length
    index = {}
    for L in range(4, 9):
        ok = np.ones(vo.n - L, bool)
        h = np.zeros(vo.n - L, np.int64)
        for k in range(L):
            h = h * 131 + cls[k:vo.n - L + k] + 1
            if k < L - 1:
                ok &= same_next[k:vo.n - L + k]
        ok &= cls[L - 1:vo.n - 1] >= 0
        starts = np.flatnonzero(ok)
        order = np.argsort(h[starts], kind="stable")
        hs, so = h[starts][order], starts[order]
        cut = np.flatnonzero(np.r_[True, hs[1:] != hs[:-1], True])
        index[L] = ({int(hs[a]): so[a:b].copy() for a, b in zip(cut[:-1], cut[1:]) if b - a >= 2}, h)
    stems = sorted(p.stem for p in DENSE.glob("*.json"))
    rng = np.random.default_rng(0)
    stems = sorted(rng.choice(stems, min(max_clips, len(stems)), replace=False).tolist())
    runs = []
    for si, stem in enumerate(stems):
        fe_path = FE / f"{stem}.fe"
        if not fe_path.exists():
            continue
        st = fe_struct(fe_path)
        d = json.loads((DENSE / f"{stem}.json").read_text())
        if 2 * len(st) != 2 * d["n_phones"]:
            continue
        pos = [q for q in d["positions"] if q["conf"] >= 1.0 and 0 <= q["unit"] < vo.n and cls[q["unit"]] >= 0]
        i = 0
        while i < len(pos):
            j = i
            while (j + 1 < len(pos) and pos[j + 1]["unit"] == pos[j]["unit"] + 1 and pos[j + 1]["chunk"] == pos[j]["chunk"]
                   and 2 * pos[j + 1]["p"] + pos[j + 1]["h"] == 2 * pos[j]["p"] + pos[j]["h"] + 1):
                j += 1
            L = min(j - i + 1, 8)
            if L >= 4:
                g = pos[i]["unit"]
                runs.append((si % 2, g, L, [st[q["p"]][1] for q in pos[i:i + L]], st, pos[i]["p"], pos[i + L - 1]["p"],
                             2 * pos[i]["p"] + pos[i]["h"]))
            i = j + 1
    print(f"{len(stems)} clips, {len(runs)} runs of 4+ units (longer runs cut to 8)")
    # position-label tables from the training half: counts[field][category][value]
    counts = np.ones((len(SP), 960, 16))
    for fold, g, L, cats, _, _, _, _ in runs:
        if fold == 0:
            for k in range(L):
                for f in range(len(SP)):
                    counts[f, cats[k], sp[f][g + k]] += 1
    marg = np.stack([np.bincount(s, minlength=16) + 1.0 for s in sp])
    llr = np.log(counts / counts.sum(2, keepdims=True)) - np.log(marg / marg.sum(1, keepdims=True))[:, None, :]

    def lab(st, p, phrase):
        if 0 <= p < len(st) and st[p][2] == phrase and st[p][0] in labels:
            return labels.index(st[p][0])
        return -1

    id_of = {nm: p for p, nm in phone_names(VD).items()}

    def want_cls(st, slot, phrase):
        """Half-phone class the front end asks for at a clip slot (2 * phone index + half); -2 outside the phrase."""
        p, h = slot // 2, slot % 2
        if slot < 0 or p >= len(st) or st[p][2] != phrase or st[p][0] not in id_of:
            return -2
        return id_of[st[p][0]] * 2 + h

    X, first, fold_of, n_alts = [], [], [], []
    for fold, g, L, cats, st, p0, p1, s0 in runs:
        table, h = index[L]
        alts = table.get(int(h[g]) if g < len(h) else -1)
        if alts is None or len(alts) < 2:
            continue
        alts = alts[alts != g]
        n_alts.append(len(alts) + 1)
        if len(alts) > max_alts:
            alts = rng.choice(alts, max_alts, replace=False)
        A = np.r_[g, alts]
        f = np.zeros((len(A), len(NAMES)), np.float32)
        ph = st[p0][2]
        e0, e1 = A, A + L - 1
        for slot, (edge, p) in enumerate(((e0, p0 - 2), (e0, p0 - 1), (e1, p1 + 1), (e1, p1 + 2))):
            t = lab(st, p, ph)
            if t >= 0:
                c = ctx[edge, slot]
                v = np.where((c < nl) & (hc[edge] >= 0), T[np.maximum(hc[edge], 0), slot, t, np.minimum(c, nl - 1)], 0.0)
                f[:, 0 if slot in (1, 2) else 1] += v
        for d_, col in ((-1, 2), (1, 3)):
            ext = np.zeros(len(A))
            alive = np.ones(len(A), bool)
            for k in range(1, 9):
                u = (e0 - k) if d_ < 0 else (e1 + k)
                want = want_cls(st, (s0 - k) if d_ < 0 else (s0 + L - 1 + k), ph)
                alive &= (u >= 0) & (u < vo.n)
                uu = np.clip(u, 0, vo.n - 1)
                alive &= (vo.file_idx[uu] == vo.file_idx[A]) & (cls[uu] == want)
                ext += alive
            f[:, col] = ext
        for k in range(L):
            u = A + k
            f[:, 4] += flag[u] / L
            for fi in range(len(SP)):
                f[:, 5 + fi] += llr[fi, cats[k], sp[fi][u]] / L
            f[:, 9] += np.abs(zf[u]) / L
            f[:, 10] += np.abs(zd[u]) / L
            f[:, 11] += zf[u] / L
            f[:, 12] += zd[u] / L
            f[:, 13] += dist[u] / L
        first.append(sum(len(x) for x in X))
        X.append(f)
        fold_of.append(fold)
    Xa = np.concatenate(X)
    first = np.array(first)
    sizes = np.diff(np.r_[first, len(Xa)])
    fold_of = np.array(fold_of)
    rid = np.repeat(np.arange(len(first)), sizes)
    print(f"{len(first)} runs with alternatives; recordings fitting the same stretch: median {int(np.median(n_alts))}, "
          f"quartiles {int(np.percentile(n_alts, 25))} / {int(np.percentile(n_alts, 75))}")
    tr_rows = fold_of[rid] == 0
    mu, sd = Xa[tr_rows].mean(0), Xa[tr_rows].std(0) + 1e-6
    Z = (Xa - mu) / sd
    print("single features (training half): where 2.1.5's stretch ranks among the alternatives (50% = no information)")
    for q in np.argsort(-np.abs(np.array([0.0] * len(NAMES)))):
        pass
    ranks = []
    for q in range(len(NAMES)):
        v = Xa[:, q]
        gval = v[first][rid]
        lo = np.add.reduceat((v < gval).astype(np.float64), first) + 0.5 * (np.add.reduceat((v == gval).astype(np.float64), first) - 1)
        pct = (lo / np.maximum(sizes - 1, 1))[fold_of == 0].mean()
        ranks.append((abs(pct - 0.5), pct, q))
    for _, pct, q in sorted(ranks, reverse=True):
        print(f"   {100 * pct:5.1f}%  2.1.5 {Xa[first, q][fold_of == 0].mean():8.3f}  others {np.delete(Xa[:, q], first).mean():8.3f}  {NAMES[q]}")

    def top1(w, fold):
        s = Z @ w
        best = np.maximum.reduceat(s, first)
        ties = np.add.reduceat((s == best[rid]).astype(np.float64), first)
        hit = (s[first] == best) / ties
        m = fold_of == fold
        return 100 * hit[m].mean(), 100 * (1 / sizes[m]).mean()

    print("conditional logit, fitted on one half of the clips, scored on the other: 2.1.5's stretch ranked first")
    w_last = None
    for label, qs in SETS:
        w = np.zeros(len(NAMES))
        mask = np.zeros(len(NAMES))
        mask[qs] = 1
        Zt, ft, rt = Z[tr_rows], None, None
        tr_first = np.flatnonzero(np.r_[True, rid[tr_rows][1:] != rid[tr_rows][:-1]])
        n_tr = len(tr_first)
        for it in range(300):
            s = Zt @ w
            mx = np.maximum.reduceat(s, tr_first)
            e = np.exp(s - np.repeat(mx, np.diff(np.r_[tr_first, len(s)])))
            p = e / np.repeat(np.add.reduceat(e, tr_first), np.diff(np.r_[tr_first, len(s)]))
            grad = Zt[tr_first].sum(0) - (p[:, None] * Zt).sum(0)
            w += (1.0 if it < 100 else 0.5) * mask * (grad / n_tr - 1e-3 * w)
        a, ca = top1(w, 0)
        b, cb = top1(w, 1)
        print(f"   train {a:5.1f}% (chance {ca:4.1f}%)   held-out {b:5.1f}% (chance {cb:4.1f}%)   {label}")
        w_last = w
    print("weights of the full model (per standard deviation; negative = 2.1.5 prefers a lower value)")
    for q in np.argsort(-np.abs(w_last)):
        print(f"   {w_last[q]:+7.3f}  {NAMES[q]}")


if __name__ == "__main__":
    main()
