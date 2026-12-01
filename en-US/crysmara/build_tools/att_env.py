"""Linux locations for the ATTTomMara modules the Mara build tools still import (att_dat, arch_ear, repo_paths).
ATTTomMara is historical and is not ported; its repo_paths.py reads every location from an ATTTOMMARA_* variable,
so the defaults it would otherwise take (Windows paths) are overridden here. setdefault: a value already in the
environment wins. Imported for its side effect by n6_agree, which every tool here imports first."""
import os

for _k, _v in {
    "ATTTOMMARA_ATT14": "/home/wags/ctmp/att14",
    "ATTTOMMARA_SPFY_BUILD": "/home/wags/ctmp/spfy_build_linux32",
    "ATTTOMMARA_CRS": "/mnt/d/__crs",
    "ATTTOMMARA_WARNGEN": "/mnt/d/laragon/www/eas-tools/warngen/data",
    "ATTTOMMARA_T51": "/home/wags/ctmp/t51",
    "ATTTOMMARA_SPFY2": "/home/wags/ctmp/spfy2",
    "ATTTOMMARA_SPFY2D": "/home/wags/ctmp/spfy2d",
    "ATTTOMMARA_SPFY_BASE": "/home/wags/ctmp/spfy_base_wt",
    "ATTTOMMARA_ASR": "/home/wags/ctmp/asr",
}.items():
    os.environ.setdefault(_k, _v)
