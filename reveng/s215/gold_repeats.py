"""Natural experiments in the 2.1.5 Tom gold (mtcuf dense gold): the weather text repeats itself, 2.1.5 is deterministic.
  A  the same word in the same surrounding words, in different clips: does 2.1.5 play the same units? Context widened
     step by step (word alone, +-1 word, +-2, +-3, whole phrase, phrase and both neighbour phrases). The widest context
     gives the reference's own noise floor; the step where agreement saturates gives how far 2.1.5 looks.
  B  per sound-in-context (the engine's own candidate-list key: left, centre, right half-phone class): how many distinct
     units does 2.1.5 ever play, does that number stop growing, and are they in 3.0.5's list for that key?
  source tom_env.sh; python gold_repeats.py [--clips N]"""
import json
import re
import sys
from collections import Counter, defaultdict

import numpy as np

from offer_probe import phone_names
from prsl_audit import groups
from rank_fit import Voice
from tom_choice import DENSE, FE, VD, arg


def parse_fe(path):
    """-> [(word text, (phones...), phrase id, first phone index)]"""
    out, phrase, p = [], -1, 0
    for tok in re.findall(r"\{|\}|<[^>]*>", path.read_text(encoding="utf-8", errors="replace")):
        if tok == "{":
            phrase += 1
        elif tok.startswith("<"):
            body = tok[tok.find("[") + 1:tok.rfind("]")] if "[" in tok else ""
            ph = tuple(t[:t.index("(")] for t in body.split() if "(p" in t and not t.startswith("."))
            if ph:
                out.append((tok[1:].split()[0].lower(), ph, phrase, p))
                p += len(ph)
    return out, p


