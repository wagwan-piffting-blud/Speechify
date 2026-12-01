# CrysMara: Speechify Mara, rebuilt from AT&T Crystal's recordings

The real Speechify Mara is lost ([The Hunt for Speechify Mara](https://wagspuzzle.space/mara) tells that story). CrysMara is a **reconstruction**, not a recovery by any means.

She is a genuine Speechify 3.0 voice: the same VIN/VDB/VCF format SpeechWorks shipped, and the 2003 engine loads her. Her recordings come from AT&T Natural Voices "Crystal". Her unit picks and prosody are tuned toward what Mara actually said on NOAA Weather Radio, where she was known as "Donna".

She replaces CRS Mara (`../crsmara/`, 2026-08), which was built from 304 broadcast recordings plus neural renders.

---

## Use her

```sh
spfy_synth crysmara "Mostly cloudy, with a chance of showers." out.wav             # 8 kHz
spfy_synth crysmara "Mostly cloudy, with a chance of showers." out16.wav --16k     # 16 kHz
spfy_synth crysmara "Mostly cloudy, with a chance of showers." plain.wav --no-s2m  # what Speechify 3.0.5 says
```

- **Speechify 2 mode** applies her Mara pins (see [Speechify 2 mode](#speechify-2-mode)). Turn it on with `--s2m`, or create an empty `.s2m-enable` file in this folder to make it the default. That file is gitignored, so a fresh clone starts with the mode off.
- **SAPI:** she appears as "Speechify - crysmara". With Speechify 2 mode on, SAPI plays her 16 kHz bank.
- **Original Speechify 3.0.5:** run `python3 bin/server_ctl.py use crysmara`, or set `tts.voice.name` to `crysmara` in `config/SWIttsConfig.xml`. The 2003 engine plays the 8 kHz bank only, and never applies the pins.

[../README.md](../README.md) covers spfy, SAPI and the original engine for every voice.

---

## Why Crystal's recordings

**Mara's broadcasts were cut from recordings that are also in Crystal's voice bank.** The proof came on 2026-10-01, from the word "cloudy" as Donna said it on air:

1. "clou(d)" came from Crystal recording `wsj1_003.13`, 29.80–30.29 s, taken from "clouds of blue dust".
2. "(d)y" came from Crystal recording `pc4_156`, 11.52–11.81 s, the sentence-final "steady."
3. The two join in the middle of the /d/.

Stock Crystal never says "cloudy" this way. Its preselection lists never offer those units, so its engine cannot pick them. Force the lists to those units and AT&T's engine reproduces Donna's "cloudy", confirmed by ear. The front-end phones match Donna's too (k l aw d iy).

Mara and Crystal are still different products. Each has its own engine, unit cut, labels, prosody model and unit picks, which is why stock Crystal does not sound like Donna. What they share is the source recordings, and CrysMara is built on that overlap. She has Crystal's timbre and Crystal's recordings, picked and timed the way Donna was.

**AT&T Mara came first** (2026-10, the separate ATTTomMara repository). It patched AT&T's own engine and Crystal's data until they picked like Donna. On 12,699 held-out half-phones from Donna's broadcasts, it played the same unit 73.0% of the time. CrysMara carries that work into the Speechify engine, using AT&T Mara as a teacher (step 5 below) and her approved fixes as pins (step 6 below).

---

## What is in this folder

| File | Size | What it is |
|---|---|---|
| `crysmara.vin` | 35.1 MB | 390,524 half-phone units, of which 148,619 have audio. Uses the v8 unit layout (30-byte records, like Jill). Holds the prosody trees, preselection lists and join hash. |
| `crysmara8.vdb` | 59.8 MB | 8 kHz u-law in SpeechWorks' format: 27,510 entries cut from 2,171 of Crystal's recordings. Both engines read it. |
| `crysmara16.vdb` | 152.0 MB | The same entries from Crystal's own 16 kHz recordings, in SPZ (lossless). spfy only. |
| `crysmara.vcf` | 53 KB | Cost weights. `MISSING_JOIN_COST = 1.0` is written in, so no environment variables are needed. |
| `crysmara.s2m` | 18 KB | 147 Speechify 2 mode pins |
| `crysmara.s2x` | 252 B | 2 Speechify 2 mode steers, both for "thunderstorms" |

Tom's `tom16.vdb` gets its band above 4 kHz from a bandwidth-extension model trained on Tom's own voice. Her 16 kHz bank needs nothing like that: it is Crystal's recorded audio all the way up. That is the reason to use `--16k` with her.

Renders are byte-identical before and after: 420 of 420 in spfy, and 60 of 60 against Speechify 3.0.5.

---

## How she was built

The build ran from 2026-11-02 to 2026-11-21. Each step names the script that does it, in `build_tools/`, where `rebuild.sh` reproduces every shipped file byte for byte (see [Rebuilding](#rebuilding)).

1. **Corpus.** 2,365 of Crystal's 16 kHz recordings (`mk_corpus16.py`).
    - A recording is kept when an ASR check puts its phones within 0.2 of its text.
    - Narrow-domain sets are dropped: rhyme tests, digit strings and spelled letters.
    - Each recording is transcribed, then run through the Speechify front end for its word and phone sidecars.
2. **Labels.** Crystal's own AT&T half-phone labels become TextGrids (`dat2tg.py`). Forced alignment is not used, so every unit boundary sits where AT&T cut it.
3. **Build.** `spfy_vb_build` assembles the inventory, with CRS Mara as the template: 390,524 units.
    - `vdb_pcm16.py` then finds every split in its source recording.
    - It writes the 16 kHz PCM bank and the 8 kHz u-law bank from those exact spans.
4. **Prosody from Donna.** The pitch and duration trees (`f0tr`, `durt`) are trained on the training half of Donna's broadcasts. They are copied into the VIN with `vin_transplant.py`. Donna's median pitch is 168 Hz, against 187 Hz for the Crystal corpus.
5. **Preselection taught by AT&T Mara.** The candidate lists are learned from Donna's broadcasts, with AT&T Mara as the teacher (`n6_prsl.py --mode front --teacher … --donna-weight 3`).
    - AT&T Mara was traced on 3,146 texts, which gave 313k unit observations.
6. **Pins.** AT&T Mara's approved unit fixes are mapped from Crystal's AT&T unit ids to CrysMara's uids (`n6_map.py`, `mara_rb_to_s2m.py --fill`).
    - They become `crysmara.s2m`. A second porting pass on 2026-11-12 added 26 rows: AM, PM, "thirty" in times, Chicago, freezing, severe, Wilmington, and "urgent weather message".
    - Two "thunderstorms" fixes approved by ear became `crysmara.s2x` (2026-11-07).
7. **Cut to size** (2026-11-07, re-cut 2026-11-12). The uncut voice was 868 MB, so it is cut to the units it actually plays (`mara_usage.py`, `mara_cut2.py`).
    - A usage scan renders a large text set. Every unit it played is kept, plus every pinned uid, uid 0 and the last uid.
    - That is 148,619 of 390,524 units (38%).
    - The kept spans are physically cut into 27,510 VDB entries, the way SpeechWorks cut its own recordings.
    - The join hash is repacked for the kept pairs (`hash_prune.py`, `spfy_hash_pack`).
    - Cut units keep their uids, but get 1 ms of audio and are left out of every list the engine picks from.
8. **16 kHz in SPZ** (2026-11-14; `mara_cut2.py` writes it alongside the 8 kHz bank). PCM16 would be well over budget, and SPZ is lossless. [build_tools/README.md](build_tools/README.md#spz-the-16-khz-bank) describes the format.
9. **Re-park the cut units** (2026-11-21). Each cut unit's 1 ms moves to the end of its predecessor's entry; the [next section](#faithfulness-to-speechify-305) explains why. The installed VIN was first fixed with a one-off script; `mara_cut2.py` now parks them there itself.
10. **Verify.** `spfy_vb_verify --expect-clean` reports 46 passed, 0 failed.

**Size.** The budget is about 100 MB per file, because the repo keeps every voice file near GitHub's per-file limit. The 152 MB 16 kHz bank is the accepted exception.

**What the cut cost.** On 2,000 held-out sentences, comparing the uncut voice with the cut one:

| Measure | Uncut | Cut |
|---|---|---|
| Pitch-jump flags | 0.43% | 0.43% |
| Energy-jump flags | 0.88% | 0.87% |
| Over-long phones | 0.12% | 0.12% |
| Word-boundary jumps > 3 semitones | 7.4% | 7.2% |
| Sentences with no flag | 47% | 48% |

**Ship bar,** set and met on 2026-11-07:

- On held-out broadcast clips, word-boundary pitch jumps over 3 semitones must stay within Donna's own rate plus 1.5 percentage points. CrysMara: 2.8%. Donna: 4.1%.
- Every approved pick is in place.
- The 15 worst words from the scan have all been reviewed by ear.

---

## Faithfulness to Speechify 3.0.5

With Speechify 2 mode off, spfy renders CrysMara **byte-identically** to the original engine. This holds on 60 of 60 cue texts and on 221 of 221 audit phrases (2026-11-21). On a wider set of 300 cue texts, 296 match (2026-11-23); the four misses are gaps in spfy's emulation of the engine, and MikeCraig shows the same kind.

Getting there took more than Tom or Jill did. Her bank is full of exact cost ties, and the order the engine breaks them in decides the pick. Two decodes of `SWIttsUSel.dll` settled it, and both are now in spfy:

- The DP re-sorts every slot by forward cost, with an unstable shell sort.
- Contiguous units are grouped into WSOLA batches by one specific rule.

The second decode also explained why the original engine dropped audio. The first cut parked every cut unit at entry 0, so a kept unit followed by a cut one looked like the end of its recording. The engine then read that unit's batch past the end of its entry. Sometimes it logged "File end is beyond the speech DB end" and lost the utterance; sometimes it cut the output short without a word. 28,241 kept units were exposed to this. Parking each cut unit inside its predecessor's entry brought that to 0 (VIN sha256 `ebd01db5…`).

With Speechify 2 mode on, the pins change her picks, and the output differs from 3.0.5 by design.

---

## Speechify 2 mode

`crysmara.s2m` holds 147 pins. A pin plays exact units for a word in a given context, for example `ay * emm` for "a" in "a.m.". `crysmara.s2x` holds 2 steers that reshape the candidate pool for "thunderstorms", one phrase-final and one mid-phrase.

She has no phrase-rule table (`.s2r`) and no audio patches (`.apat`) yet; Tom has both. [../README.md](../README.md#speechify-2-mode) has the table formats and switches.

---

## Known limits

- **She is Crystal.** The timbre and every recording are Crystal's. Only the picks and the prosody targets lean toward Donna.
- **38% of the units.** Text unlike anything in the usage scan has fewer units to pick from. The held-out numbers above show no measurable loss, but that sample is not everything.
- **Some AT&T Mara fixes did not carry over** (as of 2026-11-12). Either the units they name are not in the 2,365-recording corpus (county, parkway, windows), or Speechify's front end gives the word a different number of half-phones (DuPage, until). Those words need new picks made on CrysMara herself.
- **The 16 kHz bank is spfy-only,** because the 2003 engine cannot read SPZ.

---

## History

| Date | Voice | What happened |
|---|---|---|
| 2026-03 | AI Mara (`aimara`, retired) | An RVC model trained on Donna's broadcasts, converting Tom's recordings; Jill's from 2026-08-12. Retired. |
| 2026-08 | CRS Mara (`crsmara`) | 304 CRS broadcast recordings plus 9,382 StyleTTS2 renders trained on them. Superseded 2026-10-20. |
| 2026-10-01 | AT&T Mara | The "cloudy" splice shows the broadcasts and Crystal share recordings. AT&T's engine is patched to pick like Donna and ships as a SAPI voice. |
| 2026-11-02 | CrysMara | First native build from Crystal's recordings and labels |
| 2026-11-06 | CrysMara | Donna prosody, plus preselection taught by AT&T Mara, becomes the base |
| 2026-11-07 | CrysMara | Cut to 94.96 MB, loads in Speechify 3.0.5, registered in SAPI |
| 2026-11-12 | CrysMara | Second port of AT&T Mara's fixes (+26 pins) |
| 2026-11-14 | CrysMara | 16 kHz bank in SPZ |
| 2026-11-21 | CrysMara | Byte-identical to Speechify 3.0.5; cut units re-parked |

---

## Rebuilding

See [build_tools/README.md](build_tools/README.md).
