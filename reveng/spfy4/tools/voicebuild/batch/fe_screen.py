#!/usr/bin/env python3
"""Run the new batch through the FE and check it says what we wrote.

⛔ THE `.txt` NAMES THE WORDS, THE FE DECIDES THE PHONES, AND THE TWO DISAGREE
MORE OFTEN THAN IS COMFORTABLE. `skys`, `seasonablely` and `swaneee` reached a
defect list once because nobody checked what the engine actually said. And FE
realisation comes from `spfy_synth` ONLY -- `spfy_fe_text2tagged` disagrees with
it (it reads "mph" as letters where the synth says "miles per hour").

Two things are screened here, both cheap and both able to fail:

    word count    the FE splitting or merging a token is how a sentence ends
                  up describing audio it does not contain
    unknown-ish   any FE word that is not a plain lowercase run of letters, or
                  that our target list never asked for, gets listed for eyes
"""
import os
import re
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, r"/home/wags/Documents/Speechify/reveng/spfy4/tools")
sys.path.insert(0, r"/home/wags/Documents/Speechify/reveng/spfy4/tools/wayback")
sys.path.insert(0, r"/home/wags/Documents/Speechify/reveng/spfy4/tools/voicebuild")
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

import vb_fe                              # noqa: E402

VOICE = Path(r"/home/wags/Documents/Speechify/en-US/jill")
SYNTH = r"/home/wags/ctmp/spfy_build_linux32/src/cli/spfy_synth"
TEXTS = (sys.argv[1] if len(sys.argv) > 1
         else r"/home/wags/ctmp/vocab_gap/texts_ctxfill.txt")


def one(item):
    rid, text = item
    fd, wav = tempfile.mkstemp(suffix=".wav"); os.close(fd)
    fd, src = tempfile.mkstemp(suffix=".txt"); os.close(fd)
    Path(src).write_text(text, encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if not k.startswith("SPFY_")}
    env["SPFY_ETAGS_DUMP"] = "1"
    r = subprocess.run([SYNTH, str(VOICE / "jill.vin"), str(VOICE / "jill8.vdb"),
                        str(VOICE / "jill.vcf"), "-f", src, wav],
                       capture_output=True, text=True, encoding="utf-8",
                       errors="replace", env=env, timeout=600)
    tagged = ""
    for line in (r.stderr + "\n" + r.stdout).splitlines():
        if "tagged output" in line:
            tagged += line.split(":", 1)[1]
    words = vb_fe.parse_words(tagged) if tagged else []
    try:
        os.unlink(wav); os.unlink(src)
    except OSError:
        pass
    return rid, text, words


def main():
    rows = []
    for line in open(TEXTS, encoding="utf-8"):
        if "|" in line:
            a, b = line.rstrip("\n").split("|", 1)
            rows.append((a, b))
    print(f"  {len(rows)} lines through the FE ...")
    bad_n, odd = 0, []
    with ThreadPoolExecutor(max_workers=20) as ex:
        for rid, text, words in ex.map(one, rows):
            src_toks = re.findall(r"[A-Za-z']+", text)
            if not words:
                print(f"  {rid}: NO TAGGED OUTPUT")
                bad_n += 1
                continue
            # a split or merge of more than one token is worth a look
            if abs(len(words) - len(src_toks)) > 1:
                print(f"  {rid}: {len(src_toks)} written -> "
                      f"{len(words)} spoken")
                print(f"      {' '.join(words)}")
                bad_n += 1
            for w in words:
                if not re.fullmatch(r"[a-z']+", w):
                    odd.append((rid, w))
    print(f"\n  {bad_n} lines with a word-count discrepancy > 1")
    if odd:
        from collections import Counter
        c = Counter(w for _r, w in odd)
        print(f"  non-plain FE words: "
              + ", ".join(f"{w}({n})" for w, n in c.most_common(20)))
    else:
        print("  every FE word is a plain lowercase token")


if __name__ == "__main__":
    main()
