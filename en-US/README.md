# Speechify voices

This page covers every voice in this repository: where each came from, and how to use it with **spfy** (this project's engine) or with the original **Speechify 3.0.5** server from 2003. Voices live at `<lang>/<voice>/` under the repo root. This page sits in `en-US/`, but it covers all three language folders: `en-US/`, `es-MX/` and `fr-CA/`.

Tom comes with every spfy install, so this works right away:

```sh
spfy_synth tom "This is a radar indicated threat." out.wav
```

---

## The voices

| Voice | Folder | Made by | Speechify 3.0.5 loads it | spfy = 3.0.5 | Where to get it |
|---|---|---|---|---|---|
| **Tom** | `en-US/tom` | SpeechWorks | yes | 221/221 | bundled with every installer and tarball; `voices` release |
| **Jill** | `en-US/jill` | SpeechWorks | yes | 221/221 | `voices` release |
| **CrysMara** | `en-US/crysmara` | this project, 2026-11 | yes (8 kHz bank) | 221/221 | this repository only, for now |
| **MikeCraig** | `en-US/mikecraig` | this project, 2026-11 | yes (8 kHz bank) | 220/221 | this repository only, for now |
| **AI Craig** | `en-US/aicraig` | this project, 2026-03 | yes | 221/221 | `voices` release |
| CRS Mara | `en-US/crsmara` | this project, 2026-08, superseded | yes | 220/221 | `voices` release |
| CRS Tom | `en-US/crstom` | this project, 2026-08, superseded | yes | 204/221 | `voices` release |
| **Javier** | `es-MX/javier` | SpeechWorks | yes | 100/100 | `voices` release |
| **Paulina** | `es-MX/paulina` | SpeechWorks | yes | 100/100 | `voices` release only: her 264 MB VDB is over GitHub's per-file push limit, so her folder is not in git |
| **Felix** | `fr-CA/felix` | SpeechWorks | yes | 100/100 | `voices` release |

**spfy = 3.0.5** is the result of the parity gate, run 2026-11-21 with Speechify 2 mode off: `spfy/test/oracle/master_spfy_parity.py --all-voices`. It counts the audit phrases where spfy's output samples are byte-identical to the original engine's. CRS Mara and CRS Tom are retired, and nobody is working on their misses.

The [`voices` release](https://github.com/wagwan-piffting-blud/Speechify/releases/tag/voices) was last published on 2026-08-31 (es-MX on 2026-08-22). Anything built after that date is not in it yet. That covers CrysMara, MikeCraig, Tom's 16 kHz bank and Tom's Speechify 2 mode tables.

From 2026-11-22, `installer/updates/pack_voices.py` puts a voice's 16 kHz bank and Speechify 2 mode tables in its zip when they are present.

### SpeechWorks voices

- **Tom**, US English male. This is the Speechify 3.0.5 build of the voice NOAA Weather Radio used. On air, the National Weather Service ran Speechify 2.1.5, whose Tom is a different build and is lost (see [below](#voices-we-do-not-have)). Tom's folder also holds additions made by this project:
    - `tom8.pmindex` / `tom8.pmdata`: pitch marks for Speechify 4 mode.
    - `tom16.vdb`: a 16 kHz bank made by a dedicated, trained audio sampling model to upsample Tom's voice above 4 kHz. Also partly uses ScanSoft/RealSpeak's higher 22 kHz sample rate to improve the quality of the 16 kHz bank.
    - Speechify 2 mode tables (`tom.s2m`, `tom.s2r`, `tom.apat`), described [below](#speechify-2-mode).
- **Jill**, US English female, Speechify 3.0. Her folder also holds `jill16.vdb` (2026-12-05), made from `jill8.vdb` the way `tom16.vdb` was, but with the model taught by Nuance Vocalizer Expressive Ava instead of Tom, which gives a female voice's S sounds their top above 4 kHz ([reveng/voice_cloning/tombwe](../reveng/voice_cloning/tombwe/README.md)).
- **Javier** and **Paulina**, Mexican Spanish. **Felix**, Canadian French. Javier has `javier16.vdb` (2026-12-04, Tom-taught model).

Tom and Jill are the reference voices for engine work. Only the five SpeechWorks voices count as evidence about how SpeechWorks' engine or voices behave. The voices this project built are for listening, not for that.

`bin/` also has front ends for de-DE, en-AU, en-GB, fr-FR, ja-JP and pt-BR. There are no voices for those languages here.

### Voices built by this project

- **CrysMara** is the current Mara: a native Speechify voice made from the recordings of AT&T Natural Voices "Crystal". She is tuned toward what Mara actually said on NOAA Weather Radio, where listeners knew her as "Donna". The 2003 engine loads her 8 kHz bank. [crysmara/README.md](crysmara/README.md) has the full story.
- **MikeCraig** is a native Speechify voice made from the recordings and labels of AT&T Natural Voices "Mike". Craig's surviving clips replay Mike's recordings, so MikeCraig has Craig's voice; his unit picks are not yet tuned toward Craig's. The 2003 engine loads his 8 kHz bank. [mikecraig/README.md](mikecraig/README.md) has the evidence and the build.
- **AI Craig** stands in for the lost Craig. His `aicraig.vin` is byte-identical to `tom.vin`, and his recordings are Tom's, converted toward Craig with an RVC voice-conversion model. He makes the same unit picks with the same timing as Tom; only the timbre differs.
- **CRS Mara** and **CRS Tom** were built in 2026-08 from NOAA Weather Radio CRS broadcasts, plus neural renders trained on those broadcasts. They were superseded on 2026-10-20 but still work. CrysMara replaces CRS Mara. Tom with Speechify 2 mode replaces CRS Tom. [crsmara/README.md](crsmara/README.md) has the recipe and history.

---

## Voices we do not have

| Voice | What it was | Status |
|---|---|---|
| **Mara**, "Donna" on NOAA Weather Radio | SpeechWorks' US English female in Speechify 2.0 (December 2001) through 2.1.6. She was on air as NWS "Donna" from 2002. Speechify 3.0 repackaged her as `Speechify-Vox-en-US-mara-16kHz-3.0-0`, but no copy of either version has turned up. | Lost. CrysMara stands in. |
| **Craig**, also called "Rick" | The Speechify 2.x US English male, NWS "Craig", until Tom replaced him in 2003. | Lost. MikeCraig and AI Craig stand in. |
| **Tom, Speechify 2.1.5 build** | The Tom that NOAA Weather Radio broadcast. NWS VIP documentation says his corpus was updated with weather text, so he is not the 3.0.5 Tom. | Lost. Tom's Speechify 2 mode tables approximate him. |
| **SpeechWorks' 16 kHz banks** | SpeechWorks shipped every 3.0 voice as separate 8 kHz and 16 kHz packages. | Only the 8 kHz packages are here. |

A Speechify 3.0 voice package, Mara's or any other, would drop straight into a `<lang>/<voice>/` folder and work with both engines. If you have one, or any Speechify 2.x media, see [The Hunt for Speechify Mara](https://wagspuzzle.space/mara) project page. It has the full story of what is known about Mara, and how to help.

---

## What is in a voice folder

| File | What it is | Read by |
|---|---|---|
| `<voice>.vin` | Unit inventory: half-phone units, prosody trees, preselection lists and the join-cost hash | both engines |
| `<voice>8.vdb` | Recordings, 8 kHz u-law | both engines |
| `<voice>.vcf` | Voice configuration: name, gender, cost weights | both engines |
| `<voice>8.xml`, `O<voice>8.xml` | SpeechWorks' per-voice server config. The `O` copy is the original, with volume 30 for analog telephony cards. | reference only: the server here reads `config/SWIttsConfig.xml` |
| `<voice>16.vdb` | 16 kHz recordings in SPZ, this project's lossless coder (Tom, Tom - NOAA, Jill, CrysMara, MikeCraig; es-MX Javier) | spfy only (`--16k`) |
| `<voice>8.pmindex`, `<voice>8.pmdata` | Pitch marks (Tom) | spfy, Speechify 4 mode (`--s4`) |
| `<voice>.s2m`, `.s2x`, `.s2r`, `.apat` | Speechify 2 mode tables ([below](#speechify-2-mode)) | spfy only |
| `.s2m-enable` | Empty file that turns Speechify 2 mode on by default for this voice | spfy only |
| `voice.json` | Catalog entry (id, display name, version, size and sha256 per file), written by `installer/updates/pack_voices.py` | spfy updater |

A voice is its VIN, VDB and VCF **together**. Do not mix files between voices. A VDB placed beside another voice's VIN may load without any error and then play the wrong audio. Otherwise, the server may complain about a missing VDB or VCF, or crash when it tries to read the VIN.

The VIN and VDB are XOR 0xCE over a RIFF file. The VCF uses a 2:1 nibble cipher. [reveng/README_TECHNICAL.md](../reveng/README_TECHNICAL.md) has the format details.

---

## Using a voice with spfy

### Put it where spfy looks

spfy finds voices by folder name. There are three ways to get one in place:

1. **Let the CLI fetch it.** `spfy_synth --list-available` shows what the release offers. `spfy_synth --install-voice jill` downloads the voice, checks its sha256 and unpacks it into `~/Documents/Speechify/<lang>/<voice>/` (on Windows, `%USERPROFILE%\Documents\Speechify\...`).
2. **Unzip it yourself.** Each zip on the release already contains `<lang>/<voice>/`, so unzip it into `~/Documents/Speechify/`.
3. **Use this repository.** Run spfy from inside the repo, or set `SPFY_VOICE_DIR` to the repo root. Right now, this is the only way to get CrysMara.

spfy searches these places in order and takes the first hit:

1. `$SPFY_VOICE_DIR`
2. the working directory, then its parents
3. the directory holding the binary, then its parents
4. `~/Documents/Speechify`

`spfy_synth --list-voices` prints everything the search found.

### Command line

```sh
spfy_synth --list-voices
spfy_synth jill "Severe thunderstorms are possible this afternoon." out.wav
spfy_synth crysmara -f bulletin.txt out.wav          # text from a UTF-8 or UTF-16 file
spfy_synth crysmara "Text." out16.wav --16k          # 16 kHz bank: voices with a <voice>16.vdb
spfy_synth tom "Text." out.wav --s2m                 # Speechify 2 mode on for this run
spfy_synth tom "Text." out.wav --no-s2m              # off, even when .s2m-enable is present
spfy_synth tom "Text." out.wav --s4                  # Speechify 4 mode: needs pitch marks, Tom only
spfy_synth en-US/tom/tom.vin en-US/tom/tom8.vdb en-US/tom/tom.vcf "Text." out.wav
```

Output is a 16-bit mono WAV at the bank's rate: 8 kHz, or 16 kHz with `--16k`. Voice names are case-insensitive.

On Windows, run `spfy_synth.exe` from a folder you can write to, not from inside `Program Files`. Pass non-ASCII text through `-f`, because command-line arguments arrive in the ANSI code page.

The full flag list is in [SPFY_README.md](../SPFY_README.md#cli-reference).

### SAPI (Windows)

1. Put the voice folder in its language folder under `%USERPROFILE%\Documents\Speechify\`, for example `en-US\crysmara\` or `es-MX\javier\`.
2. Run Start Menu → Speechify → **Refresh SAPI Voices**. It asks for admin rights.
3. Pick **Speechify - <folder>**, for example "Speechify - crysmara", in Balabolka, Narrator, NVDA or any other SAPI 5 app.

Each voice is registered with its own language and with the gender its VCF gives. For example, Javier is registered as Spanish (Mexico) and male, and CrysMara as English (US) and female.

32-bit apps load spfy in-process through `spfy_sapi.dll`. 64-bit apps go through `spfy_sapi64.dll`, which runs `spfy_synth.exe` for each utterance. Both produce the same audio as the CLI, byte for byte.

To turn Speechify 2 mode on for one utterance, start its text with `\!s2m`. When the mode is on for a voice that has a 16 kHz bank, SAPI uses the 16 kHz bank.

Builds from before 2026-11-22 register `en-US` voices only, and register every voice as male.

### GUI

`spfy_gui` lists the voices spfy can see, and its **Get voices…** button runs `--list-available` and `--install-voice` for you. It ships with the Windows, macOS and Linux glibc builds. Its audio is the CLI's, byte for byte.

---

## Using a voice with the original Speechify 3.0.5

The 2003 server lives in `bin/`. It loads one voice at startup, from `config/SWIttsConfig.xml`. To switch voices, edit the config and restart the server.

### Windows

1. In `config/SWIttsConfig.xml`, set `tts.voice.name` to the voice's folder name (for example `crysmara`). Set `tts.voice.language` to its language folder (`en-US`). Both must match the folders on disk.
2. Start `bin\Speechify.exe` and leave it running.
3. Render audio in one of two ways:
    - Run `bin\spfy_dumpwav.exe "Hello, world!" out.wav`. Its options are in [README.md](../README.md#the-spfy_dumpwavexe-command-line-tool-for-the-original-speechifyexe-305-engine).
    - Run `BalRegisterVoice.bat` once. It registers SpeechWorks' own SAPI DLL, `bin\SAPI5Speechify.dll`, as a single token called "Speechify Tom". That token then speaks whichever voice the server has loaded, not just Tom.

### Linux (wine)

```sh
python3 bin/server_ctl.py use crysmara    # rewrites the config, restarts the server under wine
bin/spfy_dumpwav "Hello, world!" /tmp/out.wav
python3 bin/server_ctl.py stop
```

`server_ctl.py` finds the voice's language folder on its own. It returns once the server is accepting connections.

### What the original engine cannot do

- **Read this repo's 16 kHz banks.** SPZ is this project's format, so the server plays the 8 kHz banks only.
- **Use Speechify 2 mode or Speechify 4 mode.** It renders every voice exactly as SpeechWorks shipped the engine. That is also what spfy does with both modes off.
- **Hold more than one voice at a time.** Restart it to switch.

---

## Speechify 2 mode

Speechify 2 mode ("s2m") only exists in spfy. It uses small tables beside the voice to make it pick units and pauses the way the Speechify 2.x broadcasts on NOAA Weather Radio did. With the mode off, or with no tables present, spfy is byte-identical to 3.0.5.

| Table | Row format | What it does | Tom | CrysMara |
|---|---|---|---|---|
| `.s2m` pins | `word prev next uid…` | Plays exactly these units for a word in this context | 286 rows | 147 rows |
| `.s2x` steers | `word prev next [=] ±uid…` | Adds candidate units for a word, or removes them | | 2 rows |
| `.s2r` phrase rules | `pattern = replacement` | Rewrites the text before the front end, mostly to add the pauses 2.1.5 made | 89 rules | |
| `.apat` audio patches | binary (APT1) | Lays 2.1.5's own broadcast audio over part of a word | 1 ("Doppler radar indicated") | |

In the context fields, `*` matches any word, `^` is the start of a phrase and `$` its end. When several rows match, the most specific one wins. The table formats are documented in `spfy/src/cli/spfy_synth.c`; search it for `SPFY_S2M_`.

Where the rows come from:

- **Tom's pins** are the unit fixes from the AT&T Tom work, checked by ear against CRS broadcasts.
- **Tom's phrase rules** add the pauses 2.1.5 made on air that 3.0.5 does not make.
- **CrysMara's pins** are AT&T Mara's approved fixes, mapped onto her units.

How to turn it on:

- **For one run:** `-2`, `--s2m` or `--no-s2m`, or set `SPFY_2_MODE=1` or `SPFY_2_MODE=0`.
- **For one utterance:** start the text with `\!s2m`.
- **By default for a voice:** create an empty file named `.s2m-enable` in the voice's folder. These files are gitignored, so in a fresh clone the mode is off for every voice.
