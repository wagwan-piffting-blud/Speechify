"""Flag the YouTube transcripts' bad spans so they can be hand-corrected.

The off-air YouTube set recovered 129 units sharing exactly ONE uid with our
render of the same audio, against 39% for the NWS files. That is not channel
damage -- whisper mistranscribes noisy off-air badly enough that we synthesize
DIFFERENT WORDS, so the populations cannot intersect. See
reference_unit_recovery_controls.

This re-runs the same model, keeps the decoder statistics the first pass threw
away, and writes a review sheet ordered worst-first.

Signals, in rough order of usefulness:

  compression_ratio  > 2.4  -- the classic repetition-hallucination signature:
                              the text compresses well because it repeats.
  no_speech_prob     > 0.6  -- decoder thinks there is no speech here at all,
                              yet emitted words. Usually pure invention.
  avg_logprob        < -1.0 -- low confidence across the whole segment.
  word probability   < 0.4  -- individual suspect words, listed inline.
  rate outside 1.5-5.0 words/s -- NWR delivery is metronomic; anything far off
                              is a timing or content failure.

Run one file per process (the model stalls when batched over long audio --
see the RESUME's environment note). Uses the faster-whisper venv.

    /home/wags/.venvs/speechify/bin/python yt_transcript_triage.py
"""
import json
import subprocess
import sys
from pathlib import Path

YT = Path(r"/home/wags/ctmp/yt_test")
OUT = Path(r"/home/wags/Documents/Speechify/reveng/spfy4"
           r"/13_yt_transcript_fixes.md")
SELF = Path(__file__).resolve()

CR_BAD, NS_BAD, LP_BAD, WP_BAD = 2.4, 0.6, -1.0, 0.40
RATE_LO, RATE_HI = 1.5, 5.0

# Vocabulary a CRS/NWR bulletin actually uses. A segment full of words from
# outside this set, at low confidence, is usually the decoder drifting into
# ordinary English -- "subscribe", "thanks for watching" and similar are
# YouTube-caption hallucinations that appear verbatim in whisper's training.
NWR_HINT = {
    "weather", "service", "national", "forecast", "warning", "watch",
    "advisory", "statement", "county", "counties", "wind", "winds", "snow",
    "rain", "storm", "storms", "thunderstorm", "thunderstorms", "tornado",
    "temperature", "temperatures", "degrees", "chill", "freeze", "frost",
    "mph", "north", "south", "east", "west", "northwest", "northeast",
    "southwest", "southeast", "tonight", "today", "tomorrow", "morning",
    "afternoon", "evening", "monday", "tuesday", "wednesday", "thursday",
    "friday", "saturday", "sunday", "am", "pm", "hours", "inches", "gusts",
    "cloudy", "sunny", "clear", "partly", "mostly", "chance", "likely",
    "high", "low", "lows", "highs", "minnesota", "paul", "twin", "cities",
    "minneapolis", "radar", "issued", "expires", "effective", "until",
    "percent", "visibility", "mile", "miles", "hazardous", "outlook",
    "conditions", "current", "observed", "pressure", "humidity", "dewpoint",
    "barometric", "rising", "falling", "steady", "sky", "overcast",
}
SUSPECT_PHRASES = [
    "thanks for watching", "thank you for watching", "subscribe",
    "like and subscribe", "see you next time", "music", "applause",
    "www.", "http", ".com", "bye bye", "you you", "transcription",
    "amara.org", "closed caption",
]


def analyse(wav):
    """Re-decode one file, returning per-segment stats. Own process."""
    from faster_whisper import WhisperModel
    m = WhisperModel("base.en", device="cpu", compute_type="int8",
                     cpu_threads=4)
    segs, _ = m.transcribe(str(wav), word_timestamps=True, vad_filter=False,
                           beam_size=1)
    out = []
    for s in segs:
        ws = s.words or []
        out.append({
            "start": s.start, "end": s.end, "text": s.text.strip(),
            "compression_ratio": s.compression_ratio,
            "no_speech_prob": s.no_speech_prob,
            "avg_logprob": s.avg_logprob,
            "words": [{"w": w.word.strip(), "p": w.probability} for w in ws],
        })
    print(json.dumps(out))


