"""Vendor 3.0.5 diagnostics ON/OFF: swap in an SWIttsEngine.dll that may enable ANY diagnostic tag, and list the tags
in config/SWIttsConfig.xml. TEMPORARY by design -- the shipped DLL must be back (`off`, sha256-verified) before a ship.
  python vendor_diag.py on [--tags 4002,6204,...]   stop server, install the diag DLL, add the tags
  python vendor_diag.py off                         stop server, restore the shipped DLL, remove the tags
  python vendor_diag.py status
Then `server_ctl.py use VOICE` and read ~/.wine/drive_c/users/wags/AppData/Local/Temp/SWIttsDiagnosticLog_<voice>_8_wags.txt.

The patch: SWIttsEngine.dll RVA 0x11d97 JNZ -> JMP (75 21 -> eb 21) skips the authorization test (FUN_06b11c70) that
otherwise logs WARNING 6261 "Not authorized to enable a diagnostic tag". Copies live in bin/diagnostics/ (gitignored):
SWIttsEngine.shipped.dll (the committed build) and SWIttsEngine.diagtags.dll (patched; built from the shipped copy if
missing). Default tags (SWIttsUSel):
  4002 gate for 6216               6204 USel utterance dump (Segment `end` times, words, phrases)
  6205 traceback target context    6209 per-slice candidates {uid,cost} after sort_and_prune
  6215 traceback path units        6216 chosen-unit features "Unit: (uid phone lp dur target ...)" """
import hashlib
import shutil
import sys
from pathlib import Path

import pefile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import server_ctl  # noqa: E402

REPO = HERE.parents[2]
DLL = REPO / "bin" / "SWIttsEngine.dll"
STORE = REPO / "bin" / "diagnostics"
SHIPPED = STORE / "SWIttsEngine.shipped.dll"
PATCHED = STORE / "SWIttsEngine.diagtags.dll"
SHIPPED_SHA = "ebc8fce723d0f58d2b6640c30b49f90e570ee885a89dc89e86be812a5e0d4761"
RVA = 0x11d97
MARK = "<!-- vendor_diag -->"
DEFAULT_TAGS = "4002,6204,6205,6209,6215,6216"


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def ensure_store():
    STORE.mkdir(parents=True, exist_ok=True)
    if not SHIPPED.exists():
        if sha(DLL) != SHIPPED_SHA:
            sys.exit(f"{DLL} is not the shipped build ({sha(DLL)}) and no shipped copy is stored; restore it from git")
        shutil.copy2(DLL, SHIPPED)
    if sha(SHIPPED) != SHIPPED_SHA:
        sys.exit(f"{SHIPPED} hash mismatch")
    if not PATCHED.exists():
        off = pefile.PE(str(SHIPPED), fast_load=True).get_offset_from_rva(RVA)
        b = bytearray(SHIPPED.read_bytes())
        if b[off:off + 2] != b"\x75\x21":
            sys.exit(f"unexpected bytes at file offset {off:#x}: {b[off:off + 2].hex()}")
        b[off] = 0xEB
        PATCHED.write_bytes(bytes(b))


def strip_tags(text):
    return "".join(ln for ln in text.splitlines(keepends=True) if MARK not in ln)


def add_tags(text, tags):
    out, done = [], False
    for ln in text.splitlines(keepends=True):
        out.append(ln)
        if not done and 'namedValue name="4000"' in ln:
            ind = ln[:len(ln) - len(ln.lstrip())]
            for t in tags:
                out.append(f'{ind}<namedValue name="{t}"> true </namedValue> {MARK}\n')
            done = True
    if not done:
        sys.exit("no tts.log.diagnostic.tags 4000 entry in the config to anchor on")
    return "".join(out)


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else "status"
    if cmd == "on":
        tags = (sys.argv[sys.argv.index("--tags") + 1] if "--tags" in sys.argv else DEFAULT_TAGS).split(",")
        ensure_store()
        server_ctl.stop(quiet=True)
        shutil.copy2(PATCHED, DLL)
        cfg = server_ctl.CONFIG
        cfg.write_text(add_tags(strip_tags(cfg.read_text(encoding="utf-8")), tags), encoding="utf-8")
        print(f"diagnostics ON: {DLL.name} = patched ({sha(DLL)[:12]}), tags {','.join(tags)}; "
              f"now `server_ctl.py use VOICE`")
    elif cmd == "off":
        ensure_store()
        server_ctl.stop(quiet=True)
        shutil.copy2(SHIPPED, DLL)
        cfg = server_ctl.CONFIG
        cfg.write_text(strip_tags(cfg.read_text(encoding="utf-8")), encoding="utf-8")
        h = sha(DLL)
        print(f"diagnostics OFF: {DLL.name} sha256 {h} {'== shipped' if h == SHIPPED_SHA else '!= SHIPPED (CHECK!)'}")
        if h != SHIPPED_SHA:
            sys.exit(1)
    else:
        h = sha(DLL)
        n = sum(1 for ln in server_ctl.CONFIG.read_text(encoding="utf-8").splitlines() if MARK in ln)
        print(f"{DLL.name}: {'shipped' if h == SHIPPED_SHA else 'PATCHED / other'} ({h[:12]}); "
              f"diag tag lines in config: {n}")


if __name__ == "__main__":
    main()
