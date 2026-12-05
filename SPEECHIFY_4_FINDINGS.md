# Speechify 4 Findings

## **IMPORTANT NOTE: This document is now obsolete and has been replaced by the [Speechify 2 Findings](SPEECHIFY_2_FINDINGS.md) document. Please refer to that document for the most up-to-date information on Speechify 2 and its features, and note that "Speechify 4" is not a real thing, and never was. The information in this document is provided for historical context only.**

## Status of Speechify 4 mode in spfy

Speechify 4 mode is **deprecated**. It is still compiled into spfy and still works, so old scripts keep running, but it is no longer developed, and the premise it was built on (that NOAA Weather Radio used an unreleased "Speechify 4") turned out to be wrong. For the engine NWR actually used, see Speechify 2 mode in [SPFY_README.md](SPFY_README.md#speechify-2-mode).

## So what does Speechify 4 Mode actually DO?

Speechify 3.0.5 never changes pitch: the F0 you hear is whatever the selected units already had. Speechify 4 mode adds a stage 3.0.5 does not have. After unit selection, it builds a target F0 contour from the front end's accent marks and moves each unit's pitch onto it with LP-PSOLA, using pitch marks measured from the voice's own audio (`<voice>8.pmindex` / `<voice>8.pmdata`, shipped for Tom and TomNOAA).

The mode is a set of environment defaults, the `SPFY4_*` defines near the top of [spfy_synth.c](spfy/src/cli/spfy_synth.c) (any variable you set yourself wins):

```c
#define SPFY4_STAGE          "1"
#define SPFY4_ABSOLUTE       "0"
#define SPFY4_DECL_ST        "0"
#define SPFY4_DECL_RATE_ST_S "0"
#define SPFY4_DECL_MAX_ST    "4"
#define SPFY4_FALL_ST        "0"
#define SPFY4_MAX_ST         "12"
#define SPFY4_ZEROMEAN       "1.0"
#define SPFY4_F0_FLOOR_HZ    "95"
#define SPFY4_F0_KNEE_ST     "1.0"
#define SPFY4_RATE           "1.0"
#define SPFY4_PSOLA_SMOOTH   "1"
#define SPFY4_ALIGN_MS       "0"
#define SPFY4_DOWNSTEP_FLOOR "1.0"
#define SPFY4_PSOLA_METHOD   "lp"
```

That's a set of C code parameters that dictate what the engine will do with ANY passed text, and it's... pretty good, in my own personal opinion. But don't let me tell you, judge for yourself:

![Raw NOAA Weather Radio audio](https://github.com/user-attachments/assets/ca7faf1c-ef4a-4d1c-8858-5eb7d405a044)

![spfy in Speechify 4 mode](https://github.com/user-attachments/assets/c75edd48-5176-4303-a414-35c065ff7587)

The exact text synthesized was `\!s4m \![ToBI:H*]This is a radar indicated threat.`. The `\![ToBI:H*]` tag puts a high pitch accent on the first word, which the front end does not do on its own here. `\![ToBI:L*]` gives a low accent and `\![ToBI:0]` suppresses the front end's accent; every accent the tag accepts is listed in [SPFY_README.md](SPFY_README.md#the-tobi-accents). Omit the tag to keep the front end's intonation.

## Switching it on

- Command line: `spfy_synth --s4 ...` or `-4`, or `SPFY_4_MODE=1` in the environment, for the whole run. `--no-s4` forces it off.
- In the text, for SAPI programs like Balabolka that can only pass text: put `\!s4m` (or `\s4m`) at the **very start** of the utterance. It applies to that one utterance only. An `\!s4m` anywhere else is left alone and read out loud, so a misplaced tag is obvious.

## How the stage works, and what was measured

- **The contour redistributes pitch rather than imposing a shape.** The mode used to add a -6 st declination and a 2.57 st phrase-final fall. Both are off now: the selected units already carry their own declination and fall, so the contour was adding a second one. `SPFY_PROSODY_DECL_RATE_ST_S` (semitones per second) and `SPFY_PROSODY_FALL_ST=2.57` bring them back. Measured on three phrases, Tom's own units fall 0.61 to 0.89 st/s with a 0.77 to 1.05 st final drop; the old setting forced 1.44 to 3.54 st/s.
- **LP-PSOLA, not plain TD-PSOLA** (`SPFY_PSOLA_METHOD=lp`). Raising pitch with TD-PSOLA duplicates grains and packs their formant rings together, which listeners heard as "straining to hit the notes". LP-PSOLA moves only the LP residual and rebuilds the formants afterwards. Measured: 0 fallbacks in 94 units, +9.8% synthesis time. `td` restores TD-PSOLA.
- **Sub-sample grain placement** (`SPFY_PSOLA_SMOOTH=1`). Rounding each grain to a whole sample made about ±0.25 semitone of jitter at Tom's pitch; placing grains at their exact fractional position removes it, at about 11% more synthesis time and -0.6 to -1.2 dB between 3.8 and 4.0 kHz. Nobody could hear the difference.
- **Prosodic position is a target.** "the" in `The National Weather Service.` and `m The National Weather Service.` differs because the CART's word-in-phrase feature (`sp[3]`) moves, not because of the front end. `SPFY_SP_OVERRIDE` sets those targets directly.

None of this touches the 3.0.5 path: with the mode off, output stays byte-identical to the original engine, and with a zeroed contour the stage is bit-identical to the stage being off.

## Credits

First and foremost, I must thank two individuals by name: [LafayetteAreaWX](https://www.youtube.com/@LafayetteAreaWX8075/posts) and [JayCLTWXEAS](https://www.youtube.com/@jayCLTeeee). Both of these individuals have been instrumental in making Speechify 4 mode happen in the first place. Lafayette for being able to contribute a _ton_ of direct synthesis from NOAA Weather Radio's archived webpages on Internet Archive (on such short notice too!), and Jay for managing the [CRS Archive](https://drive.google.com/drive/folders/1ADyB0wB8_RL4XS_OQOT6Hdo4fdEA3bc4), a dedicated hub for CRS-era NOAA Weather Radio audio direct from the transmitters. Without their direct contributions, this project would not have been possible.

Secondly, to the overall community that has kept the dream alive for so long. I thank you from the bottom of my heart. Lost media is a fascinating topic in its own right, and after stumbling across Speechify 3 in a VM of all things (which, for many years, was the ONLY way to access Speechify Tom, and was nowhere near accessible to Blind individuals), I decided to take it upon myself to dig into what NWR actually ran. I hope you enjoy the results as much as I enjoyed making them happen at all.