def flags_for(seg):
    """Segment-level flags. Deliberately CONSERVATIVE.

    The first version also flagged "no weather vocabulary in a long segment"
    and bare `no_speech_prob`, and both fired hard on text that is perfectly
    correct -- "Seek shelter now inside a sturdy structure and stay away from
    windows" is verbatim NWS boilerplate and got flagged three times. A review
    sheet whose entries are mostly right is worse than no sheet, because it
    trains you to skim. Only signals that survived a spot-check are kept:
    repetition, non-bulletin phrases, and a segment being MOSTLY low-
    confidence. Individual bad words are reported word-by-word instead.
    """
    f = []
    if seg["compression_ratio"] > CR_BAD:
        f.append(f"REPETITION (compression {seg['compression_ratio']:.2f})")
    low = [w["w"] for w in seg["words"] if w["p"] < WP_BAD]
    if seg["words"] and len(low) >= max(3, (2 * len(seg["words"])) // 3):
        f.append(f"MOSTLY UNCERTAIN — {len(low)} of {len(seg['words'])} "
                 f"words below {WP_BAD:.2f}")
    t = seg["text"].lower()
    for ph in SUSPECT_PHRASES:
        if ph in t:
            f.append(f"NON-BULLETIN PHRASE ({ph!r}) — almost certainly "
                     f"hallucinated")
            break
    return f, low


def main():
    if len(sys.argv) == 3 and sys.argv[1] == "--one":
        analyse(Path(sys.argv[2]))
        return 0

    wavs = sorted(p for p in YT.glob("*.wav")
                  if not p.stem.startswith("Direct_"))
    lines = ["# YouTube transcript fixes — review sheet", "",
             "Generated by `tools/yt_transcript_triage.py`. Worst files first;",
             "inside a file, worst segments first.", "",
             "**Why this matters.** The YouTube set recovered 129 units",
             "sharing exactly ONE uid with our render of the same audio,",
             "against 39% for the NWS files. The transcripts, not the",
             "channel, are the blocker: wrong text means we synthesize",
             "different words, so nothing can match. Fixing these unlocks",
             "`unit_pairs.py --yt`, and sample size is the bottleneck for",
             "everything in RESUME §3b.", "",
             "Timestamps are seconds into the `.wav` in `/home/wags/ctmp/yt_test`.",
             "Edit the matching `.words.json` (fields: `word`, `start`,",
             "`end`) — keep the timings, fix the words. Deleting a bad span",
             "entirely is fine and is usually better than guessing.", ""]

    report = []
    for w in wavs:
        cache = w.with_suffix(".segs.json")
        if cache.exists():
            segs = json.loads(cache.read_text(encoding="utf-8"))
            print(f"cached  {w.name}", flush=True)
        else:
            print(f"decoding {w.name} ...", flush=True)
            r = subprocess.run([sys.executable, str(SELF), "--one", str(w)],
                               capture_output=True, text=True, check=False,
                               timeout=1800)
            if r.returncode != 0 or not r.stdout.strip():
                report.append((0.0, w.name, None, 0,
                               r.stderr.strip()[:300]))
                continue
            segs = json.loads(r.stdout.strip().splitlines()[-1])
            cache.write_text(json.dumps(segs), encoding="utf-8")
        bad = [(s, *flags_for(s)) for s in segs]
        bad = [b for b in bad if b[1]]
        words = [(wd["p"], wd["w"], s) for s in segs for wd in s["words"]
                 if wd["p"] < WP_BAD]
        words.sort(key=lambda t: t[0])
        report.append((len(words) / max(1, sum(len(s["words"]) for s in segs)),
                       w.name, bad, len(segs), words))

    report.sort(key=lambda t: -t[0])
    for score, name, bad, nseg, words in report:
        if bad is None:
            lines += [f"## {name}", "", f"- DECODE FAILED: {words}", ""]
            continue
        lines += [f"## {name}", "",
                  f"{score:.0%} of words below {WP_BAD:.2f} confidence; "
                  f"{len(bad)} of {nseg} segments flagged outright.", ""]
        if bad:
            lines += ["### Segments to re-listen to in full", ""]
            for s, f, _low in bad:
                lines.append(f"- **{s['start']:.1f}s – {s['end']:.1f}s** — "
                             f"{'; '.join(f)}")
                lines.append(f"  > {s['text']}")
            lines.append("")
        if words:
            lines += ["### Individual suspect words, least confident first",
                      "",
                      "Mostly misheard proper nouns — county and town names.",
                      "Those are what make our render diverge, since a wrong",
                      "name is a wrong phone sequence.", "",
                      "| p | word | at | in context |",
                      "| - | ---- | -- | ---------- |"]
            seen = set()
            for p, wd, s in words[:40]:
                k = (wd.lower(), round(s["start"], 1))
                if k in seen:
                    continue
                seen.add(k)
                ctx = s["text"]
                if len(ctx) > 90:
                    ctx = ctx[:87] + "…"
                lines.append(f"| {p:.2f} | `{wd}` | {s['start']:.1f}s | "
                             f"{ctx} |")
            if len(words) > 40:
                lines.append(f"\n…and {len(words) - 40} more below "
                             f"{WP_BAD:.2f}.")
            lines.append("")

    lines += ["## After editing", "",
              "```",
              "/home/wags/.venvs/speechify/bin/python "
              "reveng/spfy4/tools/unit_pairs.py --yt --selfctl",
              "/home/wags/.venvs/speechify/bin/python "
              "reveng/spfy4/tools/unit_strat.py",
              "```", "",
              "The check that it worked is the shared-UID line: `yt-offair`",
              "should move off 1 UID toward the ~39% the NWS set reaches.",
              "Below roughly 20% the transcripts are still wrong; there is",
              "no point running the statistics until it clears that.", ""]
    OUT.write_text("\n".join(lines), encoding="utf-8")
    print(f"\nwrote {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
