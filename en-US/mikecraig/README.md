# MikeCraig: Speechify Craig, rebuilt from AT&T Mike's recordings

Craig, also called "Rick", was the Speechify 2.0 US English male. NOAA Weather Radio used him until Tom replaced him in 2003, and no copy of him survives. MikeCraig is a **reconstruction**: a Speechify 3.0 voice built from the recordings and labels of AT&T Natural Voices "Mike", the corpus Craig was cut from.

He is a **direct port**. CrysMara's picks and prosody were tuned toward Donna's broadcasts; MikeCraig's are not tuned toward Craig yet, because only about 2.4 minutes of Craig survive (see [How close he is to Craig](#how-close-he-is-to-craig)). He sounds like Mike's recordings, picked by the Speechify 3.0 engine.

---

## Use him

```sh
spfy_synth mikecraig "Mostly cloudy, with a chance of showers." out.wav            # 8 kHz
spfy_synth mikecraig "Mostly cloudy, with a chance of showers." out16.wav --16k    # 16 kHz
```

- **SAPI:** after "Refresh SAPI Voices" he appears as "Speechify - mikecraig", registered as male.
- **Original Speechify 3.0.5:** run `python3 bin/server_ctl.py use mikecraig`, or set `tts.voice.name` to `mikecraig` in `config/SWIttsConfig.xml`. The 2003 engine plays the 8 kHz bank only.
- **Speechify 2 mode** needs a model, `mikecraig.s215`, and he has none: there is too little Craig to train one. With the mode on, `spfy_synth` says so and speaks with the 3.0.5 selector, and the SAPI voices show an error and speak nothing. Leave it off for him.

[../README.md](../README.md) covers spfy, SAPI and the original engine for every voice.

---

## Why Mike's recordings

**Craig's audio replays stretches of Mike's recordings.** On 2026-11-23, every 100 ms of three clean Craig clips was matched against all of Mike's and all of Crystal's recordings (`build_tools/craig_trace.py`). A match counts only when consecutive windows land on consecutive positions in one recording, so the clip plays that recording straight through:

| Clip | Into Mike | Into Crystal |
|---|---|---|
| Craig, `malecwf.wav` (coastal waters forecast) | **79%** of speech, runs up to 350 ms | 1% |
| Craig, `malehwr.wav` (hourly weather roundup) | **75%**, runs up to 550 ms | 0% |
| Craig, `malesvr.wav` (severe thunderstorm warning) | **74%**, runs up to 400 ms | 1% |
| Donna, `MARA.wav` (control) | 6% | **72%**, runs up to 650 ms |
| Tom, `TOM.wav` (control) | 1% | 1% |

The three clips are VIP 2.0 help-file renders at 10 kHz, 66 s in all. `CRAIG.wav` in the golden examples is the same file as `malecwf.wav`. Craig plays mostly from Mike's news-prose sets (`pc1`–`pc7` and `wsj`, about 85% of his traced audio).

Craig is almost absent from the broadcast archive. `corpus.db` tags 137 cues as Craig, mostly by mistake; of the 94 long enough to trace, only `KIH42_TOR+short-term-forecast(CRAIG)_2003.mp3` (14 cues, 77 s) traces into Mike above the off-air noise floor. Off-air audio traces poorly even for real matches, so this is a lower bound.

---

## What is in this folder

