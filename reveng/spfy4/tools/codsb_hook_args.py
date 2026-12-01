"""Dump the unit descriptor the voice font hands the synth.

A backtrace from `FUN_100060f0` shows the whole addressing chain lives INSIDE
synth_155mrf22.dll:

    FUN_100060f0 <- +0x5b9c (FUN_10005b60) <- +0x4928 (FUN_10004880)
                 <- +0x4ab8/+0x4b80 <- +0x353a <- +0x2294 (FUN_10002220,
                    vtable slot +0x28) <- vf_tom_full.dll+0x2097

so the voice font makes ONE call in and the synth derives (start, length) from
whatever it was given. That boundary is `FUN_10002220`, and its arguments are
the unit descriptor.

This dumps the raw argument dwords at ENTRY and, for any argument that points
into readable memory, a short hexdump -- because the descriptor is far more
likely to be a pointer to a struct than an immediate.

⚠ Entry only ([[feedback_frida_entry_only]]).
⚠ Nothing here is interpreted for you: the point is to SEE the bytes and find
the 29-bit start value in them, which is a search with a known answer since
`codsb_hook_addr.json` already holds the starts this run will produce.
"""
import argparse
import json
import sys
import time
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

import frida                                                # noqa: E402

DATA = Path(__file__).resolve().parent.parent / "data"
PS32 = r"C:\Windows\SysWOW64\WindowsPowerShell\v1.0\powershell.exe"
SAY = r"/home/wags/ctmp/sapi_say.ps1"

JS = r"""
const RVA = %d;
const NARG = %d;
const NDUMP = %d;
const MAXREC = %d;
const NAME = "%s";
let hooked = false, n = 0;

function tryHook() {
    if (hooked) { return; }
    const m = Process.findModuleByName(NAME);
    if (m === null) { return; }
    hooked = true;
    send({t: "info", msg: "hooking " + NAME + "+0x" + RVA.toString(16)});
    Interceptor.attach(m.base.add(RVA), {
        onEnter(args) {
            if (n >= MAXREC) { return; }
            n++;
            const rec = {t: "args", i: n, a: [], p: {}};
            for (let k = 0; k < NARG; k++) {
                const v = args[k];
                rec.a.push(v.toString());
                try {
                    const b = v.readByteArray(NDUMP);
                    if (b !== null) { rec.p["" + k] = Array.from(new Uint8Array(b)); }
                } catch (e) { /* not readable, fine */ }
            }
            send(rec);
        }
    });
}
tryHook();
const iv = setInterval(function () { tryHook(); if (hooked) { clearInterval(iv); } }, 20);
"""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--rva", type=lambda s: int(s, 0), default=0x2220)
    ap.add_argument("--module", default="synth_155mrf22.dll")
    ap.add_argument("--nargs", type=int, default=6)
    ap.add_argument("--ndump", type=int, default=64)
    ap.add_argument("--max", type=int, default=6)
    ap.add_argument("--voice", default="RealSpeakTom")
    ap.add_argument("--text", default=r"/home/wags/ctmp/rs_ref.txt")
    ap.add_argument("--out", default=r"/home/wags/ctmp/hook_render2.wav")
    ap.add_argument("--wait", type=float, default=45.0)
    a = ap.parse_args()

    recs, info = [], []

    def on_message(msg, _data):
        if msg.get("type") != "send":
            info.append(str(msg))
            return
        p = msg["payload"]
        if p.get("t") == "args":
            recs.append(p)
        else:
            info.append(p.get("msg", str(p)))

    argv = [PS32, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", SAY,
            "-Voice", a.voice, "-TextFile", a.text, "-Out", a.out]
    pid = frida.spawn(argv)
    session = frida.attach(pid)
    script = session.create_script(
        JS % (a.rva, a.nargs, a.ndump, a.max, a.module))
    script.on("message", on_message)
    script.load()
    frida.resume(pid)

    t0 = time.time()
    while time.time() - t0 < a.wait:
        time.sleep(0.25)
        if len(recs) >= a.max and time.time() - t0 > 6:
            break
    for f in (session.detach, lambda: frida.kill(pid)):
        try:
            f()
        except Exception:
            pass

    for m in info[:4]:
        print("  ", m)
    print(f"\ncaptured {len(recs)} call(s) at +0x{a.rva:x}\n")

    known = []
    kp = DATA / "codsb_hook_addr.json"
    if kp.exists():
        known = [p[0] for p in json.loads(kp.read_text())["pairs"]]
    kset = set(known)

    for r in recs:
        print(f"call #{r['i']}: args " + " ".join(r["a"]))
        for k, b in r["p"].items():
            hx = bytes(b)
            print(f"  arg[{k}] -> {hx[:32].hex()}")
            # look for any known start value as a little-endian dword
            for off in range(0, len(hx) - 3):
                v = int.from_bytes(hx[off:off + 4], "little")
                if v in kset:
                    print(f"      *** +0x{off:02x} = {v:,} "
                          f"is a KNOWN start sample")
        print()

    print("=" * 78)
    print("READ")
    print("  A '*** KNOWN start sample' line pins the descriptor field that")
    print("  carries the position. If none appears, the synth derives the start")
    print("  from a unit index plus its own table, and the next step is to")
    print("  hook +0x353a / +0x4880 to see the intermediate.")
    DATA.joinpath("codsb_hook_args.json").write_text(
        json.dumps(recs, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
