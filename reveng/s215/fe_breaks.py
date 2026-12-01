"""What the front end says about the phrase breaks around every phone, which fe_struct() drops: it only keeps "a
phrase ends here". The front end marks a phrase end with a boundary tone (L-L% / L-H%), sometimes a "%" mark, opens
the next phrase as "{." or "{,", and states the pause between them. 2.1.5 renders a word differently before a "%"
break than before a plain one (break_forms.py: "in the morning").
breaks(path) -> float32 (n_phones, NB), same phone order as tom_decode.fe_struct()."""
import re

import numpy as np

NAMES = ["break after: % mark", "break after: next phrase opens with", "break after: pause (x100 ms)", "break after: tone",
         "break before: % mark", "break before: this phrase opens with", "break before: pause (x100 ms)",
         "phones to the phrase end", "phones from the phrase start", "words to the phrase end", "words from the phrase start",
         "words in the phrase", "phrases to the next % break", "phrases since the last % break", "words to the next % break",
         "words since the last % break"]
NB = len(NAMES)
TOK = re.compile(r"\{.?|\}|%|pau\(p(\?d|\d+)\)|<[^>]*>")
OPEN = {".": 1, ",": 2}


def breaks(path):
    text = path.read_text(encoding="utf-8", errors="replace")
    phrases, cur, pending = [], None, {"pct": 0, "pause": 0.0}
    for m in TOK.finditer(text):
        t = m[0]
        if t.startswith("{"):
            cur = {"open": OPEN.get(t[1:2], 3), "start_pct": pending["pct"], "start_pause": 0.0, "words": [], "tone": 0, "closed": False,
                   "end_pct": 0, "end_open": 0, "end_pause": 0.0}
            pending = {"pct": 0, "pause": 0.0}
        elif t == "}":
            if cur is not None:
                cur["closed"] = True
                phrases.append(cur)
                cur = None
        elif t == "%":
            pending["pct"] = 1
            if phrases:
                phrases[-1]["end_pct"] = 1
        elif t.startswith("pau("):
            if cur is not None and not cur["words"] and m[1] and m[1].isdigit():
                cur["start_pause"] = int(m[1]) / 100.0
                if len(phrases) and phrases[-1]["closed"]:
                    phrases[-1]["end_pause"] = cur["start_pause"]
        elif cur is not None:
            body = t[t.find("[") + 1:t.rfind("]")] if "[" in t else ""
            n_ph, has_syl = 0, False
            for x in body.split():
                if re.match(r"\.(\d)(.*)", x):
                    has_syl = True
                    if ";L-H%" in x:
                        cur["tone"] = 2
                    elif ";" in x and cur["tone"] == 0:
                        cur["tone"] = 1
                elif "(p" in x:
                    n_ph += 1
            if n_ph:
                cur["words"].append(n_ph)
    for a, b in zip(phrases, phrases[1:]):
        a["end_open"] = b["open"]
    rows = []
    n = len(phrases)
    # position inside the stretch between two % breaks
    since, k = [], 0
    for p in phrases:
        if p["start_pct"]:
            k = 0
        since.append(k)
        k += 1
    until, k = [0] * n, 0
    for i in range(n - 1, -1, -1):
        if phrases[i]["end_pct"] or i == n - 1:
            k = 0
        until[i] = k
        k += 1
    for i, p in enumerate(phrases):
        tot = sum(p["words"])
        nw = len(p["words"])
        w_before = sum(len(phrases[j]["words"]) for j in range(i - since[i], i))
        w_after = sum(len(phrases[j]["words"]) for j in range(i + 1, i + until[i] + 1))
        done = 0
        for wi, cnt in enumerate(p["words"]):
            for q in range(cnt):
                rows.append([p["end_pct"], p["end_open"], p["end_pause"], p["tone"], p["start_pct"], p["open"], p["start_pause"],
                             tot - 1 - done, done, nw - 1 - wi, wi, nw, until[i], since[i], w_after + nw - 1 - wi, w_before + wi])
                done += 1
    return np.array(rows, np.float32).reshape(-1, NB)
