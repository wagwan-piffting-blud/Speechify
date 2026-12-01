#!/usr/bin/env python3
"""
Pass 2b — dump spfy's intended FE phonemes per target (what spfy SAYS).

Runs the canonical hosted FE (`spfy_fe_host_dump.exe`) on each target's text and
parses the tagged output into per-word phoneme sequences (+ POS, lexical stress,
ToBI accent). This is the reference "spfy intent" side that the audio-side diff
(phone recognizer / acoustic localization) is compared against. Writes
`data/fe_phonemes.json` and prints a readable table.

Usage (any python — only stdlib + config):
    python fe_phonemes.py
    python fe_phonemes.py --text "This is a radar indicated threat."
"""
import argparse
import json
import re
import sqlite3
import subprocess

import config

FE_EXE = config.SPFY_EXE.parent / "spfy_fe_host_dump.exe"
TAG_RE = re.compile(r"tagged output \(\d+ bytes\):\s*(.*)")
# offset field is "(off,len)" for the first word of an input token but empty
# "()" for expansion continuations (EDT->ee/dee/tea, 40%->forty/percent) — so
# accept any "(...)" content, else those continuation words get dropped.
WORD_RE = re.compile(r"<(\S+)\s+\([^)]*\)\s+(\S+)\s+\[(.*?)\]\s*>")
PHON_RE = re.compile(r"\b([a-z]+)\(p\d+\)")
SYL_RE = re.compile(r"\.(\d)(?:,([^\s]+))?")   # .stress[,accent] syllable marks


def fe_dump(text):
    r = subprocess.run([str(FE_EXE), str(config.TOM_VCF), text],
                       capture_output=True, text=True, timeout=60)
    out = (r.stderr or "") + "\n" + (r.stdout or "")
    m = TAG_RE.search(out)
    return m.group(1).strip() if m else ""


def parse_tagged(tagged):
    words = []
    for wm in WORD_RE.finditer(tagged):
        word, posst, body = wm.groups()
        pos, _, stress = posst.rpartition(",")
        accents = [a for _s, a in SYL_RE.findall(body) if a]
        words.append({"word": word, "pos": pos, "stress": stress,
                      "phones": PHON_RE.findall(body),
                      "accents": accents})
    return words


def phones_str(words):
    return " | ".join(" ".join(w["phones"]) for w in words)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--text", help="ad-hoc: dump one phrase and exit")
    args = ap.parse_args()
    if not FE_EXE.exists():
        raise SystemExit(f"FE exe not found: {FE_EXE}")

    if args.text:
        words = parse_tagged(fe_dump(args.text))
        print(phones_str(words))
        for w in words:
            print(f"  {w['word']:16} {w['pos']:10} str={w['stress']} "
                  f"acc={','.join(w['accents']) or '-':8} {' '.join(w['phones'])}")
        return

    con = sqlite3.connect(config.DB_PATH)
    targets = con.execute("SELECT slug, pattern FROM targets WHERE kind='cue' "
                          "ORDER BY count DESC").fetchall()
    con.close()

    out = {}
    for slug, pattern in targets:
        words = parse_tagged(fe_dump(pattern))
        out[slug] = {"text": pattern, "words": words}
        print(f"[{slug}] {pattern}")
        print(f"    {phones_str(words)}")

    path = config.DATA_DIR / "fe_phonemes.json"
    config.ensure_dirs()
    path.write_text(json.dumps(out, indent=1), encoding="utf-8")
    print(f"\nWrote {path} ({len(out)} targets)")


if __name__ == "__main__":
    main()
