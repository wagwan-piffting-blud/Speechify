# CrysMara: Speechify Mara, rebuilt from AT&T Crystal's recordings

The real Speechify Mara is lost ([The Hunt for Speechify Mara](https://wagspuzzle.space/mara) tells that story). CrysMara is a **reconstruction**, not a recovery by any means.

She is a genuine Speechify 3.0 voice: the same VIN/VDB/VCF format SpeechWorks shipped, and the 2003 engine loads her. Her recordings come from AT&T Natural Voices "Crystal". Her unit picks and prosody are tuned toward what Mara actually said on NOAA Weather Radio, where she was known as "Donna", and she has a Speechify 2 model trained on Donna's broadcasts.

She replaces CRS Mara (`../crsmara/`, 2026-08), which was built from 304 broadcast recordings plus neural renders.

---

## Use her

```sh
spfy_synth crysmara "Mostly cloudy, with a chance of showers." out.wav --s2m            # Speechify 2 mode, 8 kHz
spfy_synth crysmara "Mostly cloudy, with a chance of showers." out16.wav --s2m --16k    # the same, 16 kHz
spfy_synth crysmara "Mostly cloudy, with a chance of showers." plain.wav --no-s2m       # stock 3.0.5 selection
```

- **Speechify 2 mode** runs her model, `crysmara.s215`, in place of the 3.0.5 selector, with her phrase rules (`crysmara.s2r`) applied to the text first. It is off by default in a fresh clone or a release install: create an empty `.s2m-enable` file in this folder to make it the default. That file is gitignored and not in the release zip.
- **SAPI:** she appears as "Speechify - crysmara". With Speechify 2 mode on, SAPI plays her 16 kHz bank.
- **Original Speechify 3.0.5:** run `python3 bin/server_ctl.py use crysmara`, or set `tts.voice.name` to `crysmara` in `config/SWIttsConfig.xml`. The 2003 engine plays the 8 kHz bank only, and has no Speechify 2 mode.

[../README.md](../README.md) covers spfy, SAPI and the original engine for every voice, and [SPFY_README.md](../../SPFY_README.md#speechify-2-mode) describes Speechify 2 mode.

---

## Why Crystal's recordings

**Mara's broadcasts were cut from recordings that are also in Crystal's voice bank.** The proof came on 2026-10-01, from the word "cloudy" as Donna said it on air:

1. "clou(d)" came from Crystal recording `wsj1_003.13`, 29.80–30.29 s, taken from "clouds of blue dust".
2. "(d)y" came from Crystal recording `pc4_156`, 11.52–11.81 s, the sentence-final "steady."
3. The two join in the middle of the /d/.

Stock Crystal never says "cloudy" this way. Its preselection lists never offer those units, so its engine cannot pick them. Force the lists to those units and AT&T's engine reproduces Donna's "cloudy", confirmed by ear. The front-end phones match Donna's too (k l aw d iy).

Mara and Crystal are still different products. Each has its own engine, unit cut, labels, prosody model and unit picks, which is why stock Crystal does not sound like Donna. What they share is the source recordings, and CrysMara is built on that overlap. She has Crystal's timbre and Crystal's recordings, picked and timed the way Donna was.

**AT&T Mara came first** (2026-10, the separate ATTTomMara repository). It patched AT&T's own engine and Crystal's data until they picked like Donna. On 12,699 held-out half-phones from Donna's broadcasts, it played the same unit 73.0% of the time. CrysMara carries that work into the Speechify engine, using AT&T Mara as a teacher for her preselection lists and her approved fixes as pins.

---

## What is in this folder

| File | Size | What it is |
|---|---|---|
| `crysmara.vin` | 36.4 MB | 390,524 half-phone units, of which 163,806 have audio. v8 unit layout (30-byte records, like Jill). Holds the prosody trees, preselection lists and join hash. |
| `crysmara8.vdb` | 66.8 MB | 8 kHz u-law in SpeechWorks' format: 30,094 entries cut from 2,303 of Crystal's recordings. Both engines read it. |
| `crysmara16.vdb` | 111.3 MB | The same entries from Crystal's own 16 kHz recordings, in SPZ2 at qstep 12: near-lossless, every sample within ±6 of the recording. Git LFS. spfy only. |
| `crysmara.vcf` | 53 KB | Cost weights, `MISSING_JOIN_COST = 1` (so no environment variables are needed), name CrysMara, gender female. |
| `crysmara.s215` | 344.9 MB | Speechify 2 model for these 390,524 units, Git LFS. The 2026-12-05 model. |
| `crysmara.s2r` | 4 KB | 94 phrase rules, applied to the text while the model speaks; the same rules as TomNOAA's `tomnoaa.s2r`. |
| `crysmara.s2m` | 18 KB | Retired: 147 pin rows from AT&T Mara's approved fixes. The engine does not read it; `build_tools/rebuild.sh` and the model build (`reveng/s215/s215_smooth5_mtcuf.py`) do. |
| `crysmara.s2x` | 252 B | Retired: 2 steer rows for "thunderstorms". Read by `build_tools/rebuild.sh` only. |

Tom's `tom16.vdb` gets its band above 4 kHz from a bandwidth-extension model. Her 16 kHz bank needs nothing like that: it is Crystal's recorded audio all the way up, quantized only by the SPZ2 step. That is the reason to use `--16k` with her.

---

## How she was built

The shipped files are a base build plus two later changes.

1. **The 2026-11-23 base build** (`build_tools/`, run by `rebuild.sh`; [build_tools/README.md](build_tools/README.md) has every step and the reasons for it).
    - 2,365 of Crystal's 16 kHz recordings, labelled with Crystal's own AT&T half-phone labels, built by `spfy_vb_build` with CRS Mara as the template: 390,524 units.
    - Pitch and duration trees grown on Donna's broadcasts. Preselection lists taught by AT&T Mara and Donna (`n6_prsl.py`).
    - The release candidate was cut to the 148,619 units a usage scan played (`mara_cut2.py`, `hash_prune.py`), into 27,510 entries, with a lossless SPZ1 16 kHz bank.
    - `rebuild.sh` reproduces this build byte for byte. It does not reproduce the shipped files.
2. **The 2026-12-01 re-cut.** The same release candidate, cut again to 163,800 units in 30,094 entries, with the 16 kHz bank in SPZ2 at qstep 12 (the format `mara_cut2.py --spz-qstep 12` writes). The units kept are exactly the `keep` set of `donna_v8_cut`, the cut of the Speechify 2 model `donna_v8` (`reveng/s215/donna_v8.sh`). The script that wrote the cut voice files is not in the repository.
3. **The 2026-12-04 patch.** `reveng/s215/restore_crysmara_for_vdb.py` put back the pre-pausal "for" of Crystal recording `vpq1_060.0` (units 324182–324187), which the cut had dropped. It lengthens one entry, `crys_vpq1_060.0~c001`, in both banks and leaves the other 30,093 untouched: 163,806 units with audio.
4. **The model.** All in `reveng/s215/`: `donna_v8.sh` builds the base model (`donna_v8`), `s215_additive.py` the next stage (`donna_v8_add1`), `s215_bulk_build.py` and `s215_vin_unprune_and_kd.py` work from `donna_v8_add1_cut`, and `s215_smooth5_mtcuf.py` wrote the shipped `crysmara.s215` (`donna_v8_smooth5_cut`, 2026-12-05). These scripts read their inputs from outside the repository.
5. **The phrase rules** (2026-12-02) are TomNOAA's 94, which started from `en-US/tom/build_tools/make_s2r.py`.

`spfy_vb_verify --expect-clean` passed (46 checks) on the base build, and `restore_crysmara_for_vdb.py` runs it again, with `vdb_overrun.py`, after its patch.

---

## Faithfulness to Speechify 3.0.5

With Speechify 2 mode off, spfy rendered the **2026-11-21 build** byte-identically to the original engine: 60 of 60 cue texts and 221 of 221 audit phrases. On a wider set of 300 cue texts, 296 matched (2026-11-23); the four misses are gaps in spfy's emulation of the engine, and MikeCraig shows the same kind. The shipped files have not been measured since the 2026-12-01 re-cut.

Getting there took more than Tom or Jill did. Her bank is full of exact cost ties, and the order the engine breaks them in decides the pick. Two decodes of `SWIttsUSel.dll` settled it, and both are now in spfy:

- The DP re-sorts every slot by forward cost, with an unstable shell sort.
- Contiguous units are grouped into WSOLA batches by one specific rule.

The second decode also explained why the original engine dropped audio on the first cut. That cut parked every cut unit at entry 0, so a kept unit followed by a cut one looked like the end of its recording, and the engine read that unit's batch past the end of its entry: sometimes it logged "File end is beyond the speech DB end" and lost the utterance, sometimes it cut the output short without a word. Since 2026-11-21 each cut unit is parked inside its predecessor's entry instead (`mara_cut2.py`), which removes the overrun; the 2026-12-04 patch keeps that rule.

With Speechify 2 mode on, the model makes her picks, and the output differs from 3.0.5 by design.

---

## Known limits

- **She is Crystal.** The timbre and every recording are Crystal's. Only the picks and the prosody targets lean toward Donna.
- **42% of the units.** Text unlike anything the cut was measured on has fewer units to pick from.
- **Some of AT&T Mara's fixes could not be ported** (2026-11-12). Either the units they name are not in the 2,365-recording corpus (county, parkway, windows), or Speechify's front end gives the word a different number of half-phones (DuPage, until).
- **The 16 kHz bank is spfy-only,** because the 2003 engine cannot read SPZ, and SPZ2 at qstep 12 is not bit-exact.
- **The release lags this folder.** The 2026-12-01 release has the re-cut without the 2026-12-04 patch, an earlier model and no `crysmara.s2r`.
- **The model and the 16 kHz bank are Git LFS files.** A clone made without Git LFS has small pointer files in their place; Speechify 2 mode then falls back to the 3.0.5 selector with a note (SAPI speaks nothing).

---

## History

AI Mara (2026-03) converted Tom's recordings toward Donna with an RVC model; CRS Mara (2026-08) was built from 304 CRS broadcast recordings plus 9,382 StyleTTS2 renders and was superseded on 2026-10-20. On 2026-10-01 the "cloudy" splice showed that the broadcasts and Crystal share recordings, and AT&T Mara followed. CrysMara's first native build is from 2026-11-02; Donna prosody and AT&T Mara's preselection came on 2026-11-06, the first cut (94.96 MB) on 2026-11-07, the SPZ 16 kHz bank on 2026-11-14 and byte parity with Speechify 3.0.5 on 2026-11-21. She was committed and released on 2026-12-01 with the re-cut and her first Speechify 2 model, patched on 2026-12-04 and given a new model on 2026-12-05.