| File | Size | What it is |
|---|---|---|
| `mikecraig.vin` | 39.9 MB | 447,808 half-phone units, of which 175,103 have audio. v8 unit layout (30-byte records, like Jill and CrysMara). Holds the prosody trees, preselection lists and join hash. |
| `mikecraig8.vdb` | 70.0 MB | 8 kHz u-law in SpeechWorks' format: 30,595 entries cut from 1,851 of the corpus's 1,880 recordings. Both engines read it. |
| `mikecraig16.vdb` | 183.0 MB | The same entries from Mike's own 16 kHz recordings, in SPZ1 (lossless). Git LFS. spfy only. |
| `mikecraig.vcf` | 53 KB | Cost weights (CrysMara's), `MISSING_JOIN_COST = 1`, name MikeCraig, gender male. |

Neither bank holds generated audio: the 16 kHz bank is Mike's recordings as AT&T stored them, and the 8 kHz bank is resampled from it.

---

## How he was built

All on 2026-11-23. Each step names its script in `build_tools/`, where `rebuild.sh` reproduces every shipped file byte for byte.

1. **Corpus.** 1,880 of Mike's 2,080 AT&T 1.4 recordings, 5.72 h at 16 kHz (`mk_corpus14.py`).
    - A recording is kept when its Whisper transcript is within 0.2 phone distance of it.
    - The `spell` set (spelled-out codes) is dropped: Craig never plays from it. The phone-number set `tel1` stays, because Craig does play from it and weather text is full of digits.
    - Text is a Parakeet TDT 0.6b v2 transcript, run through the Speechify front end for the word and phone sidecars.
2. **Labels.** Mike's own AT&T half-phone labels from `Mike.dat` become TextGrids (`att_dat14.py`, `dat2tg14.py`), so every unit boundary sits where AT&T cut it.
3. **Build.** `spfy_vb_build` with CRS Mara as the template, as for CrysMara, and **trees grown from Mike's own corpus** (`--own-trees`): Craig's prosody model was SpeechWorks', most likely trained on these same recordings. Then `vdb_pcm16.py` writes the 16 kHz PCM bank from the source recordings and the 8 kHz bank from those.
4. **Usage scan.** 46,633 NWS texts are rendered (`mara_usage.py`); 175,103 units are played (39.1%).
5. **Cut to size.** The played units are cut into their own VDB entries (`mara_cut2.py --merge-gap 50`), the join hash is repacked for the kept pairs (`hash_prune.py`), and the 16 kHz bank is written in SPZ.
6. **Verify.** `spfy_vb_verify --expect-clean`: 46 passed, 0 failed. No unit reads past its entry.

**The entry limit.** The first cut had 35,985 entries, and Speechify 3.0.5 rendered nothing with it: it logged "Internal error, invalid feature index ... feature=filename" and returned silence. The 2003 engine reads a unit's entry number as a signed 16-bit value, so it stops at 32,767. spfy reads it unsigned and never noticed. Kept spans less than 50 ms apart in one recording now share an entry, which gives 30,595 entries for 0.04 h more audio. CrysMara (27,510 entries then, 30,094 now) has always been under the limit.

---

## Faithfulness to Speechify 3.0.5

With Speechify 2 mode off, spfy renders MikeCraig byte-identically to the original engine on 220 of 221 audit phrases. The miss is `longtext_sioux_001`, 28 samples long out of 590,964.

On 300 Donna cue texts (`spfy/test/oracle/vendor_tie_ab.py mikecraig --n 300`), 295 match. CrysMara (her 2026-11-23 build) matched 296 of the same 300, so the misses are gaps in spfy's emulation of the engine, not faults in the voice file. Of MikeCraig's five, one is an exact cost tie between two final pauses that the two engines break differently, and three differ by 8 samples (1 ms) partway through the sentence.

---

## How close he is to Craig

For each of the three clean clips, MikeCraig rendered the same text and both were traced into Mike's recordings (`build_tools/craig_agree.py`). MikeCraig plays **11.8%** of the recording time Craig played; against a different clip's text (the control) the figure is 0.7%.

| | Same text | Control |
|---|---|---|
| MikeCraig vs Craig (3 clips) | 11.8% | 0.7% |
| CrysMara vs held-out Donna clips (4) | 23.5% | 10.4% |

The CrysMara row is the same measure for a voice that *was* tuned toward its target (her control runs high because those four clips are similar weather roundups). So MikeCraig shares Craig's recordings and his timbre, but most of his unit picks differ from Speechify 2.0's.

Pitch is consistent with one speaker: Mike's corpus and Craig's clips both have a median of 113 Hz. Craig's range is narrower (p5–p95 86–143 Hz, against 77–180 Hz across Mike's corpus), the flat delivery of NWS products.

---

## Known limits

- **Not tuned toward Craig.** Picks and prosody come from the Speechify 3.0 engine and trees grown on Mike's own reading. There is too little Craig for a Donna-style prosody model or teacher; the clips and the KIH42 broadcast could still supply pins.
- **39% of the units.** Text unlike the usage scan has fewer units to pick from.
- **Transcripts are ASR.** A misheard word in a Parakeet transcript gives that recording slightly wrong word and syllable features. Phone timing is unaffected; it comes from Mike's labels.
- **The 16 kHz bank is spfy-only,** because the 2003 engine cannot read SPZ. At 183 MB it is over GitHub's 100 MB per-file limit, so it is stored in Git LFS like the other 16 kHz banks; a clone made without Git LFS has a small pointer file in its place.
- **No Speechify 2 model.** See [Use him](#use-him).

---

## Rebuilding

See [build_tools/README.md](build_tools/README.md).
