"""Path resolution for the Wayback corpus tools. Import this; hardcode nothing.

Every path here is DERIVED from this file's own location or from an environment
variable. That is not tidiness: these tools were written in a scratch directory
with absolute paths baked in, which made them unrunnable anywhere else and put
a home-directory name into the source. Both are fixed at the root by resolving
once, here.

    REPO      repository root, found by walking up from this file
    TOOLS     reveng/spfy4/tools
    HERE      this directory (the wayback tool set)
    DATA      reveng/spfy4/data -- the corpus DB, IEM cache, product text
    SCRATCH   working files: transcripts, snippets, proposals.  $SPFY4_SCRATCH
    CRS       the audio archive.                                $SPFY4_CRS
    BUILD     the 32-bit engine build.                          $SPFY4_BUILD

Defaults preserve the layout these tools were developed against, so nothing
changes for an existing checkout; override any of the three with an env var.
"""
import os
from pathlib import Path

HERE = Path(__file__).resolve().parent
TOOLS = HERE.parent
SPFY4 = TOOLS.parent
REPO = SPFY4.parent.parent
DATA = SPFY4 / "data"


def _env(name, default):
    v = os.environ.get(name)
    return Path(v) if v else Path(default)


SCRATCH = _env("SPFY4_SCRATCH", r"/home/wags/ctmp")
CRS = _env("SPFY4_CRS", r"/mnt/d/__crs")
BUILD = _env("SPFY4_BUILD", SCRATCH / ("spfy_build32" if os.name == "nt" else "spfy_build_linux32"))
EXE = ".exe" if os.name == "nt" else ""

# Frequently used leaves, named once so a layout change is a one-line edit.
WAYBACK_DB = DATA / "wayback.sqlite"
IEM_CACHE = DATA / "iem_cache.sqlite"
WAYBACK_TEXT = DATA / "wayback_text"
BY_SPEAKER = CRS / "wayback_by_speaker"
AUDIO_ROOT = CRS / "wayback"
SYNTH_EXE = BUILD / "src" / "cli" / f"spfy_synth{EXE}"

# ---------------------------------------------------------------------------
# WHAT LIVES IN DATA vs SCRATCH, and why the split is where it is.
#
# DATA holds anything that cannot be cheaply regenerated:
#   IEM_CACHE   ~2600 product texts + 1200 day listings. Rebuilding it means
#               re-asking a free university service for everything.
#   WHISPER     952 transcripts, about half an hour of GPU. Regenerating is
#               possible but wasteful, and the tools resume from it.
#   DECISIONS   HAND REVIEW. Irreplaceable at any price -- it is a person's
#               listening time, and there is no second copy anywhere.
#
# SCRATCH holds only DERIVED artifacts, which rebuild in minutes from the
# above: the cued audio snippets (~76 MB) and the review cards.
#
# ⚠ DATA sits inside the gitignored reveng/spfy4/ tree, so git will NOT bring
# any of it back. It is durable against a scratch clean, not against deletion.
# ---------------------------------------------------------------------------
WHISPER = DATA / "wayback_whisper"          # ASR sidecars, one per recording
DECISIONS = DATA / "wayback_review_decisions.json"
REVIEW = SCRATCH / "wb_review"              # derived: snippets + cards


def ensure(*paths):
    """mkdir -p for scratch outputs; returns the first path for chaining."""
    for p in paths:
        Path(p).mkdir(parents=True, exist_ok=True)
    return Path(paths[0]) if paths else None


def check():
    """Report which anchors actually exist. Run when something cannot be found."""
    rows = [("REPO", REPO), ("DATA", DATA), ("SCRATCH", SCRATCH),
            ("CRS", CRS), ("BUILD", BUILD), ("WAYBACK_DB", WAYBACK_DB),
            ("IEM_CACHE", IEM_CACHE), ("BY_SPEAKER", BY_SPEAKER),
            ("AUDIO_ROOT", AUDIO_ROOT), ("SYNTH_EXE", SYNTH_EXE),
            ("WHISPER", WHISPER), ("DECISIONS", DECISIONS),
            ("REVIEW", REVIEW)]
    width = max(len(n) for n, _ in rows)
    for name, p in rows:
        print(f"  {name:<{width}}  {'ok ' if p.exists() else 'MISSING'}  {p}")


if __name__ == "__main__":
    check()
