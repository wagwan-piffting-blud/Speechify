# Wayback corpus tools

Status: historical. No current pipeline runs the `wb_*` tools. `paths.py` is still live: the voice-build tools
`voicebuild/vb_fecap.py`, `vb_spcap.py`, `vb_f0.py` and `vb_fe.py` (and others in `voicebuild/`) put this folder on
`sys.path` and import it. See `../../README.md`.

The DIRECT corpus: audio fetched from NOAA web servers via the Wayback Machine,
paired with verbatim NWS product text recovered from IEM. No ASR ever enters
the synthesis path — Whisper appears here only as a *discriminator*, to decide
which of several candidate issuances a recording speaks.

Every path is derived in `paths.py`. Override with `SPFY4_SCRATCH`,
`SPFY4_CRS`, `SPFY4_BUILD`; run `python paths.py` to see what resolves.

## What must not be deleted

`reveng/spfy4/data/` holds everything that cannot be cheaply regenerated. The
tools are tracked (since `cf79d82b`, 2026-12-01), but `reveng/spfy4/data/` is
gitignored and exists only on the machine that made it, so **git will not bring
any of it back**.

| path | cost to replace |
| --- | --- |
| `data/iem_cache.sqlite` | ~2600 product texts + 1200 listings, re-asked of a free university service |
| `data/wayback_whisper/` | 952 transcripts, ~30 min of GPU |
| `data/wayback_review_decisions.json` | **hand review — a person's listening time, no second copy** |
| `data/wayback_text/`, `data/wayback.sqlite` | the recovered corpus and its pairing labels |

`SCRATCH` (`$SPFY4_SCRATCH`, default `/home/wags/ctmp`) holds only DERIVED things — the
cued snippets and the review cards, ~78 MB that rebuild in minutes from the
above. It is safe to wipe.

## Pipeline

```
wb_valset.py          assemble control sets (forced pairs + decoys)
wb_transcribe.py      faster-whisper over the audio, resumable, ONE GPU worker
wb_fetch_siblings.py  fetch candidate issuance texts from IEM (polite, cached)
mark_pairings.py      label pairing confidence in both corpus DBs
wb_review_build.py    cut cued snippets + build adjudication cards
wb_review.py          the GUI
```

### The GUI

Mouse-driven. Each reading is a clickable row with a **Choose** button, the
differing words highlighted and the shared ones dimmed, so a card is scannable
at a glance rather than readable word by word.

The transport is not decoration: the cue is an estimate and ~18% of cards could
not be located at all, so there is play/pause, restart, ±2 s stepping, a
draggable seek bar with a time readout, **loop** (for chewing on a disputed
couple of seconds) and a **cued snippet / full recording** switch for when the
snippet missed the split. Volume too, for long sessions.

**Speed** is `1×`–`2×` via ffmpeg `atempo`, which preserves pitch — a resampled
speed-up raises the voice and is harder to follow, defeating the point. Variants
are rendered once on demand and cached beside the snippet, and changing speed
keeps your place in the passage rather than jumping to the start.

Keys are accelerators only:

| key | does |
| --- | --- |
| `1`–`9` | choose that reading |
| `space` | play / pause |
| `←` `→` | **seek 2 s** (`shift` 5 s) |
| `[` `]` | slower / faster |
| `ctrl+←` `ctrl+→`, `PgUp` `PgDn` | previous / next card |
| `s` skip · `u` undo | |

⚠ Arrows deliberately seek the AUDIO. They used to page between cards, which is
the wrong instinct to build into a transport-shaped window — reaching for an
arrow while listening should move you within the sound, not silently discard
the card you were judging.

`wb_review_selftest.py` drives every GUI path headlessly, transport included;
run it after touching the GUI. ⚠ It redirects `wb_review.DECISIONS` to a test
file and refuses to run if the two paths are equal — an earlier version wrote
to the real one and left fabricated decisions in it.

## Matchers, and why they are all still here

Three content matchers were built and **all three fail** at separating
successive issuances of the same product. They are kept because each failed
differently and the failures are the result:

| tool | signal | outcome |
| --- | --- | --- |
| `wb_match.py` | ordered numbers | margin ~0.018; siblings reuse their values |
| `wb_match_words.py` | IDF-weighted vocabulary | ~0.014; shared text drowns the diff |
| `wb_match_diff.py` | tokens exclusive to one candidate | 76% of candidates are subsets and cannot be scored at all |

`wb_match_hard.py` is the control that matters: decoys are sibling issuances of
the same PIL, not different products. Anything that only beats the *easy*
control (different products) has not been tested on the real task.

`wb_resolve.py` writes a **proposal**, never the database.

## Rules these tools encode

- **Measure the ceiling before reading a comparison.** `wb_match.py --controls`
  exists so no score is quoted without knowing what a known-good pair scores.
- **A decision means "the broadcast said THIS"**, never "it was issuance #4".
  `wb_review_build.py` collapses candidates by their span, so issuances that
  read identically stay grouped and a pick narrows the set honestly.
- **Find the divergence inside the SPOKEN window.** A transmitter reads only
  its own zone; the first difference between two *products* is often in a
  section that transmitter never broadcasts. `spoken_window()` anchors on the
  transcript's own words.
- **One GPU worker.** More has taken the display driver down.
- **Be polite to IEM.** Free service, Iowa State. Everything reuses the
  on-disk cache, so a URL is fetched once, ever.
