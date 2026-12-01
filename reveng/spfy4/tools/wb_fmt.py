"""Audio format of every file in a directory — a thin CLI over
`spfy4m.core.audio_format`.

ENCODING IS LOAD-BEARING HERE, not cosmetic. Two results rest on it:

  * A reference sounding "duller" than another turned out to be entirely
    16 kHz/24 kbps vs 44.1 kHz/129 kbps. Without checking, that would have
    been read as evidence about the ENGINE.
  * 16 kHz mono 24 kbps is the CRS web-publishing signature and separates
    real CRS output from human PSAs and briefings with zero false positives
    ([[reference_wayback_crs_harvest]]).

    python wb_fmt.py [dir]
"""
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from spfy4m import core                                     # noqa: E402


def main():
    d = Path(sys.argv[1] if len(sys.argv) > 1
             else r"/home/wags/ctmp/spfy_listen_wayback")
    files = sorted(p for p in d.rglob("*")
                   if p.is_file() and p.suffix.lower() in (".mp3", ".wav"))
    print(f"{'file':34s} {'codec':9s} {'rate':>7s} {'ch':>2s} {'kbps':>5s} "
          f"{'secs':>7s}")
    print("-" * 70)
    sigs = Counter()
    for p in files:
        i = core.audio_format(p)
        if not i:
            print(f"{p.name[:34]:34s} UNREADABLE")
            sigs["unreadable"] += 1
            continue
        print(f"{p.name[:34]:34s} {str(i['codec']):9s} {i['sr']:7d} "
              f"{i['ch']:2d} {i['kbps']:5d} {i['secs']:7.1f}")
        sigs[f"{i['codec']} {i['sr']}Hz {i['ch']}ch {i['kbps']}kbps"] += 1
    print(f"\n{len(files)} file(s); distinct signatures:")
    for s, n in sigs.most_common():
        crs = "  <- CRS web-publishing signature" if "16000Hz 1ch 24kbps" in s \
            else ""
        print(f"  {n:5d}  {s}{crs}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
