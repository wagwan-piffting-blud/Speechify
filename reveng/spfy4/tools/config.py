"""
Speechify-4 emulation — shared configuration.

Single source of truth for every path/constant used by the reveng/spfy4
corpus + reference-clip tooling. Import this from every tool:

    import config
    con = sqlite3.connect(config.DB_PATH)

This pass is INFRASTRUCTURE ONLY (corpus index + phrase mining + clip
slicing). The spfy synthesis exe / Tom voice triplet are wired here for the
NEXT pass (acoustic differential analysis) but are not invoked yet.
"""
import re
from pathlib import Path

# --- Repo + project layout -------------------------------------------------
# config.py lives in reveng/spfy4/tools/, so the repo root is 3 levels up.
TOOLS_DIR  = Path(__file__).resolve().parent
SPFY4_DIR  = TOOLS_DIR.parent                  # reveng/spfy4
REVENG_DIR = SPFY4_DIR.parent                  # reveng
REPO_ROOT  = REVENG_DIR.parent                 # repo root

DATA_DIR  = SPFY4_DIR / "data"                 # gitignored
REFS_DIR  = DATA_DIR / "refs"
PLOTS_DIR = DATA_DIR / "plots"
DB_PATH   = DATA_DIR / "corpus.db"

SEED_PHRASES_PATH = TOOLS_DIR / "seed_phrases.txt"

# --- Ground-truth corpus (external, read-only) -----------------------------
SRT_ROOT    = Path(r"/mnt/d/__crs/srt")
SYNCED_ROOT = Path(r"/mnt/d/__crs/synced")
AUDIO_EXTS  = (".mp3", ".wav")                 # probe order

# --- spfy synthesis (NEXT pass — not invoked this pass) --------------------
# win32 build lives under spfy_build32 (per user).
SPFY_EXE = Path(r"/home/wags/ctmp/spfy_build_linux32/src/cli/spfy_synth")
TOM_DIR  = REPO_ROOT / "en-US" / "tom"
TOM_VIN  = TOM_DIR / "tom.vin"
TOM_VDB  = TOM_DIR / "tom8.vdb"                 # ALWAYS 8-bit; tom16.vdb = noise
TOM_VCF  = TOM_DIR / "tom.vcf"

# --- Analysis constants ----------------------------------------------------
ANALYSIS_SR    = 16000                          # canonical SR (matches diag_pitch.py)
TARGET_SPEAKER = "Tom"                          # voice-matched to tom8.vdb

# --- Speechify-4 era window ------------------------------------------------
# NWR switched CRS to Speechify 4 in the later years; earlier recordings are
# Speechify 3 / earlier engines and would poison the ground truth. Year is
# parsed from the filename. 2008-2016 = "prime" v4 targets (peak 2012-2016).
ERA_MIN_YEAR = 2008
ERA_MAX_YEAR = 2016

_YEAR_RE = re.compile(r"(?:19|20)\d\d")


def year_of(basename):
    """Extract a 4-digit broadcast year (1990-2020) from a basename, or None.
    Station IDs (KEC61, WXJ42) are 2-3 digits and never match; date suffixes
    like '2015-0825' yield 2015 (the '0825' run doesn't start 19/20)."""
    for y in _YEAR_RE.findall(basename or ""):
        iy = int(y)
        if 1990 <= iy <= 2020:
            return iy
    return None


def in_era(year):
    """True if `year` falls in the Speechify-4 prime window."""
    return year is not None and ERA_MIN_YEAR <= year <= ERA_MAX_YEAR

# --- Phrase-surfacing knobs (Step 2) ---------------------------------------
MIN_CLUSTER_COUNT = 20                          # whole-cue cluster threshold K
TOP_CLUSTERS      = 30                          # auto-mined cue clusters to keep
NGRAM_MIN_N       = 1
NGRAM_MAX_N       = 6

# --- Clip-selection / QC knobs (Step 3) ------------------------------------
SLICE_PAD_MS     = 40                           # guard pad each side before energy-trim
DUR_TOLERANCE    = 0.20                         # keep within +-20% of cluster median dur
KEEP_PER_CLUSTER = 20                           # max curated clips per target
MIN_KEEP_RMS     = 0.005                        # reject near-silent
MAX_KEEP_RMS     = 0.95                         # reject clipped / garbage


def ensure_dirs():
    """Create the gitignored data tree if missing."""
    for d in (DATA_DIR, REFS_DIR, PLOTS_DIR):
        d.mkdir(parents=True, exist_ok=True)


def resolve_audio(state, basename):
    """Return (Path, ext) of the audio file matching an SRT (state, basename),
    or (None, None) if none exists. Probes AUDIO_EXTS in order. Handles the
    srt-only `Nebraska_TEST` folder (no synced match -> None)."""
    folder = SYNCED_ROOT / state
    for ext in AUDIO_EXTS:
        cand = folder / (basename + ext)
        if cand.exists():
            return cand, ext
    return None, None