def main():
    vo = Voice(VD)
    n = vo.n
    stems = sorted(p.stem for p in DENSE.glob("*.json") if (FE / f"{p.stem}.fe").exists())
    mx = int(arg("--clips", 0))
    if mx:
        stems = stems[:mx]
    clips = []
    for stem in stems:
        words, np_ = parse_fe(FE / f"{stem}.fe")
        d = json.loads((DENSE / f"{stem}.json").read_text())
        if np_ != d["n_phones"]:
            continue
        u = np.full(2 * np_, -1, np.int64)
        for q in d["positions"]:
            if q["conf"] >= 1.0 and 0 <= q["unit"] < n:
                u[2 * q["p"] + q["h"]] = q["unit"]
        clips.append((stem, words, u))
    print(f"{len(clips)} clips, {sum(len(c[1]) for c in clips)} words, {sum(int((c[2] >= 0).sum()) for c in clips)} confident half-phones")

    # A: same word, same context
    levels = ["word alone", "+-1 word", "+-2 words", "+-3 words", "whole phrase", "phrase + both neighbour phrases"]
    tabs = [defaultdict(list) for _ in levels]
    inst = []
    for ci, (stem, words, u) in enumerate(clips):
        phr = defaultdict(list)
        for wi, w in enumerate(words):
            phr[w[2]].append(wi)
        ptxt = {k: tuple((words[i][0], words[i][1]) for i in v) for k, v in phr.items()}
        for wi, (txt, ph, pid, p0) in enumerate(words):
            us = tuple(u[2 * p0:2 * (p0 + len(ph))].tolist())
            if min(us) < 0 or len(us) < 4:
                continue
            ids = phr[pid]
            pos = ids.index(wi)

            def ctx(k):
                return tuple((words[ids[j]][0], words[ids[j]][1]) if 0 <= j < len(ids) else "|" for j in range(pos - k, pos + k + 1))
            keys = [ctx(0), ctx(1), ctx(2), ctx(3), (ptxt[pid], pos), (ptxt.get(pid - 1), ptxt[pid], ptxt.get(pid + 1), pos)]
            ii = len(inst)
            inst.append((ci, us))
            for t, k in zip(tabs, keys):
                t[k].append(ii)
    print(f"A  {len(inst)} complete words of 2+ phones (every half-phone confident). For each, the units 2.1.5 plays for the same word "
          "with the same context in OTHER clips:")
    for name, t in zip(levels, tabs):
        cov = same_mode = any_same = hp = hp_ok = 0
        for members in t.values():
            if len(members) < 2:
                continue
            for ii in members:
                ci, us = inst[ii]
                others = [inst[j][1] for j in members if inst[j][0] != ci]
                if not others:
                    continue
                cov += 1
                mode = Counter(others).most_common(1)[0][0]
                same_mode += mode == us
                any_same += us in others
                hp += len(us)
                hp_ok += sum(a == b for a, b in zip(us, mode))
        print(f"   {name:32} seen elsewhere {100 * cov / len(inst):5.1f}%   same units as the usual choice there {100 * same_mode / max(cov, 1):5.1f}% "
              f"(per half-phone {100 * hp_ok / max(hp, 1):5.1f}%)   same as at least one other clip {100 * any_same / max(cov, 1):5.1f}%")
    t = tabs[-1]
    big = [m for m in t.values() if len({inst[j][0] for j in m}) >= 5]
    nvar = np.array([len({inst[j][1] for j in m}) for m in big])
    top = np.array([Counter(inst[j][1] for j in m).most_common(1)[0][1] / len(m) for m in big])
    print(f"   widest context, words seen in 5+ clips ({len(big)} contexts): one single unit sequence every time {100 * np.mean(nvar == 1):.1f}%, "
          f"two {100 * np.mean(nvar == 2):.1f}%, three or more {100 * np.mean(nvar >= 3):.1f}%; the usual sequence covers {100 * top.mean():.1f}% of plays")

    # B: units per candidate-list key
    feat = {nm: i for i, nm in phone_names(VD).items()}
    lists = groups(next(VD.glob("*.vin")))
    seen = defaultdict(Counter)
    order = defaultdict(list)
    nokey = 0
    for stem, words, u in clips:
        names, phrase = [], []
        for txt, ph, pid, p0 in words:
            names += ph
            phrase += [pid] * len(ph)
        for p, nm in enumerate(names):
            if nm not in feat:
                continue
            ln = names[p - 1] if p > 0 and phrase[p - 1] == phrase[p] else "pau"
            rn = names[p + 1] if p + 1 < len(names) and phrase[p + 1] == phrase[p] else "pau"
            if ln not in feat or rn not in feat:
                continue
            for h in (0, 1):
                g = u[2 * p + h]
                if g < 0:
                    continue
                key = (feat[ln] * 2 + h) * 10000 + (feat[nm] * 2 + h) * 100 + feat[rn] * 2 + h
                nokey += key not in lists
                seen[key][int(g)] += 1
                order[key].append(int(g))
    tot = sum(sum(c.values()) for c in seen.values())
    print(f"B  {len(seen)} sound-in-context keys observed, {tot} plays; key has no list in 3.0.5: {100 * nokey / max(tot, 1):.1f}% of plays")
    for lo, hi in ((20, 49), (50, 199), (200, 999), (1000, 10 ** 9)):
        ks = [k for k, c in seen.items() if lo <= sum(c.values()) <= hi and k in lists]
        if not ks:
            continue
        nd = np.array([len(seen[k]) for k in ks])
        ls = np.array([len(lists[k]) for k in ks])
        inl = np.array([sum(v for g, v in seen[k].items() if g in set(lists[k].tolist())) / sum(seen[k].values()) for k in ks])
        dinl = np.array([np.mean([g in set(lists[k].tolist()) for g in seen[k]]) for k in ks])
        used = np.array([np.mean([g in seen[k] for g in lists[k].tolist()]) for k in ks])
        t1 = np.array([seen[k].most_common(1)[0][1] / sum(seen[k].values()) for k in ks])
        t3 = np.array([sum(v for _, v in seen[k].most_common(3)) / sum(seen[k].values()) for k in ks])
        late = np.array([len(set(order[k][len(order[k]) // 2:]) - set(order[k][:len(order[k]) // 2])) / max(len(seen[k]), 1) for k in ks])
        print(f"   keys played {lo}-{hi if hi < 10 ** 9 else '...'} times ({len(ks)} keys): distinct units 2.1.5 plays, median {int(np.median(nd))} "
              f"(90th percentile {int(np.percentile(nd, 90))}); 3.0.5's list size median {int(np.median(ls))}; the most played unit takes "
              f"{100 * t1.mean():.0f}% of plays, the top three {100 * t3.mean():.0f}%")
        print(f"        of 2.1.5's plays, the unit is in 3.0.5's list {100 * inl.mean():.0f}%; of 2.1.5's distinct units, in 3.0.5's list "
              f"{100 * dinl.mean():.0f}%; of 3.0.5's list members, ever played by 2.1.5 {100 * used.mean():.0f}%; distinct units first seen only "
              f"in the second half of the plays {100 * late.mean():.0f}%")


if __name__ == "__main__":
    main()
