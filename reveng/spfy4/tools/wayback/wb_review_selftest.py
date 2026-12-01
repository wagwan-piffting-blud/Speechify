#!/usr/bin/env python3
"""Construct the review GUI headlessly and exercise every action once.

A GUI that only fails when the reviewer is three hours into a session is worse
than no GUI, so this drives each code path -- render, pick, skip, undo, move,
save, audio load -- and closes. It does open a window briefly; that is the
point, since Tk errors only surface on a real widget tree.
"""
import json
import sys
import tkinter as tk
from pathlib import Path
from paths import (REPO, TOOLS, HERE, DATA, SCRATCH, CRS, BUILD,  # noqa: F401
                   SYNTH_EXE, ensure)

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

sys.path.insert(0, str(HERE))
from paths import REVIEW as OUT                     # noqa: E402

# ⚠ NEVER point the selftest at the real decisions file. An earlier version
# did, and a failed run left two fabricated decisions sitting in a reviewer's
# hand-adjudication data -- silent, plausible-looking, and indistinguishable
# from real work. The GUI reads a module-level constant, so it is redirected
# here before the App is constructed.
DEC = OUT / "_selftest_decisions.json"


def main():
    import wb_review as R

    # Redirect BEFORE any App exists, so no code path can reach the real file.
    real = R.DECISIONS
    R.DECISIONS = DEC
    if real == DEC:
        print("refusing to run: selftest path equals the real one",
              file=sys.stderr)
        return 1

    cards = json.loads((OUT / "cards.json").read_text(encoding="utf-8"))
    print(f"{len(cards)} cards")
    print(f"  writing decisions to {DEC.name} (NOT {real.name})")

    backup = DEC.read_text(encoding="utf-8") if DEC.is_file() else None
    if DEC.is_file():
        DEC.unlink()

    root = tk.Tk()
    app = R.App(root, cards)
    errs = []

    def step():
        try:
            print(f"  audio backend: "
                  f"{'pygame OK' if app.player.ok else 'SILENT'}")
            n0 = len(app.dec)
            app.pick(0)
            assert len(app.dec) == n0 + 1, "pick did not record"
            app.skip()
            assert len(app.dec) == n0 + 2, "skip did not record"
            app.move(-1)
            app.undo()
            assert len(app.dec) == n0 + 1, "undo did not remove"
            app.goto_undecided()

            # transport: every control the mouse can reach
            app.toggle_play()
            app.toggle_play()
            app.player.nudge(2)
            app.player.nudge(-2)
            app.player.seek(1.0)
            app.player.volume(0.5)
            app.loopvar.set(True)
            app.set_loop()
            app.loopvar.set(False)
            app.set_loop()
            assert app.player.length >= 0, "no duration probed"
            print(f"  snippet duration probed: {app.player.length:.1f}s")
            # speed: the ffmpeg render must actually shorten the file, or the
            # control silently does nothing
            n1 = app.player.length
            app.set_speed(2.0)
            n2 = app.player.length
            print(f"  speed 1.0x {n1:.1f}s -> 2.0x {n2:.1f}s")
            assert n2 < n1 * 0.75, "2x did not shorten the audio"
            app.bump_speed(-1)
            app.set_speed(1.0)
            assert abs(app.player.length - n1) < 0.5, "did not restore 1x"

            app.source.set("full")
            app.switch_source()
            print(f"  full recording: "
                  f"{'found' if app.current_audio() else 'MISSING'}")
            app.source.set("snippet")
            app.switch_source()
            app.tick()
            app.jump_click(type("E", (), {"x": 5})())
            assert DEC.is_file(), "decisions.json not written"
            d = json.loads(DEC.read_text(encoding="utf-8"))
            assert isinstance(d, dict), "decisions.json malformed"
            k = next(iter(d.values()))
            print(f"  sample decision keys: {sorted(k)}")
            print(f"  cards with >1 pid in the chosen option are NARROWED, "
                  f"not resolved")
        except Exception as e:                       # noqa: BLE001
            errs.append(e)
        finally:
            root.destroy()

    root.after(400, step)
    root.mainloop()

    if DEC.is_file():
        DEC.unlink()
    if backup is not None:
        DEC.write_text(backup, encoding="utf-8")

    if errs:
        print(f"\nFAIL: {errs[0]!r}")
        return 1
    print("\nPASS - render, pick, skip, undo, navigate, autosave all work")
    return 0


if __name__ == "__main__":
    sys.exit(main())
