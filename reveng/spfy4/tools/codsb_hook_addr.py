"""Log real (start_sample, length_sample) pairs out of the live RealSpeak engine.

`FUN_100060f0` is the synth's internal addressing entry (vtable `DAT_10011a20`
slot +0x34, RVA 0x60f0). Its signature, from the decompile:

    FUN_100060f0(p1, p2, int *start_samples, int *length_samples,
                 p5, int *out_offset, int *out_length)

Both quantities we need are INPUTS, so they are readable at function ENTRY --
which matters because hooking on return has been unstable in this project
([[feedback_frida_entry_only]]). No onLeave is used.

The engine is 32-bit only (ScanSoftTom / RealSpeakTom live under WOW6432Node),
so this spawns the SysWOW64 PowerShell running `/home/wags/ctmp/sapi_say.ps1`.

## What the capture is for

It gives ground truth against which a candidate `useld` encoding can be TESTED
rather than guessed: compute a candidate field over all 420,109 units and ask
what fraction of the observed start values appear in it. A correct layout
returns ~100%; a wrong one returns ~0%, because these are large sparse
integers and coincidental membership is negligible.

⚠ The capture only covers units the engine actually selects for the text given,
so it can identify the ENCODING but can never enumerate the corpus by itself.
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
const NAME = "synth_155mrf22.dll";
let hooked = false;

function tryHook() {
    if (hooked) { return; }
    const m = Process.findModuleByName(NAME);
    if (m === null) { return; }
    hooked = true;
    const addr = m.base.add(RVA);
    send({t: "info", msg: "hooking " + NAME + " base " + m.base + " -> " + addr});
    let nbt = 0;
    Interceptor.attach(addr, {
        onEnter(args) {
            // __cdecl: args[2] = int *start_samples, args[3] = int *length_samples
            try {
                const s = args[2].readS32();
                const l = args[3].readS32();
                send({t: "addr", s: s, l: l});
                // The start/length are NOT stored per-unit in useld (two
                // independent nulls), so they are computed upstream. A few
                // backtraces name the routine that produced them.
                if (nbt < 4) {
                    nbt++;
                    const bt = Thread.backtrace(this.context, Backtracer.FUZZY)
                        .map(function (p) {
                            const m = Process.findModuleByAddress(p);
                            return m ? (m.name + "+0x" +
                                        p.sub(m.base).toString(16)) : ("" + p);
                        });
                    send({t: "bt", frames: bt.slice(0, 14)});
                }
            } catch (e) {
                send({t: "err", msg: "" + e});
            }
        }
    });
}

tryHook();
const iv = setInterval(function () {
    tryHook();
    if (hooked) { clearInterval(iv); }
}, 20);
"""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--rva", type=lambda s: int(s, 0), default=0x60f0)
    ap.add_argument("--voice", default="RealSpeakTom")
    ap.add_argument("--text", default=r"/home/wags/ctmp/rs_ref.txt")
    ap.add_argument("--out", default=r"/home/wags/ctmp/hook_render.wav")
    ap.add_argument("--wait", type=float, default=60.0)
    a = ap.parse_args()

    rows = []
    info = []

    def on_message(msg, _data):
        if msg.get("type") != "send":
            info.append(str(msg))
            return
        p = msg["payload"]
        if p.get("t") == "addr":
            rows.append((p["s"], p["l"]))
        elif p.get("t") == "bt":
            info.append("BT: " + " <- ".join(p["frames"]))
        else:
            info.append(p.get("msg", str(p)))

    argv = [PS32, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", SAY,
            "-Voice", a.voice, "-TextFile", a.text, "-Out", a.out]
    print("spawning 32-bit host:", " ".join(argv[:2]), "...")
    pid = frida.spawn(argv)
    session = frida.attach(pid)
    script = session.create_script(JS % a.rva)
    script.on("message", on_message)
    script.load()
    frida.resume(pid)

    t0 = time.time()
    while time.time() - t0 < a.wait:
        time.sleep(0.25)
        try:
            if not session.is_detached and len(rows) and time.time() - t0 > 8:
                break
        except Exception:
            break
    try:
        session.detach()
    except Exception:
        pass
    try:
        frida.kill(pid)
    except Exception:
        pass

    for m in info[:8]:
        print("  ", m)
    print(f"\ncaptured {len(rows):,} (start, length) pairs")
    if rows:
        s = [r[0] for r in rows]
        l = [r[1] for r in rows]
        print(f"  start : min {min(s):,}  max {max(s):,}  distinct {len(set(s)):,}")
        print(f"  length: min {min(l):,}  max {max(l):,}  "
              f"mean {sum(l)/len(l):.1f} samples "
              f"({1000*sum(l)/len(l)/22050:.1f} ms)")
        print("  first 12:")
        for r in rows[:12]:
            print(f"    start {r[0]:>12,}  length {r[1]:>7,} "
                  f"({1000*r[1]/22050:.1f} ms)")
        p = DATA / "codsb_hook_addr.json"
        p.write_text(json.dumps({"pairs": rows}, indent=1), encoding="utf-8")
        print(f"\nwrote {p}")
    else:
        print("  nothing captured -- check that the voice rendered and that")
        print("  the RVA is right for the loaded build.")
    return 0 if rows else 1


if __name__ == "__main__":
    sys.exit(main())
