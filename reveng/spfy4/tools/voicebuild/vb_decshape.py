#!/usr/bin/env python3
"""Show a RESOLVED hand decision in full, and locate the Whisper sidecars.

The section matcher has to reproduce what a person decided, so its output has
to be in the same terms. This prints a resolved entry with every field, plus
the sidecar layout, before any matcher is written against a guess about either.

    python vb_decshape.py
"""
import json
import os
import sys
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, HERE)

from paths import DECISIONS, WHISPER  # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass


def main():
    d = json.loads(Path(DECISIONS).read_text(encoding="utf-8"))
    res = {k: v for k, v in d.items() if not v.get("skipped")}
    don = {k: v for k, v in res.items() if v.get("speaker") == "donna"}
    print(f"{len(d):,} decisions, {len(res):,} resolved, "
          f"{len(don):,} resolved AND donna")
    for k, v in list(don.items())[:3]:
        print(f"\n  digest {k}")
        print(json.dumps(v, indent=4)[:900])

    print(f"\nwhisper root {WHISPER}")
    subs = sorted(p.name for p in Path(WHISPER).iterdir() if p.is_dir())
    print(f"  {len(subs)} subdirs: {', '.join(subs[:12])}")
    for s in subs[:2]:
        files = sorted(Path(WHISPER, s).iterdir())[:4]
        print(f"  {s}: {len(list(Path(WHISPER, s).iterdir())):,} files, "
              f"e.g. {[f.name for f in files]}")
        if files:
            body = files[0].read_text(encoding="utf-8", errors="replace")
            print(f"    head: {body[:300]!r}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
