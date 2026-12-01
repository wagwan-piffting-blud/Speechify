#!/usr/bin/env python3
"""Force the DP's hand and LISTEN, before changing a single byte of the voice.

⭐ THE CHEAPEST EXPERIMENT IN THIS PROJECT. `SPFY_UID_OVERRIDE` substitutes the
chosen unit for a (phrase, slot) after the Viterbi and re-derives the audio, so
a pick can be replaced and heard in one render -- no rebuild, no compaction, no
harness. Ask "would the other unit have sounded better" and get an answer in
seconds instead of an hour.

⚠ It changes AUDIO ONLY. Nothing about the voice changes, so an audition is not
a fix: once the ear picks a winner, the pick has to be made to happen by DATA
(a hash entry, a dropped unit) and the blast radius measured with
`vb_selcompact.py --verify`. Auditioning is step one of three.

Three ways to say what to force, all (phrase:slot):

    --set 0:85=77013                  one slot
    --run 0:85=77013:5                slots 85..89 <- uids 77013..77017
    --continue 0:85:5                 ⭐ slots 85..89 <- (pick at 84)+1..+5,
                                      i.e. "do not leave the recording". This is
                                      the one seam work wants: a seam exists
                                      because the DP left a run, and this is
                                      what staying would have sounded like

    py vb_audition.py --voice donnaf0u \\
        --text "Winds north northwest at 15 to 25 mph with gusts to 40." \\
        --continue 0:85:5 --label stay_in_A

Writes base.wav, <label>.wav, <label>_ab.wav (base then variant, 600 ms apart)
and index.txt into --out.
"""
import argparse
import json
import os
import subprocess
import sys
import tempfile
import wave

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, HERE)

from paths import DATA, SCRATCH, SYNTH_EXE   # noqa: E402
import vb_listen as L                        # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass


def vdir(v):
    if v not in L.VOICES:
        L.VOICES = L.discover()
    return L.VOICES[v]


def render(voice, text, wav, override=None):
    """-> {(phrase, slot): uid} actually emitted."""
    d = vdir(voice)
    fd, ud = tempfile.mkstemp(suffix=".ndjson")
    os.close(fd)
    env = {k: v for k, v in os.environ.items() if not k.startswith("SPFY_")}
    env["SPFY_UID_DUMP"] = ud
    if override:
        env["SPFY_UID_OVERRIDE"] = override
    pr = subprocess.run(
        [str(SYNTH_EXE), str(d / f"{voice}.vin"), str(d / f"{voice}8.vdb"),
         str(d / f"{voice}.vcf"), text, str(wav)],
        capture_output=True, env=env, timeout=1800)
    picks = {}
    with open(ud, encoding="utf-8", errors="replace") as f:
        for line in f:
            if '"t":"pick"' not in line:
                continue
            j = json.loads(line)
            picks[(j["phrase"], j["slot"])] = int(j["uid"])
    os.unlink(ud)
    if not os.path.isfile(wav) or os.path.getsize(wav) < 64:
        tail = pr.stderr.decode("utf-8", "replace").strip().splitlines()[-2:]
        raise SystemExit(f"{voice}: no audio -- " + " | ".join(tail))
    return picks


def parse_specs(a, base):
    """-> [(label, {(phrase, slot): uid})]"""
    out = []
    for s in (a.set or []):
        lhs, _, uid = s.partition("=")
        ph, _, sl = lhs.partition(":")
        out.append((f"set_{ph}_{sl}_{uid}",
                    {(int(ph), int(sl)): int(uid)}))
    for s in (a.run or []):
        lhs, _, rhs = s.partition("=")
        ph, _, sl = lhs.partition(":")
        uid, _, k = rhs.partition(":")
        k = int(k or 1)
        m = {(int(ph), int(sl) + i): int(uid) + i for i in range(k)}
        out.append((f"run_{ph}_{sl}_{uid}x{k}", m))
    for s in (a.cont or []):
        ph, sl, k = (s.split(":") + ["1"])[:3]
        ph, sl, k = int(ph), int(sl), int(k)
        prev = base.get((ph, sl - 1))
        if prev is None:
            raise SystemExit(f"--continue {s}: no pick at slot {sl-1}")
        m = {(ph, sl + i): prev + 1 + i for i in range(k)}
        out.append((f"cont_{ph}_{sl}x{k}_from{prev}", m))
    if a.label and len(out) == 1:
        out = [(a.label, out[0][1])]
    return out


def cat(paths, out, gap_ms=600):
    with wave.open(str(paths[0]), "rb") as w:
        params = w.getparams()
        blob = w.readframes(w.getnframes())
    sil = b"\x00" * (gap_ms * params.framerate // 1000 * params.sampwidth)
    for p in paths[1:]:
        with wave.open(str(p), "rb") as w:
            blob += sil + w.readframes(w.getnframes())
    with wave.open(str(out), "wb") as w:
        w.setparams(params)
        w.writeframes(blob)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--voice", default="donnaf0u")
    ap.add_argument("--text", default=None)
    ap.add_argument("--line", type=int, default=None)
    ap.add_argument("--probe", default=str(DATA / "vb_eared_probe.txt"))
    ap.add_argument("--set", action="append", default=None,
                    help="PHRASE:SLOT=UID")
    ap.add_argument("--run", action="append", default=None,
                    help="PHRASE:SLOT=UID:N -- N slots from N consecutive uids")
    ap.add_argument("--continue", dest="cont", action="append", default=None,
                    help="PHRASE:SLOT:N -- stay in the previous unit's run")
    ap.add_argument("--label", default=None)
    ap.add_argument("--out", default=None)
    a = ap.parse_args()

    text = a.text
    if text is None:
        lines = [x.strip() for x in open(a.probe, encoding="utf-8") if x.strip()]
        text = lines[(a.line or 1) - 1]
    out = a.out or str(SCRATCH / f"audition_{a.voice}")
    os.makedirs(out, exist_ok=True)
    print(f"{a.voice}: {text!r}\n-> {out}\n")

    base_wav = os.path.join(out, "base.wav")
    base = render(a.voice, text, base_wav)
    print(f"  base: {len(base)} slots")

    specs = parse_specs(a, base)
    if not specs:
        raise SystemExit("pass --set / --run / --continue")

    lines_out = [f"voice {a.voice}", f"text  {text}", ""]
    for label, m in specs:
        ovr = os.path.join(out, f"{label}.override.ndjson")
        with open(ovr, "w", encoding="utf-8") as f:
            for (ph, sl), uid in sorted(m.items()):
                f.write('{"t":"pick","phrase":%d,"slot":%d,"uid":%d}\n'
                        % (ph, sl, uid))
        wav = os.path.join(out, f"{label}.wav")
        got = render(a.voice, text, wav, ovr)
        # ⚠ THE OVERRIDE IS APPLIED AFTER THE DP, so the dump reports what the
        # DP chose, not the substitution -- confirm from the file, not the run.
        changed = sum(1 for k, u in m.items() if base.get(k) != u)
        cat([base_wav, wav], os.path.join(out, f"{label}_ab.wav"))
        was = ", ".join(f"{k[1]}:{base.get(k)}->{u}"
                        for k, u in sorted(m.items()))
        print(f"  {label:<28s} {changed} of {len(m)} slots differ from base"
              f"   {was}")
        lines_out.append(f"{label}: {was}")
    with open(os.path.join(out, "index.txt"), "w", encoding="utf-8") as f:
        f.write("\n".join(lines_out) + "\n")
    print(f"\n  play <label>_ab.wav -- base first, then the forced pick.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
