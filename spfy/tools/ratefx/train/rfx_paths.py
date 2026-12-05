"""Where the ratefx training and verification scripts work, and what they read from the repo.
Everything they generate goes under <system temp dir>/ratefx (tempfile.gettempdir())."""
import os
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
RATEFX = HERE.parent
REPO = HERE.parents[3]
WORK = Path(tempfile.gettempdir()) / "ratefx"

SYNTH = os.environ.get("SPFY_SYNTH", "/home/wags/ctmp/spfy_build_linux32/src/cli/spfy_synth")
EXE = str(WORK / "bin" / ("spfy_ratefx.exe" if os.name == "nt" else "spfy_ratefx"))
NY = str(RATEFX / "spfy_rate.ny")
TESTER = REPO / "examples" / "ratefx"


def model_path():
    """The detector a training run left in WORK, else the committed one rfx_model.lsp was generated from."""
    trained = WORK / "detector.pkl"
    return trained if trained.is_file() else HERE / "detector.pkl"
