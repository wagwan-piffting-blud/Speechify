"""Does each s2m pin row actually play? Renders sentences with VOICE_DIR in s2m mode using PINS as the pin table and,
for every FE word of every sentence, finds the row the engine would choose (same rule as s2m_match: word + uid count,
most specific context wins) and compares the played uids. Lists FE words of each sentence so contexts can be checked.
  python s2m_verify.py VOICE_DIR PINS.s2m --text "SENTENCE" ... [--words w1,w2] [--all]"""
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from n6_agree import arg, render  # noqa: E402


def rows_of(path):
    out = []
    for ln in Path(path).read_text(encoding="utf-8").splitlines():
        body = ln.split("#")[0].split()
        if len(body) < 4 or ln.startswith("#"):
            continue
        out.append((body[0], body[1], body[2], [int(x) for x in body[3:]]))
    return out


def match(rows, w, pv, nx, cnt):
    best, sc_b = None, -1
    for r in rows:
        if r[0] != w or len(r[3]) != cnt:
            continue
        sc = 0
        if r[1] != "*":
            if r[1] != pv:
                continue
            sc += 2
        if r[2] != "*":
            if r[2] != nx:
                continue
            sc += 1
        if sc > sc_b:
            best, sc_b = r, sc
    return best


def main():
    vd, pins = sys.argv[1], sys.argv[2]
    rows = rows_of(pins)
    want = set(arg("--words", "").split(",")) - {""}
    sents = [sys.argv[i + 1] for i, a in enumerate(sys.argv) if a == "--text"]
    env = {"SPFY_2_MODE": "1", "SPFY_S2M_PINS": str(Path(pins).resolve())}
    for s in sents:
        words, uids, centres = render(vd, s, env)
        pau = {centres[0] & ~1, centres[0] | 1} if centres else set()
        sp = [u for u, c in zip(uids, centres) if c not in pau]
        print(f"\n{s}\n  FE: " + " ".join(f"{w}/{len(p)}" for w, p in words))
        if sum(2 * len(p) for _, p in words) != len(sp):
            print("  !! FE/pick count mismatch; skipped")
            continue
        k = 0
        for i, (w, ph) in enumerate(words):
            n = 2 * len(ph)
            got = sp[k:k + n]
            k += n
            wn = re.sub(r"[^a-z0-9']", "", w.lower())
            if want and wn not in want:
                continue
            pv = re.sub(r"[^a-z0-9']", "", words[i - 1][0].lower()) if i else "^"
            nx = re.sub(r"[^a-z0-9']", "", words[i + 1][0].lower()) if i + 1 < len(words) else "$"
            r = match(rows, wn, pv, nx, n)
            same_word = [x for x in rows if x[0] == wn]
            if r:
                ok = got == r[3]
                print(f"  {'PLAYS ' if ok else 'NOPLAY'} {wn} ({pv} _ {nx}) row '{r[0]} {r[1]} {r[2]}' "
                      f"{'' if ok else 'got ' + ' '.join(map(str, got))}")
            elif same_word or "--all" in sys.argv:
                why = (f"rows exist with counts {sorted({len(x[3]) for x in same_word})} vs FE {n}, contexts "
                       f"{sorted({(x[1], x[2]) for x in same_word})[:4]}") if same_word else "no row"
                print(f"  NOROW  {wn} ({pv} _ {nx}) {why}")


if __name__ == "__main__":
    main()
