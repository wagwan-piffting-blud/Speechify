# Speechify 3.0.5 - 2003 Speechify TTS Engine Reverse-Engineering/re-implementation

## Regarding "spfy"

See [SPFY_README.md](SPFY_README.md) for details on the Speechify re-implementation engine, written in C, named "spfy". Byte-exact by default with Speechify 3.0.5. It also has an opt-in Speechify 2 mode, which speaks with a learned model of the lost Speechify 2.1.5 selector ([SPFY_README.md, "Speechify 2 mode"](SPFY_README.md#speechify-2-mode); background in [SPEECHIFY_2_FINDINGS.md](SPEECHIFY_2_FINDINGS.md)). The older Speechify 4 mode is deprecated and kept for reference ([SPEECHIFY_4_FINDINGS.md](SPEECHIFY_4_FINDINGS.md)).

To hear it without installing anything, try the web demo: <https://wagwan-piffting-blud.github.io/Speechify/>. It is the same engine compiled to WebAssembly.

The original SpeechWorks documentation (User's Guide, language supplements, error and SSML schemas) is in [`doc/`](doc/doc-index.html).

---

## Installation Instructions (for _almost_ any computer from the last 20 years or so)

1. Download the latest spfy release. This can be found [at this link](https://github.com/wagwan-piffting-blud/Speechify/releases/latest).
2. Run the installer for your platform. The different versions and what platforms they're for are in the table below:

| Platform | Installer |
|----------|-----------|
| Linux (ARM64, i.e. Raspberry Pi 4 / 5 / Zero 2 W on 64-bit Raspberry Pi OS, Orange Pi 5, Radxa Rock, AWS Graviton or Ampere servers, Asahi Linux on an Apple Silicon Mac) | spfy-linux-arm64-20xx.xx.xx.tar.gz |
| Linux (ARMv7, i.e. Raspberry Pi 2 / 3 / Zero 2 W running **32-bit** Raspberry Pi OS, BeagleBone Black, older armhf single-board machines) | spfy-linux-armv7-20xx.xx.xx.tar.gz |
| Linux (x86, i.e. 32-bit Debian or Ubuntu on Pentium 4 / Core Duo / Atom netbook-era hardware, or a 32-bit VM) | spfy-linux-x86-20xx.xx.xx.tar.gz |
| Linux **musl**, 64-bit x86 (i.e. Alpine Linux, a `FROM scratch` container, or any distro too old for the glibc builds above) | spfy-linux-x86_64-musl-20xx.xx.xx.tar.gz |
| Linux **musl**, ARM64 (i.e. Alpine on a Raspberry Pi, or an arm64 Alpine container) | spfy-linux-arm64-musl-20xx.xx.xx.tar.gz |
| Linux (x86_64, i.e. Debian 12+, Ubuntu 22.04+, RHEL 9+, Fedora, Arch on any ordinary 64-bit PC or VPS; also WSL2) | spfy-linux-x86_64-20xx.xx.xx.tar.gz |
| macOS (ARM64, i.e. any Apple Silicon Mac - M1 through M4 - on macOS 11 Big Sur or newer) | spfy-macos-arm64-20xx.xx.xx.tar.gz |
| macOS (x86_64, i.e. any Intel Mac from roughly 2013 onwards, on macOS 11 Big Sur or newer) | spfy-macos-x86_64-20xx.xx.xx.tar.gz |
| Windows (x86, i.e. 32-bit Windows 7 through 11; also installable on 64-bit Windows if you want a 32-bit-only install) | spfy-setup-20xx.xx.xx-x86.exe |
| Windows (x86_64, i.e. 64-bit Windows 7 through 11, including Windows Server 2008 R2 and later) | spfy-setup-20xx.xx.xx.exe |

**What each build actually requires**:

* **The two musl tarballs need nothing at all.** They are statically linked against musl, so there is no interpreter, no `libc.so`, and no version floor: they run on Alpine, on a `FROM scratch` container, and on glibc distros far older than anything CI could build on. If you are unsure which Linux download to take, or the glibc one refuses to start, take a musl build. They are byte-for-byte identical in output to the glibc builds - the reference-WAV check is run against each.
* **The glibc Linux tarballs** need **glibc 2.34 or newer** as measured, with **2.36** as the guaranteed ceiling - so Debian 12 (bookworm), Raspberry Pi OS bookworm, Ubuntu 22.04 and newer, RHEL 9 and Fedora 35+ all run these as-is. All four targets build inside a `debian:bookworm` container, and CI reads the linked binary back and **fails the build** if anything references a symbol newer than 2.36, so this cannot quietly regress the next time a runner image is updated. Each build prints its own figure ("highest glibc symbol referenced"). The desktop GUI in these tarballs also needs WebKitGTK from the system.
* **macOS** builds declare **macOS 11.0 (Big Sur) or newer** on both arches, verified from the binary's Mach-O load commands. Big Sur covers Apple Silicon from day one and Intel Macs back to roughly 2013.
* **Windows**: the engine (`spfy_synth.exe`) and the SAPI voice run on **Windows 7 or newer**. The desktop GUI needs the Microsoft Edge WebView2 runtime, which the installer does not bundle and which is supported on **Windows 10 or newer**; on Windows 7 and 8.1, use SAPI or the command line. The x64 installer refuses to run on 32-bit Windows; the x86 one runs on both.
* **What is in a tarball.** Every tarball has `bin/spfy_synth`, `bin/spfy_update`, the Tom voice (`en-US/tom/`, with his pitch marks), `SPFY_README.md` and the findings documents. The glibc Linux and macOS tarballs also carry the desktop GUI: `bin/spfy_gui` plus `install-desktop.sh` (adds it to your applications menu) on Linux, and `bin/spfy_gui` plus `Speechify.app` on macOS. The two musl tarballs have no GUI, because WebKitGTK cannot be linked statically. SAPI is a Windows COM interface, so "Refresh SAPI Voices", Balabolka and Narrator are Windows-only - on Linux and macOS you use the GUI or drive `spfy_synth` directly.

**Just the engine, no installer.** Every release also carries `spfy_synth` on its own as a single file: `spfy_synth-<platform>-20xx.xx.xx` for each Linux and macOS platform in the table above (same platform names), `spfy_synth-macos-universal-20xx.xx.xx` which runs natively on both Apple Silicon and Intel Macs, and `spfy_synth-windows-x86-20xx.xx.xx.exe` for Windows, which runs on both 32- and 64-bit Windows. The front-end is built in, so the one file is the whole engine: fetch a voice with `spfy_synth --install-voice <name>` (see `--list-available`) and synthesize. There is no GUI and no SAPI registration. On Linux and macOS run `chmod +x` on it first. The macOS `spfy_synth` binaries are signed with a Developer ID and notarized by Apple, so a browser download runs without any quarantine workaround; the one catch is that the first launch must be online, because Gatekeeper checks the notarization with Apple at that point. The macOS GUI (`spfy_gui` and `Speechify.app` in the tarballs) is **not** signed yet, so Gatekeeper blocks it after a browser download until you allow it (right-click > Open, or System Settings > Privacy & Security). Checksums are in `spfy_synth-SHA256SUMS-20xx.xx.xx.txt`.

3. Get voices. Tom is already included in both installers and in every tarball, so spfy speaks straight away. For other voices, run `spfy_synth --install-voice <name>` (`spfy_synth --list-available` shows what there is), or use the GUI's **Get voices...** button. Both download, check and unpack the voice into `Documents/Speechify/<lang>/<voice>/` in your home folder (`C:\Users\{your_username}\Documents\Speechify\` on Windows). You can also download the zips by hand from [the `voices` release](https://github.com/wagwan-piffting-blud/Speechify/releases/tag/voices), one per voice or one per language. Each zip already contains the `<lang>/<voice>/` folders, so unzip it straight into `Documents\Speechify\`.
4. That folder is searched automatically, so there is nothing to configure. To keep voices somewhere else, set the `SPFY_VOICE_DIR` environment variable to the folder that holds the language folders (`en-US/`, `es-MX/`, ...), not to a voice folder. The full search order is in [SPFY_README.md](SPFY_README.md#voice-search-order).

For Windows users ONLY:

5. If you added voices by hand, run "Refresh SAPI Voices" from the Start Menu to make them available in SAPI and Balabolka. ("Open Voices Folder" in the same Start Menu group opens `Documents\Speechify`.)
6. Run your SAPI client of choice (Balabolka, TTSApp, Narrator, etc.) and select the voice you want to use, or start **Speechify** (the GUI) from the Start Menu. You can also use the `spfy_synth.exe` command-line tool to synthesize audio directly. The installer puts it in `C:\Program Files\Speechify\`. Run it from a folder you can write to, or give the output WAV a full path: Windows does not let a normal user write files into Program Files, so `out.wav` relative to that folder would fail. Quote the path to the executable because of the space in "Program Files":

```sh
cd C:\Users\{your_username}\Desktop
"C:\Program Files\Speechify\spfy_synth.exe" tom "Hello, world!" hello_world.wav
```

On Linux and macOS, run `spfy_synth` from anywhere. It finds voices on its own (see step 4), or you can name the voice file triplet in the order vin, vdb, vcf.

**Building from source.** See [SPFY_README.md, "Quickstart"](SPFY_README.md#quickstart). A clone needs [Git LFS](https://git-lfs.com/): the 16 kHz voice banks, the Speechify 2 mode models (`*.s215`), the bandwidth-extension checkpoints and the parity gate's reference WAVs are LFS objects, and without LFS they are small pointer files.

**Python scripts.** `requirements.txt` lists what the Python scripts at the repo root and in `bin/` need (very little). `viz/` and `reveng/spfy4/tools/` have their own requirements files.

---

## The spfy_dumpwav.exe Command Line Tool (for the original Speechify.exe 3.0.5 engine)

`spfy_dumpwav.exe` is a lightweight command-line synthesis tool that talks directly to the Speechify server. It does not require Balabolka, SAPI, or any GUI, just the running `Speechify.exe` backend. It supports text-to-speech, phoneme input/output, and format conversion.

**Note: The Speechify server (`bin/Speechify.exe`) MUST be running before using this tool. If it is not, it will fail.**

The server loads one voice at startup, from `config/SWIttsConfig.xml`. How to switch voices, and how to register SpeechWorks' own SAPI DLL with `BalRegisterVoice.bat`, is in [en-US/README.md, "Using a voice with the original Speechify 3.0.5"](en-US/README.md#using-a-voice-with-the-original-speechify-305).

**On Linux** the vendor tools run under wine through two wrappers in `bin/`: `bin/Speechify` starts the server, and `bin/spfy_dumpwav` runs the client (Linux paths work as-is). `python3 bin/server_ctl.py use <voice>` rewrites the config and restarts the server on that voice; `status`, `start` and `stop` do what they say. `bin/spfy_watchdog.py` restarts the server whenever it exits, for unattended use.

The server in this repo is patched to synthesize faster than real time; see [bin/SPEED_FIX.md](bin/SPEED_FIX.md). `bin/build_dumpwav.sh` (Linux, mingw) and `bin/build_dumpwav.bat` (Windows, MSVC) rebuild `spfy_dumpwav.exe` from `bin/spfy_dumpwav.c`.

### Basic Synthesis, using the current voice configured in `config\SWIttsConfig.xml`

```sh
spfy_dumpwav.exe "Hello, world!" output.wav
spfy_dumpwav.exe --16k "Hello, world!" output_16k.wav
spfy_dumpwav.exe -f bulletin.txt output.wav
```

The default output is 8kHz 16-bit PCM WAV. Use `--16k` for 16kHz output. `-f` reads the text from a file (no length limit); the one remaining argument is then the output WAV.

### Phoneme Timing Output

```sh
spfy_dumpwav.exe --phonemes "The weather today." output.wav
```

Creates `output.wav` plus `output.phn` with per-phoneme timing:

```text
0       192     pau     0
192     368     dh      0
368     776     ix      0
776     1256    w       1
1256    2040    eh      1
...
```

Format: `start_sample  end_sample  phoneme  stress` (tab-separated).

### Phoneme Input (SPR Format)

Synthesize directly from phoneme codes using Speechify's SPR (Symbolic Phonetic Representation) format:

```sh
spfy_dumpwav.exe --pron ".1hE.0lo" output.wav
```

SPR codes are case-sensitive single characters. You can also mix text and inline phonemes:

```sh
spfy_dumpwav.exe "I went to \![.1pa.0tx.0wa.0tu.0mi] county." output.wav
```

### Substitution dictionary

```sh
spfy_dumpwav.exe --dictionary vip_dicta.txt -f bulletin.txt output.wav
```

`--dictionary` (or `--dict`) applies a word and phrase substitution list (replacement text or SPR) before the text is sent. `vip_dicta.txt` at the repo root is the National Weather Service's June 2002 Speechify dictionary, one such list.

### Text-to-Phoneme (G2P)

Get the engine's phoneme breakdown for any text without producing audio:

```sh
spfy_dumpwav.exe --g2p "Pottawattamie"
```

Outputs both ARPAbet and SPR representations.

### Offline operations (no server, no socket, no `SWItts.dll`)

Four flags are pure text transforms and run before the client touches anything. They work with Speechify stopped:

```sh
spfy_dumpwav.exe --bal2spr "p aa 1 t ax w aa t uw m iy"
spfy_dumpwav.exe --spr2bal ".1pa.0tx.0wa.0tu.0mi"
spfy_dumpwav.exe --expand 'Take cover <break time="0.5s"/> now.'
spfy_dumpwav.exe --help
```

Balabolka format uses space-separated ARPAbet codes with stress markers after vowels. SPR format uses single-character symbols with syllable/stress markers.

`--expand` prints the `\!` codes a text lowers to, through the same expander synthesis uses - the way to see why a `<pron>`, `<prosody>` or `<say-as>` did not come out as expected, without a server and without waiting for audio. It accepts `-f FILE`.

WARNING: `--g2p` is **not** offline. The grapheme-to-phoneme tables live in the server's front end, so it needs Speechify running.

### SPR Symbol Reference

| Type | SPR Symbol = ARPAbet |
|------|---------------------|
| Vowels | `a`=aa `A`=ae `H`=ah `c`=ao `W`=aw `x`=ax `Y`=ay `i`=iy `I`=ih `e`=ey `E`=eh `R`=er `u`=uw `U`=uh `o`=ow `X`=ix `O`=oy |
| Consonants | `p b t d k g f v s z m n l r w y` (same as ARPAbet) |
| Consonants | `C`=ch `J`=jh `T`=th `D`=dh `S`=sh `Z`=zh `G`=ng `N`=en `F`=dx `h`=hh |
| Stress | `1`=primary `2`=secondary `0`=none |
| Syllable | `.` (period marks syllable start) |

### All Options

| Flag | Description |
|------|-------------|
| `-f`, `--file FILE` | Read the text from a file; the remaining argument is the output WAV |
| `--phonemes` | Write `.phn` phoneme timing file alongside WAV |
| `--pron "..."` | Synthesize from SPR phoneme string (no text needed) |
| `--g2p` | Print phoneme sequence for text (no audio output) |
| `--16k` | Use 16kHz output (default: 8kHz) |
| `--dictionary FILE`, `--dict FILE` | Apply a substitution dictionary before synthesis |
| `--batch DIR` | Read `<id>` TAB `<text>` lines from stdin, write `DIR/<id>.wav` for each and print `DONE <id>`; each line gets a fresh port |
| `--batch-shared-port` | With `--batch`, keep one port for every line |
| `--graceful-term` | Call `SWIttsTerm()` and exit normally (slow: about 4.6 s of client teardown); by default the tool skips it, see [bin/SPEED_FIX.md](bin/SPEED_FIX.md) |
| `--rawdump` | Dump raw callback bytes to stderr (diagnostic) |
| `--bal2spr "..."` | Convert Balabolka phonemes to SPR format - **offline** |
| `--spr2bal "..."` | Convert SPR phonemes to Balabolka format - **offline** |
| `--expand "..."` | Print the `\!` codes a text expands to - **offline**, accepts `-f FILE` |
| `--help`, `-h` | Usage and the SPR symbol table - **offline** |

---

## Note on the project-built voices

CrysMara, TomNOAA and MikeCraig are voices built by this project, not by SpeechWorks. They run on the Speechify 3.0.5 engine (and on spfy), but they are not official SpeechWorks voices. CrysMara is based on the original "Mara" voice, which was available in older versions of Speechify that are now presumed lost media. If you know where the true Mara voice is located (usually on Microsoft Speech Server 2004 Beta 1/2), please [contact me](https://wagspuzzle.space/mara) as I would love to add it to this package. The same goes for Craig. The earlier attempts, CRS Mara, CRS Tom and AI Craig, are retired; details for every voice are in [en-US/README.md](en-US/README.md).

## Credits

DLL patching work code done by Wags (@wags2piffting on Discord, or [visit my website](https://wagspuzzle.space/)), and spfy_dumpwav.exe code made with the help of Claude Code. Original voice data and technology by SpeechWorks International. Credits to SpeechWorks International for creating the TTS engine, and whoever the original creator of the Speechify VM is (previously the only way to run Speechify Tom/Jill). Now we can _all_ enjoy not only Tom, but other Speechify voices on modern Windows systems. As well, credits to the Balabolka team for making a great TTS frontend that works well with various TTS engines.

## GenAI Disclosure Notice: Portions of this repository have been generated using Generative AI tools (Claude Code, GitHub Copilot, Google Gemini).
