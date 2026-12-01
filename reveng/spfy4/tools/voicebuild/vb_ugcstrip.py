#!/usr/bin/env python3
"""Strip the UGC envelope code from the head of a corpus's `.txt` files.

A zone-forecast section from the IEM archive opens with machine markup:

    TXZ012-017-051330. POTTER-RANDALL. Tonight. MOSTLY CLOUDY. ...
    ^ UGC zone list + expiry           ^ the forecast actually starts here

CRS never spoke that first field, but our front end has no way to know: it
renders it as "tea eks zee twelve dash seventeen dash fifty one thousand three
hundred thirty" -- a dozen words of speech that is not in the audio, at the one
place where an aligner has no earlier context to recover from.

⭐ MEASURED, NOT ASSUMED. Whisper transcribed all 430 Tom recordings, and it
plays no part in writing this text, so it is an independent witness:

    field                    heard
    UGC code (spelled out)    0.0%    <- strip it
    zone name                26.2%    <- kept; see the warning below
    body opening (control)   88.1%    <- Whisper hears openings fine

⚠ THE ZONE NAME IS A SEPARATE PROBLEM AND THIS TOOL DOES NOT SOLVE IT. At 26%
the name is often replaced in the audio by a station preamble the product does
not contain -- "here is the seven day forecast for Amarillo and surrounding
areas" where the text says "POTTER-RANDALL". That head mismatch survives this
strip. Measure it after aligning (`vb_alignaudit.py`) rather than guessing.

⚠ Donna's corpus has ZERO of these (0 of 304): her products are observation and
summary types that carry no UGC line. This is a product-class difference, so
running the tool over her corpus is a no-op, not a correction.

Rewrites in place and prints what changed.

    py vb_ugcstrip.py --dir <corpus audio dir>
    py vb_ugcstrip.py --dir <corpus audio dir> --dry-run
"""
import argparse
import re
import sys
from pathlib import Path

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

# CCZnnn, optionally a >range and further -nnn members, then a -DDHHMM expiry.
# The trailing separator is '.' in the sectioned text and '-' in raw product.
UGC = re.compile(
    r"^\s*[A-Z]{2}[ZC]\d{3}(?:[->]\d{3})*(?:-\d{3})*-\d{6}\s*[-.]\s*")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", required=True)
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()

    d = Path(a.dir)
    txts = sorted(d.glob("*.txt"))
    if not txts:
        print(f"no .txt in {d}", file=sys.stderr)
        return 1

    hit = 0
    chars = 0
    shown = 0
    for p in txts:
        t = p.read_text(encoding="utf-8", errors="replace")
        m = UGC.match(t)
        if not m:
            continue
        hit += 1
        chars += m.end()
        if shown < 4:
            shown += 1
            print(f"  {p.name}\n    - {t[:m.end()].strip()!r}\n"
                  f"    + {t[m.end():m.end() + 46].strip()!r}...")
        if not a.dry_run:
            p.write_text(t[m.end():], encoding="utf-8")

    verb = "would strip" if a.dry_run else "stripped"
    print(f"\n{verb} the UGC head from {hit:,} of {len(txts):,} texts "
          f"({100.0 * hit / len(txts):.1f}%), {chars:,} chars")
    if hit and not a.dry_run:
        print("  ⚠ regenerate the sidecars: vb_fecap -> make_labs_dir -> "
              "vb_spcap, then re-align")
    return 0


if __name__ == "__main__":
    sys.exit(main())
