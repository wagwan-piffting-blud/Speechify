"""Parse the FE's tagged output (SPFY_ETAGS_DUMP) — correctly.

⚠ THE BUG THIS REPLACES
-----------------------
`tools/tobi_map.py` used:

    <(\\S+)\\s+\\(\\?d,\\d+\\)\\s+([a-z]+),(\\d+)\\s+\\[(.*?)\\]\\s*>

which requires the parenthetical to be `(?d,N)`. But words produced by
NUMBER/ABBREVIATION EXPANSION carry an EMPTY parenthetical:

    <three (?d,3) noun,1 [...]>     <- kept
    <hundred () noun,1 [...]>       <- SILENTLY DROPPED
    <four () noun,1 [...]>          <- SILENTLY DROPPED

So every expanded word vanished, the parsed list ran short (140 against 148
transcript tokens on NWS_Warning), and accent labels were MISALIGNED with
word positions from the first number onward. Every accent-separation figure
in this project was computed through that. It also produced a phantom
"the FE cannot read 3:04 AM" finding that was pure parser artifact.

THE CONTROL
-----------
The FE's tagged word count MUST equal the number of word events the same
render emits. They are two independent views of the same word sequence, so
disagreement means the parser is wrong. `fe_tags()` checks this on every call
and reports it; nothing downstream should use the labels when it fails.
"""
import os
import re
import subprocess
from pathlib import Path

# TWO independent parser bugs, both found by the word-count control:
#   1. the parenthetical may be EMPTY -- `<hundred () noun,1 ...>` -- so it
#      must not require the `(?d,N)` form, or every number-expansion word is
#      dropped;
#   2. the POS tag may be COMPOUND -- `noun_verb`, `noun_verb_adj` -- so
#      `[a-z]+` silently skips those words too.
# Neither is visible without the control: the parse just comes up short and
# every per-word label after the first miss is off by one.
WORD_RE = re.compile(
    r"<(\S+)\s+\((?:[^)]*)\)\s+([a-z_]+),(\d+)\s+\[(.*?)\]\s*>")
BTONE_RE = re.compile(r"(L-L%|H-H%|L-H%|H-L%|L-|H-)")


def parse_tagged(tagged):
    """[{word, acc, btone, pos, stress}] from one tagged-output line."""
    out = []
    for m in WORD_RE.finditer(tagged):
        word, pos, stress, body = m.groups()
        bt = BTONE_RE.search(body)
        out.append({
            "word": word,
            "acc": ("H*" in body) or ("L*" in body),
            "btone": bt.group(1) if bt else "",
            "pos": pos,
            "stress": int(stress),
        })
    return out


def fe_tags(text, exe, vin, vdb, vcf, env_extra=None):
    """(labels, control) for `text`.

    control = {"ok": bool, "n_tagged": int, "n_events": int, "note": str}
    A False `ok` means the label list does not line up with the spoken words,
    so any per-word metric built on it is VOID for this text.
    """
    out = Path(r"/home/wags/ctmp/_spfy4m_tags.wav")
    wev = out.with_suffix(".wev")
    env = os.environ.copy()
    for k in [k for k in env if k.startswith("SPFY_")]:
        env.pop(k, None)
    env["SPFY_ETAGS_DUMP"] = "1"
    env["SPFY_WORD_EVENTS_FILE"] = str(wev)
    env.update(env_extra or {})
    r = subprocess.run([str(exe), str(vin), str(vdb), str(vcf), text,
                        str(out)], capture_output=True, text=True, env=env,
                       check=False)
    tagged = ""
    for line in r.stderr.splitlines():
        if "tagged output" in line:
            tagged = line.split(":", 1)[1]
    labels = parse_tagged(tagged)
    n_ev = len([l for l in wev.read_text().splitlines() if l.split()]) \
        if wev.exists() else -1
    ok = (n_ev >= 0) and (len(labels) == n_ev)
    return labels, {
        "ok": ok, "n_tagged": len(labels), "n_events": n_ev,
        "note": ("" if ok else
                 f"FE tagged {len(labels)} words but the render emitted "
                 f"{n_ev} word events — labels are misaligned, per-word "
                 f"metrics are VOID"),
    }
