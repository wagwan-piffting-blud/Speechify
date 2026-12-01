"""Did the engine play what the learned 2.1.5 selector chose? Runs spfy_synth_trace with SPFY_S215_MODEL on a text and
compares the units of the final pass (trace "pick" events, last one per phrase and slot, pauses left out) with the
selector's own list (SPFY_S215_DUMP).
  python s215_played.py VOICE_DIR MODEL.s215 "text" [OUT.wav]   (VOICE_DIR holds NAME.vin, NAME8.vdb, NAME.vcf)"""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

B = "/home/wags/ctmp/spfy_build_linux32/src/cli/spfy_synth_trace"


def main():
    vd, model, text = Path(sys.argv[1]), sys.argv[2], sys.argv[3]
    vin = next(vd.glob("*.vin"))
    vdb = next(vd.glob("*8.vdb"))
    vcf = next(vd.glob("*.vcf"))
    with tempfile.TemporaryDirectory() as td:
        dump = Path(td) / "dump.txt"
        wav = sys.argv[4] if len(sys.argv) > 4 else str(Path(td) / "o.wav")
        env = {**{k: v for k, v in os.environ.items() if not k.startswith("SPFY_")}, "SPFY_S215_MODEL": model, "SPFY_S215_DUMP": str(dump)}
        r = subprocess.run([B, "--trace-stream", str(vin), str(vdb), str(vcf), text, wav], capture_output=True, text=True, env=env, timeout=600)
        chosen = [int(ln.split()[1]) for ln in dump.read_text().splitlines()] if dump.exists() else []
    ev = []
    for ln in r.stdout.splitlines():
        if ln.startswith("{"):
            try:
                ev.append(json.loads(ln))
            except json.JSONDecodeError:
                pass
    # every "meta" event starts a pass; the last pass is the one that is heard
    passes, phrase, pauses = [], 0, set()
    for e in ev:
        st, d = e.get("stage"), e.get("data", {})
        if st == "meta":
            passes.append({})
        elif st == "phrase":
            phrase = d.get("idx", 0)
        elif st == "slot" and passes and d.get("phone") in (64, 65):
            pauses.add((len(passes), phrase, d["slot"]))
        elif st == "pick" and passes:
            passes[-1][(phrase, d["slot"])] = d["uid"]
    picks = passes[-1] if passes else {}
    played = [u for _, u in sorted(picks.items())]
    quiet = {(p, s) for k, p, s in pauses if k == len(passes)}
    print(f"passes in the trace: {len(passes)}")
    print(f"selector chose {len(chosen)} half-phones ({sum(u < 0 for u in chosen)} left to the stock search); the final pass has {len(played)} slots")
    body = [u for k, u in sorted(picks.items()) if k not in quiet]
    if len(body) == len(chosen):
        same = sum(a == b for a, b in zip(body, chosen) if b >= 0)
        print(f"played == chosen on {same} of {sum(u >= 0 for u in chosen)} half-phones")
        for i, (a, b) in enumerate(zip(body, chosen)):
            if b >= 0 and a != b:
                print(f"   slot {i}: chose {b}, played {a}")
    else:
        print(f"cannot line them up: {len(body)} non-pause slots played against {len(chosen)} chosen")
        print("   played:", body[:40])
        print("   chosen:", chosen[:40])


if __name__ == "__main__":
    main()
