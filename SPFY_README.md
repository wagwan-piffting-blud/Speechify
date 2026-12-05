# spfy

Native C reimplementation of the SpeechWorks **Speechify 3.0.5** (2003) TTS
engine. The goal, byte-exact 1:1 output with the original Windows engine on a
fixed audit corpus, is achieved for every voice and language audited here, on
Windows, Linux, macOS, ARM and WASM from one source tree.

```text
==============================================================================
PER-VOICE SUMMARY
voice      lang       n     slot      uid     emit   byte-identical
------------------------------------------------------------------------------
jill       en-US    221 10168/10168 10076/10076  221/221          221/221
tom        en-US    221 10168/10168 10016/10016  221/221          221/221
javier     es-MX    100 6992/6992 6946/6946  100/100          100/100
paulina    es-MX    100 6992/6992 6932/6932  100/100          100/100
felix      fr-CA    100 5578/5578 5578/5578  100/100          100/100
==============================================================================
```

These are the SpeechWorks voices: 742 phrases byte-identical, 39898/39898
slots, 39548/39548 path uids, and the gate exits 0 with no mismatch categories
on any of them. Selection is audited against Frida traces captured from the
original engine; `BYTE-IDENTICAL` compares the rendered samples. (Paulina's
264 MB VDB is over GitHub's file limit, so her folder is not in git; she is in
the `voices` release.)

The core is C99 and loads SpeechWorks's original voice data (VIN/VDB/VCF). The
Windows, linux-x86 and linux-armv7 builds are 32-bit; x86_64, arm64 and macOS
are 64-bit. The front end is SpeechWorks's own 32-bit DLL, one per language
(`SWIttsFe-en-US.dll`, `-es-MX`, `-fr-CA`; the shipped set also has de-DE,
en-AU, en-GB, fr-FR, ja-JP and pt-BR, which are untested here). Every platform
runs that DLL through the `src/host_emu` x86 interpreter, which is why the same
source produces byte-identical WAVs on arm64 and x86_64 alike.

The repository also carries voices built by this project rather than by
SpeechWorks: `en-US/crysmara`, `en-US/tomnoaa` and `en-US/mikecraig`
(`en-US/crsmara`, their build template, is retired). The original engine loads
and renders them too, so `--all-voices` audits them as well; they are left out
of the table above, which is about SpeechWorks's voices. Their results are in
[en-US/README.md](en-US/README.md).

---

## What ships

| Surface | Status |
|---|---|
| CLI synth (`spfy_synth`, text to WAV) | yes, 100% audit on every SpeechWorks voice |
| en-US / es-MX / fr-CA voices | yes, byte-exact on each |
| Windows SAPI 5 voice DLL (32-bit and 64-bit) | yes |
| Desktop GUI (`spfy_gui`) | yes, every platform except static musl |
| SSML `<prosody>` (rate / pitch / volume) | yes |
| SSML `<phoneme>` / SAPI XML `<pron sym>` | yes |
| Inline phoneme escape (`\![.1pa.0tx]`) | yes |
| Word / sentence / bookmark events | yes |
| Linux / macOS / ARM builds, bit-exact to Windows | yes |
| Speechify 2 mode (`-2`, `--s2m`) | yes, opt-in, for voices with a model; see [Speechify 2 mode](#speechify-2-mode) |
| Speechify 4 mode (`--s4`) | deprecated, still opt-in; see [Speechify 4 mode](#speechify-4-mode-deprecated) |
| 8 kHz and 16 kHz voice databases | yes, see below |
| In-browser web demo (WASM) | yes, <https://wagwan-piffting-blud.github.io/Speechify/> |

Tested SAPI consumers: Balabolka, Windows Narrator.

### Release artifacts

GitHub Actions builds the release on every push to `main` and attaches 21
files to a date-versioned release:

* Two Windows installers: `spfy-setup-<version>.exe` (x64) and
  `spfy-setup-<version>-x86.exe` (32-bit). Both install on Windows 7 or newer
  (`MinVersion=6.1`), where the engine and the SAPI voice run. The GUI needs
  the WebView2 runtime, which the installer does not bundle; that means
  Windows 10 or newer in practice.
* Eight unix tarballs: `linux-x86`, `linux-x86_64`, `linux-armv7`,
  `linux-arm64`, `linux-x86_64-musl`, `linux-arm64-musl`, `macos-arm64`,
  `macos-x86_64`. Each holds `bin/spfy_synth`, `bin/spfy_update`, the Tom
  voice with his pitch marks, this file and the two findings documents; all
  but the musl two also hold the GUI (below).
* Ten standalone `spfy_synth` binaries, the whole engine in one file:
  `spfy_synth-<target>-<version>` for the eight unix targets,
  `spfy_synth-macos-universal-<version>` and
  `spfy_synth-windows-x86-<version>.exe`. The macOS ones are signed and
  notarized.
* `spfy_synth-SHA256SUMS-<version>.txt`, checksums for those ten.

The update manifest (`update.json`) goes to the rolling `updates` tag instead,
and voices to the rolling `voices` tag.

End users who only want the SAPI voice can take an installer from the
[Releases page](https://github.com/wagwan-piffting-blud/Speechify/releases) and
skip the build entirely.

The two musl tarballs are statically linked: no interpreter, no glibc floor, so
they run on Alpine and in `FROM scratch` containers. That is also why they are
the only two artifacts without a GUI, since WebKitGTK cannot be statically
linked.

### The GUI

Every desktop artifact except those two carries `spfy_gui`: pick a voice, type
or paste text, hear it, save the WAV, and install more voices without visiting
GitHub. It drives `spfy_synth` as a subprocess, so its audio is byte-identical
to the CLI's by construction. It is a webview app specifically so screen readers
see real controls. Details in [`spfy/gui/README.md`](spfy/gui/README.md).

How you start it depends on the platform, and each gets its native equivalent
rather than a bare binary:

* **Windows**, both installers. Start Menu entry, an optional desktop icon, a
  finish-page launch box, and an `App Paths` registration so Win+R and Start
  menu search find `spfy_gui` too.
* **macOS**. `Speechify.app` in the tarball. Drag it to Applications and it is
  in Launchpad and Spotlight. Self-contained, so it still works once moved out
  of the extracted folder. It is not signed yet, so after a browser download
  Gatekeeper blocks the first launch until you allow it (right-click > Open, or
  System Settings > Privacy & Security).
* **Linux**. `bin/spfy_gui`, plus `./install-desktop.sh` to add it to this
  user's applications menu; `--uninstall` removes it. The `.desktop` file is
  written at run time because the tarball is relocatable and `Exec=` has to be
  an absolute path.

### Voices

Tom ships with every desktop build, so a fresh install speaks immediately,
offline, with no second step. On Windows that also means `regsvr32` finds a
voice during install and registers a working SAPI token, so Narrator, NVDA and
Balabolka see Speechify straight away rather than after a manual drop-and-refresh.

Every other voice is published as its own release asset, one zip per voice plus
one per language, on the rolling
[`voices`](https://github.com/wagwan-piffting-blud/Speechify/releases/tag/voices)
tag. Each zip already contains the `<lang>/<voice>/` folders, so unzipping into
`%USERPROFILE%\Documents\Speechify\` puts every file where the SAPI scan looks;
then run "Refresh SAPI Voices". Or let the CLI do it, below.

---

## Getting voices without leaving the terminal

```text
spfy_synth --list-available            what the release offers, and what you have
spfy_synth --list-available --json     the same, machine-readable
spfy_synth --install-voice tomnoaa     download, verify, unpack, done
```

`--install-voice` fetches the voice's zip from the rolling `voices` release,
checks its SHA-256 **before** unpacking, and lays it out under
`~/Documents/Speechify/<lang>/<voice>/`, exactly where `--list-voices` already
looks, so the next command can use it. `$SPFY_VOICE_DIR` overrides the
destination the same way it overrides the search.

The zip is deleted afterwards, and a failed or interrupted download leaves
nothing behind: the transfer writes `<name>.zip.part` and renames only on
success.

Verification happens before unpacking rather than after, because a truncated
archive unpacked first leaves a partial voice directory that looks complete
enough to load, and the failure then surfaces from inside the engine rather
than from the download that caused it.

This reads the same `voices.json` catalog `installer/updates/pack_voices.py`
publishes, not a second list. `--list-voices` stays offline and answers "what
can I use right now"; `--list-available` needs the network and answers "what
else is there". The GUI's "Get voices..." button drives these two commands as a
subprocess rather than reimplementing any of it, so the catalog fetch, the
checksum and the unzip have one implementation.

Both flags need a build with update support (the `SPFY_HAVE_UPDATE_CHECK`
compile definition, see below); without
it they say so and exit 2. Unzipping uses vendored miniz. See
[`spfy/third_party/miniz/README.md`](spfy/third_party/miniz/README.md) for why
it is there and what was rejected.

---

## Updates

spfy tells you when a newer engine, or a rebuilt version of a voice you have
installed, is available. It checks at most once a week, and only when you
actually use it.

```text
spfy_synth --check-update      check right now and print the answer
spfy_synth --no-update-check   skip the automatic check for this run
spfy_update --status           what it knows: interval, last check, dismissals
spfy_update --disable          turn the automatic check off for this user
spfy_update --dismiss          stop reporting what is currently available
SPFY_NO_UPDATE_CHECK=1         off everywhere, including inside the SAPI voice
```

Uncheck "Check for engine and voice updates" during setup and the installer
writes `{app}\no_update_check`, which switches it off for every account on the
machine. Delete that file to switch it back on.

What it does, and what it deliberately does not:

* **Voices are compared by content, not by version string.** The manifest
  carries the size and SHA-256 of each voice file; the size is checked first
  (free) and the hash only when the sizes match, which is the rare case. A
  computed hash is cached against the file's size and mtime, so a 96 MB VDB is
  read once per rebuild, not once per check. Measured on CRS Tom (a voice since
  retired): 0.57 s cold across its 153 MB of voice files, 0.019 s warm.
* **The SAPI DLL never checks anything itself.** It runs in-process inside
  Narrator and Balabolka, so on the first `Speak` it stats one small file and,
  at most once per process, starts a detached `spfy_update.exe`. No fetch, no
  hashing and no window ever happens on the screen reader's thread; the result
  arrives as a tray balloon, which takes no focus.
* **A `dev-` build is never told about an engine release.** A working copy is by
  definition ahead of the newest release, so comparing them can only produce a
  wrong answer. `spfy_synth --version` prints which kind of build you have.
* **Failure is silent.** No network, a 404, a truncated body or a manifest with
  a schema this build does not understand all end with nothing printed. The
  timestamp still moves, so an offline machine pays one failed connect a week
  rather than one on every synth.
* Nothing is downloaded or installed for you by the check. The notification is
  a URL. Downloading is the separate, explicit `--install-voice` above.
* **Only builds that ask for it have any of this in them.** The check lives
  behind `SPFY_HAVE_UPDATE_CHECK`, a compile definition (not an environment
  variable) set by the `spfy_synth` and `spfy_synth_trace` targets alone. The
  WASM build, and the Android port (maintained outside this repository),
  compile the same `src/cli/spfy_synth.c` from CMakeLists of their own and get
  exactly the file
  as it was before the feature existed: no version header, no network code, no
  new symbols. `build32.bat`, `build.bat`, `build_emu.bat`, `build_hosted.bat`,
  `build_linux.sh` and `build_macos.sh` all go through `spfy/CMakeLists.txt` and
  pick it up automatically, stamped `dev-<sha>`.
* A 64-bit SAPI client (Narrator on x64) reaches the engine through
  `spfy_sapi64.dll`, which renders by spawning `spfy_synth.exe`. That copy has
  no console window, so it hands the check to the detached helper rather than
  printing into a pipe nobody reads, and returns immediately, because the shim
  is waiting on it to produce audio.

The manifest lives at
`https://github.com/wagwan-piffting-blud/Speechify/releases/download/updates/update.json`,
a rolling tag, so the URL baked into every binary ever shipped keeps working.
Point the checker somewhere else with `SPFY_UPDATE_URL`, including at a local
file: `spfy_update --url file:///tmp/update.json --check`.

Publishing, for the maintainer: `installer/updates/make_manifest.py` writes
`update.json`, `installer/updates/pack_voices.py` builds the voice zips and the
`voices.json` catalog, `installer/updates/verify_manifest_assets.py` checks
that every asset the manifest names is actually attached to the release, and
`installer/updates/prune_release_assets.py` deletes superseded voice zips. The
`publish-voices.yml` workflow (run by hand) drives all four for the voices;
`build-installer.yml` runs `make_manifest.py` after each release.

---

## Quickstart

Clone with [Git LFS](https://git-lfs.com/) installed (`git lfs install` once,
before cloning): the 16 kHz banks (`*16.vdb`), the Speechify 2 mode models
(`*.s215`) and the parity gate's reference WAVs are LFS objects. Without LFS
they arrive as ~130-byte pointer files, and the 8 kHz voices still work.

### Windows (msys2 mingw32)

`build32.bat` expects the source at `%USERPROFILE%\Documents\Speechify\spfy`
(its `SRC_DIR`) and builds into `C:\tmp\spfy_build32`. Edit `SRC_DIR` for a
checkout elsewhere.

```cmd
:: First time only - install the toolchain
pacman -S mingw-w64-i686-gcc mingw-w64-x86_64-cmake mingw-w64-x86_64-ninja

:: Configure + build  (run from PowerShell, not cmd)
spfy\build32.bat

:: Synth a phrase
C:\tmp\spfy_build32\src\cli\spfy_synth.exe ^
  tom "The quick brown fox jumps over the lazy dog." out.wav

:: Register the SAPI voice (elevated PowerShell)
Start-Process 'C:\Windows\SysWOW64\regsvr32.exe' `
  -ArgumentList '/s','C:\tmp\spfy_build32\src\sapi\spfy_sapi.dll' `
  -Verb RunAs -Wait
```

After registration, "Speechify - tom", plus any other voice folder under
`%USERPROFILE%\Documents\Speechify\<lang>\` (`en-US`, `es-MX`, `fr-CA`, ...),
appears in Balabolka, Narrator and similar, with the language and gender of its
VCF.

### Windows, cross-compiled from Linux

```sh
sudo apt install -y mingw-w64 cmake ninja-build wine
BUILD_DIR=$PWD/build-win32 ./spfy/build_win_cross.sh
```

Builds the i386 engine, the CLIs and `spfy_sapi.dll`, then the 64-bit
`spfy_sapi64.dll`, with Debian's mingw-w64. Build-time helpers run under wine.

### Linux / macOS

```sh
sudo apt install -y build-essential cmake ninja-build gcc-multilib python3

BUILD_DIR=$PWD/build-linux32 ./spfy/build_linux.sh    # macOS: ./spfy/build_macos.sh

build-linux32/src/cli/spfy_synth \
  tom "The quick brown fox jumps over the lazy dog." /tmp/out.wav
```

`build_linux.sh` makes a 32-bit (`-m32`) build; set `BUILD_DIR`, because its
default is a path on the maintainer's machine. `gcc-multilib` is needed only
for the 32-bit legs. `./spfy/build_macos.sh verify` builds, renders the
reference phrase through Tom and checks the WAV's sha256. SAPI is Windows-only
and the top-level CMakeLists gates it on `if(WIN32)`, so it is skipped
automatically.

CI uses `spfy/ci/build_unix.sh` for every unix target, native and emulated
alike, so the legs cannot drift apart in flags or pass criteria. That script
also verifies: it synthesizes the reference phrase through `en-US/tom` and fails
the build unless the WAV's sha256 matches. The GUI is built separately by
`spfy/ci/build_gui_linux.sh`, which enforces the same glibc ceiling.

---

## CLI reference

`spfy_synth <voice> "<text>" <out.wav>` is the short form. The voice is a folder
name, matched case-insensitively, so `tom`, `Tom` and `TOM` all resolve to
`en-US/tom/tom.vin`, `tom8.vdb`, `tom.vcf`. A path to the voice directory
(`en-US/tomnoaa`) is accepted too.

Naming the three files explicitly still works, and is what scripts should keep
using when they point at a voice outside the tree:

```cmd
spfy_synth.exe en-US\tom\tom.vin en-US\tom\tom8.vdb en-US\tom\tom.vcf ^
  "This is a radar indicated threat." out.wav
```

| Flag | Effect |
|---|---|
| `-f`, `--file <path>` | read input text from a file; the `"<text>"` positional is then omitted. `--file=<path>` and `-f=<path>` work too |
| `-q`, `--quiet` | suppress per-synth diagnostics (default) |
| `-s`, `--silent` | suppress everything but real errors; `SPFY_SILENT=1` does the same |
| `-v`, `--verbose` | full FE and synth pipeline diagnostics |
| `-2`, `--s2m` | Speechify 2 mode, see [Speechify 2 mode](#speechify-2-mode) |
| `--no-s2m` | force it off, ignoring `.s2m-enable` and `\!s2m` |
| `-4`, `--s4` | Speechify 4 mode (deprecated) |
| `--no-s4` | force it off, ignoring `SPFY_4_MODE` |
| `--16k` | 16 kHz output: the `<voice>` form loads `<voice>16.vdb` (`SPFY_16K=1` does the same); see [Voice database sample rates](#voice-database-sample-rates) |
| `--list-voices` | every voice the search can see, offline |
| `--list-available` | what the `voices` release offers, and what you already have |
| `--install-voice <name>` | download, verify and unpack one voice (`--install-voice=<name>` too) |
| `--json` | machine-readable form of the two list commands |
| `--version` | version and build kind (`dev-<sha>` or a release stamp) |
| `--check-update` | check now and print the answer |
| `--no-update-check` | skip the automatic check for this run |
| `--trace-stream` | emit the streaming trace (NDJSON on stdout), see [The trace stream](#the-trace-stream) |

On Windows, pass non-ASCII input through `-f`, not as an argv string. `argv`
arrives in the ANSI code page, so a UTF-8 IPA `ph` attribute in an SSML
`<phoneme>` loses every non-ASCII byte before `main()` sees it and produces the
wrong phonemes, silently. `-f` reads UTF-8 and UTF-16 LE correctly.

### The trace stream

`spfy_synth_trace --trace-stream` (the same engine source built with the
`SPFY_TRACE=1` compile definition; `spfy_synth` itself has no trace) writes one JSON object per
line to stdout, `{"stage":"<name>","data":{...}}`. Pair it with `--silent`.
Tracing changes nothing that is heard: the WAV is byte-identical with and
without it. The visualizer's tracers and its MCP server read this stream.

The search, per utterance:

| stage | data |
|---|---|
| `meta` | `sample_rate`, `n_units`, `n_phrases` |
| `phrase` | `idx`, `n_hp` (half-phones), `t` (output sample it starts at) |
| `word` | `phrase`, `text`, `phones` |
| `slot` | `slot` (half-phone of the phrase), `phone`, `pool_n` (candidates scored) |
| `cand` | `slot`, `uid`, `tc` (target cost) |
| `viterbi` | `phrase`, `total` (path cost), `path_len`, `n_slots` |
| `pick` | `slot`, `uid`; `anchor` when a whole recorded word or syllable won as one node |
| `unit` | `slot`, `uid`, `lp` / `dur` (ms in the recording), `t` (output sample), `align`, `run` (consecutive units), `ws` (word index per unit, -1 = silence) |
| `done` | `samples`, `n_phrases` |

In Speechify 2 mode the learned selector plans the utterance before the audible
pass, so its events come first, before `meta`. The audible pass then plays its
picks (one candidate per slot in `cand`). Per half-phone `k` of the utterance
(silences are not the selector's, so `k` skips them):

| stage | data |
|---|---|
| `s2m_slot` | `k`; `phrase` and `slot` (the same slot numbers as the audible pass's `slot` / `pick` / `unit`); `label` (the voice's sound); `half` (0 / 1); `tg` (the stock trees' duration mean, var, pitch mean, var; `null` = none); `n` (candidates); `pick`; `pick_rank` (its place by `local`, 0 = cheapest, -1 = not a candidate); `swap` when `SPFY_S215_SWAP` replaced the pick; `top`: the `SPFY_TRACE_TOP` (default 20) cheapest candidates by `local`, the pick appended when it ranks lower, each `uid`, `local` (= `E`·`e` + `U`·`uc` + `td`), `e` (landing cost), `uc` (unit cost), `td` (distance to the learned targets, weighted), `z` (raw stay score, below 0 = stay), `stay` / `leave` (its stay and leave costs) |
| `s2m_path` | `k`, `uid`, and how the decoder reached it: `move` (`start` of a run, `stay` in the recording of the unit before, `jump` from another state, `pair` = a jump priced by the voice's join table, `drop` = a unit the model does not keep), `from` (unit of the state before, -1 at a start), `cum` (accumulated path cost), `prev` (that state's), `stay` / `jump` (the two ways in, `null` = not possible; `cum` = the cheaper + `own`), `trans` (what arriving cost beyond `prev`: the stay cost, or the jump's pitch step, join and pair costs with the leave penalty), `leave` (the leave penalty inside it), `land` (`E`·`e`), `own` (`U`·`uc` + `td`) |
| `s2m_props` | `k`, `target` (the learned targets, all `nprop`), `pick` (the picked unit's own values), 4 significant digits |
| `s2m_info` | once, after the slots: `model` (file name), `n_units`, `nprop`, `n_slots`, `made` (half-phones the selector chose), `v2_flags`, `has_jnet`, `w` (the weights in use, after `SPFY_S215_W`), `env` (which `SPFY_S215_*` overrides are set), `fallback` when the selector chose nothing and why (the front end and the engine disagreeing on the number of sounds, for one) |

Costs are printed to 6 significant digits; an infinite or missing value is `null`.

### Voice search order

First hit wins:

| # | where |
|---|---|
| 1 | `$SPFY_VOICE_DIR` |
| 2 | the working directory, then its parents |
| 3 | the directory holding the binary, then its parents |
| 4 | `~/Documents/Speechify` (the installer's layout) |

A directory only counts if it contains a language folder, and a language folder
is recognised by shape (`en-US`, `es-MX`, `fr-CA`, and so on) rather than from a
list, so adding a language needs no code change. `--list-voices` prints
everything the search can see, and the same list is printed when a name does not
match.

`<voice>8.vdb` is preferred over `<voice>.vdb` whenever both exist, because a
16 kHz bank sitting beside the 8 kHz one is not an equivalent substitute.
`--16k` is the only way past that from the `<voice>` form: it asks for
`<voice>16.vdb` and nothing else, and a voice without one is reported as
incomplete rather than quietly rendered at 8 kHz.

### Voice database sample rates

SpeechWorks shipped every Speechify 3.0 voice at two rates; the User's Guide
gives both install lines side by side:

```text
rpm --install Speechify-Vox-en-US-tom-8kHz-3.0-0.i386.rpm
rpm --install Speechify-Vox-en-US-tom-16kHz-3.0-0.i386.rpm
```

They install into the same voice directory, so spfy accepts either and picks the
storage from the VDB's own `wFormatTag`:

| tag | storage | rate |
|---|---|---|
| 7 (`WAVE_FORMAT_MULAW`) | 1 byte/sample u-law | `tom8.vdb`, 8 kHz |
| 1 (`WAVE_FORMAT_PCM`) | 2 bytes/sample s16 | 16 kHz |

The tag is the only trustworthy field. `tom8.vdb` advertises `blockAlign` 2 and
`bitsPerSample` 16 while storing 1-byte u-law, so bytes/sample is derived from
the tag and never from those. Anything else is refused at load rather than
decoded into noise that still scores plausibly.

Output rate follows the VDB, and the WSOLA window follows with it: W is 80
samples at 8 kHz and 160 at 16 kHz, both 10 ms, so durations are identical in
milliseconds at either rate and only the sample counts change.

Selecting the 16 kHz bank (2026-10-23):

```cmd
spfy_synth.exe tom "Did you see the storm warning?" out16.wav --16k
spfy_synth.exe en-US\tom\tom.vin en-US\tom\tom16.vdb en-US\tom\tom.vcf "..." out16.wav
```

The `<voice>` form needs `--16k` (or `SPFY_16K=1`); with explicit paths the VDB
sets the rate on its own and `--16k` only checks that it is 16 kHz. `SPFY_16K`
is deliberately ignored by the explicit-path form, because the SAPI shims pass
`<voice>8.vdb` paths and declare an 8 kHz wave format.

What changes between the rates, and what does not:

- **Unit selection is identical.** It is driven by the VIN alone; the uid, file,
  `local_pos` and `dur_like` sequences match unit for unit at both rates.
- **Pitch marks come from the 8 kHz pair.** A 16 kHz bank has no pmindex/pmdata
  of its own, so `tom16.vdb` borrows `tom8.{pmindex,pmdata}` and every period is
  rescaled to the VDB's rate at load (`spfy_pmarks_set_rate`, exactly x2 for
  8 -> 16 kHz). Valid because units are addressed in milliseconds, so a 16 kHz
  bank built from the same recordings is sample-locked to the 8 kHz one.
- **Everything sample-counted is ms-based.** The prosody timeline, pau resize,
  inter-word and inter-phrase silence chunks, and the LP-PSOLA grain bounds
  (20..200 samples at 8 kHz, 40..400 at 16 kHz) all scale with the rate. The LP
  order is fs/1000 + 2: 10 at 8 kHz, as tuned, and 18 at 16 kHz
  (`SPFY_PSOLA_LP_ORDER` overrides it).
- **Join lags are chosen independently.** The WSOLA lag search runs at the
  output rate (stride 4 at 16 kHz), so a 16 kHz join can land up to 10 ms away
  from the 8 kHz one. Over a sentence that walks the two renders apart by up to
  ~20 ms; durations agree within 0.35%, and once each join's offset is taken out
  the downsampled 16 kHz render correlates with the 8 kHz one at NCC 0.93-0.99.

Warning: no 16 kHz bank in this repo is a SpeechWorks file. `tom16.vdb`,
`jill16.vdb`, `javier16.vdb`, `crysmara16.vdb`, `mikecraig16.vdb` and
`tomnoaa16.vdb` are each the voice's 8 kHz bank extended by a bandwidth-extension
model (`reveng/voice_cloning/tombwe/`), taught by Tom for male voices and by
Nuance Vocalizer Expressive Ava for female ones. For `tom16.vdb` (2026-10-29,
replacing an earlier AudioSR bank):

- An AP-BWE model learned Nuance Vocalizer Expressive Tom's 22 kHz recordings,
  fed through a simulated `tom8` channel.
- Its 4-8 kHz band is rebuilt by spectral band replication: the model's 1-3 kHz
  band, shifted up and shaped to the model's smoothed envelope.
- A gate keeps hiss out of pauses, and a 50 Hz high-pass removes the slow drifts
  that clicked at unit edges.

It sounds far more natural than the AudioSR bank, but everything above 4 kHz is
still predicted, not recorded. It is right for listening and for exercising the
16 kHz code path; it is not evidence about the voice SpeechWorks shipped.

A 9-positional legacy form also exists, taking explicit
`hpclass / vocab / fe_tables_a / fe_tables_b` paths between the voice triplet
and the text. Prefer the short form: vocab and the FE tables are embedded in the
binary, and hp_class is derived from the voice's own VIN, so the short form
works for every voice rather than just Tom.

---

## SSML and inline tags

### SSML

Works on every surface, the CLI, SAPI, the WASM build and the web demo, because
it is translated into the inline `\!` tags below before the front end ever sees
it (`spfy/src/common/ssml.c`), and that translation sits in the shared synth
path. It used to live only inside `spfy_sapi.c`, where SAPI does the XML parsing
itself; on a plain `spfy_synth` run the tags were not ignored, they were read
out loud.

WASM is the same code, not a reimplementation: `wasm/CMakeLists.txt` compiles
`src/cli/spfy_synth.c` into `spfy_synth_lib` with the `SPFY_SYNTH_NO_MAIN`
compile definition, and
`spfy_wasm_synth()` calls the same `spfy_synth_to_sink()` the CLI and the SAPI
shim do. The web demo passes the textarea through verbatim and plays the PCM
into `AudioContext.destination` with no gain stage, so nothing is masked
between the engine and the speaker. Verify with
`node wasm/tools/prosody_wasm_check.mjs` — it drives the shipped
`dist/spfy_wasm.wasm` and asserts **amplitude**, which the older
`ssml_wasm_check.mjs` never did: every assertion in that file is a sample
count, and volume does not change length, so a completely dead volume control
passed it.

| Element | Mapped to | Notes |
|---|---|---|
| `<speak>` | - | stripped; `xml:lang` and other attributes ignored |
| `<prosody rate>` | `\!rp` | `x-slow` to `x-fast`, `150%`, `+20%`, `1.5` |
| `<prosody pitch>` | `\!pp` | `x-low` to `x-high`, `+4st`, `+10%`. `Hz` is ignored, not guessed: an absolute target needs a base F0 that is not known this far upstream |
| `<prosody volume>` | `\!vp` | `silent` to `x-loud`, `+6dB`, `50%` |
| `<break time or strength>` | `\!pN` | `800ms`, `1.5s`; `none` to `x-strong` maps to 0 to 1000 ms; bare `<break/>` is 250 ms |
| `<emphasis level>` | `\![ToBI:...]` | `strong` to `L+H*`, `moderate` to `H*`, `reduced` to `NONE`. Re-emitted at every word in the span, because the accent tag is one-shot |
| `<phoneme alphabet ph>` | `<pron sym="...">` | `ipa` and `x-arpabet`; the alphabet is sniffed when the attribute is absent |
| `<say-as interpret-as>` | `\!tsc` / `\!tsa` / `\!ny0` | `characters`, `spell-out`, `digits`, `telephone`, `date` |
| `<sub alias>` | the alias | content dropped |
| `<p>` `<s>` | `.` | a phrase boundary whether or not the full stop was typed |
| `<voice>` | - | content kept, voice not switched: the engine is one voice per process |
| `<mark>` `<metadata>` `<desc>` `<lexicon>` | - | dropped |
| anything else | passed through | which is what keeps `<pron sym="...">` working |

#### SAPI 5 XML

SAPI's own TTS markup is not SSML, and it reaches the engine as raw text
whenever a host speaks without `SPF_IS_XML` (or wraps it in `<speak>`). Until
2026-09-28 every tag below was read aloud: `<rate absspeed="-5">` added about
three seconds of "rate absspeed equals minus five". The same translator now
handles both dialects, inside or outside `<speak>`.

| Element | Mapped to | Notes |
|---|---|---|
| `<rate absspeed speed>` | `\!rp` | -10 to +10, `100 * 3^(u/10)` percent: the vendor `SAPI5Speechify.dll` curve, measured 2026-09-28 (+5 = 1.733x, +10 = 2.989x). The SAPI DLLs use the same curve for the host rate slider (they used `1.2^(u/2)` before, 2.49x at +10). `speed` adds to the current rate |
| `<pitch absmiddle middle>` | `\!pp` | -10 to +10 semitones; `middle` adds. `absrange`/`range` dropped |
| `<volume level>` | `\!vp` | 0 to 100 |
| `<silence msec>` | `\!pN` | |
| `<emph>` | `\![ToBI:H*]` | per word, as `<emphasis>` |
| `<spell>` | `\!tsc` | |
| `<context id>` | `\!tsa` / `\!ny0` | `number_digit`, `phone_number`, `date_year`; other ids keep the content unchanged |
| `<sapi>` `<lang>` `<partofsp>` `<voice>` `<P>` `<S>` | - | content kept |
| `<bookmark>` | - | dropped; bookmark events exist only when SAPI parses the XML itself |
| `<pron sym>` | passed through | handled downstream, as before |

A `<pron sym>` is phonemized in the context of its whole sentence
(`build_inline_pron_tagged` in `spfy_synth.c`). The construct is replaced by a
placeholder word: its own text, or "thing" for the self-closing form. The FE
reads the sentence in one pass, and the placeholder's block is then swapped for
the pron phones, keeping the accent and boundary tone the FE gave that slot.
Before 2026-09-28 the text on each side was phonemized as its own sentence, so
the word before a `<pron>` came out phrase-final (`say` as `.1,H*;L-L%`) and
function words were unreduced (`it` as `ih t`). `SPFY_INLINE_PRON_LEGACY=1`
restores the old segment-by-segment path; text that mixes an SPR escape
`\![...]` with `<pron>` or `\!pN` still takes it. Gate:
`spfy/test/pron_context_test.py` (`--expect-fail` proves it fails on the
legacy path).

Text whose only markup is `\![...]` goes to the FE as it is (2026-12-05), with
the escape written the way the engine writes it (`\\\\![...]`). The FE reads SPR
itself: the stress digits mark the vowel after each, syllable dots are ignored
(it draws its own boundaries), and the word gets accent and phrasing like any
other. Vendor 3.0.5 renders `in \![1lu.0i.2vIl] has` byte-identical to `in
Louisville has`. `SPFY_SPR_LEGACY=1` restores the spliced path, which dropped
bare stress digits (`l1u0iv2Il`) and made the text before an SPR word its own
sentence.

When the host lets SAPI parse the XML (`SPF_IS_XML`, which most hosts do),
the markup never reaches the translator above: SAPI cuts the text at every
tag that changes the voice state and hands the engine one fragment per piece.
Until 2026-10-23 the SAPI DLLs spoke each fragment as its own utterance, so
`<volume level="0">A...</volume>The National Weather Service ...` made "The
National Weather Service" a fresh sentence (its audio was sample-identical to
the sentence spoken alone), and `in <volume level="40">Paducah</volume> has`
closed "in" as a sentence of its own. Consecutive Speak / SpellOut fragments
that share the rate and pitch are now one synth call: their texts are joined
with spaces and each fragment's volume becomes an inline `\!vp`
(`src/sapi/sapi_frag_merge.h`, used by both DLLs). Word and sentence events
are mapped back to each fragment's own source offset. A rate or pitch change,
`SilenceMSecs`, `<silence>`, `<bookmark>` and phoneme fragments still end the
run. `SPFY_SAPI_NO_MERGE=1` restores fragment-by-fragment synthesis.

The empty form (`<rate absspeed="-5"/>`) lasts until the enclosing element
closes, as SAPI specifies. Every element now restores rate, pitch, volume,
spelling and emphasis on close, not just the ones it set.

XML comments, `<?xml?>`, CDATA and entities (`&amp;`, `&#233;`, `&#xE9;`) are
handled. Malformed input degrades to "strip the markup, keep the text" rather
than failing, so a half-pasted document still speaks.

`SPFY_NO_SSML=1` turns the whole pass off, for text that legitimately contains
something shaped like an SSML element. `SPFY_SSML_DUMP=1` prints the translated
text and the resulting DSP spans.

### Inline `\!` tags

Accepted in plain text on the `spfy_synth` path, alongside the FE's own escapes:

| Tag | Effect |
|---|---|
| `\![SPR ...]` | inline phoneme escape, passed to the FE (which reads it the way the engine's does) |
| `\!pN` | pause, passed through |
| `\!vpN` / `\!vdN` | volume, percent of the port value / of the server default, from the tagged word onward. `\!vp0` is silence. Both bases are 100 here — there is no API to set either — so the two spellings are currently equivalent |
| `\!rpN` / `\!rdN` | rate as a **selection** bias, from the tagged word onward |
| `\!wpN` / `\!wdN` | rate as a **time-scale on the rendered audio** |
| `\!ppN` / `\!pdN` | pitch, percent of base F0 (100 = unchanged); selection bias plus TD-PSOLA residual |
| `\![ToBI:...]` | one-shot pitch-accent override on the next word; the bare form `[ToBI:H*]` is also accepted |
| `\!s2m` (or `\s2m`) | Speechify 2 mode for this utterance only; must lead the utterance (see [Speechify 2 mode](#speechify-2-mode)) |
| `\!s4m` (or `\s4m`) | Speechify 4 mode (deprecated) for this utterance only, and start of the utterance only |

`\!vp`, `\!rp`, `\!wp` and `\!pp` are stateful by design: they apply from where
they appear to the end of the utterance. Use `\!vpr`, `\!rpr`, `\!wpr` and
`\!ppr` to reset.

A space between the tag and its value (`\!vp 50`) and a value fused to the
next word (`\!vp50Hello`) are both accepted. Neither is the intended spelling,
but rejecting them was worse than either reading: the tag fell through to the
generic `\!`-swallow, which speaks the number in the first case and deletes the
word in the second — both of which look like "the tag does nothing".

⚠ Volume is applied as a per-unit gain **before** the WSOLA push, not at the
sink, and that has one measurable consequence. For any gain at or below 1.0 it
is invisible: scaling both arms of an unnormalised correlation cannot move its
argmax, and `\!vp50` is sample-for-sample the untagged render halved. Two cases
escape that. Above 1.0 the scaled buffer clips, and clipping *does* move the lag
search — `<prosody volume="x-loud">` comes out 64 samples longer than the same
text untagged. At exactly 0 the search runs on silence and ties, which is why
`volume="silent"` is 686 samples longer. The audio is right in both; only the
length moves.

It does **not** affect selection. USel runs to completion before a single
sample is decoded, and the gain touches decoded PCM only; the chosen path is
bit-identical at `\!vp0`, `\!vp10`, `\!vp50`, `\!vp200` and `\!vp400`, on a
dump that moves when one character of the text changes.

Pre-WSOLA is also what makes a *mid-utterance* volume change work. Every unit
boundary is a Hann crossfade that sums the previous chunk's windowed tail with
the new chunk's windowed head, so the samples at a join belong to **both**
units. Scaling each unit before the push means the join blends `g1*prev` with
`g2*next` and the gain ramps across the same ~5.6 ms window the audio does —
measured on `Hello world \!vp50 this is a test.`. A gain applied after the
push has no per-unit samples left to work on at a join: it has to pick one
value for the blended region and step at its edge.

So the placement is right for everything except the two shape-breaking cases
above. The fix for those is not to move the gain wholesale but to **split it**:
push at `min(g, 1)` — shape-preserving, exact boundaries, byte-identical to
today for every attenuation — and hand the remainder (the >1 excess, or the
mute at 0) to a sink-side span. Not done.

### `\!rp` and `\!rd`, speaking rate

`\!rpN` sets the rate to N percent of the port value, `\!rdN` to N percent of
the server default, and `\!rpr` / `\!rdr` reset to those values. Legal range is
33 to 300, per the User's Guide p.82. Duration comes out at about **100/N**:

| | `\!rp33` | `\!rp50` | `\!rp75` | `\!rp150` | `\!rp200` | `\!rp300` |
|---|---|---|---|---|---|---|
| ideal 100/N | 3.030 | 2.000 | 1.333 | 0.667 | 0.500 | 0.333 |
| vendor engine | 2.991 | 1.969 | 1.317 | 0.675 | 0.506 | 0.328 |
| spfy | 2.902 | 1.942 | 1.297 | 0.648 | 0.488 | 0.329 |

Measured on "The national weather service has issued a warning.", vendor on tom
and spfy on CRS Tom (a voice since retired), each relative to its own untagged
render.

#### How it works, and why it is not a selection bias

The engine does **not** move the rate by picking different recordings; it
time-scales each selected unit inside the WSOLA join. `FUN_08ee2960` rewrites
the target the moment rate is armed, and the two branches differ:

```
factor = 100.0f / rate_level
pau:   target = factor * target      (the duration model's target)
else:  target = natural * factor     (the unit's OWN length)
```

So for a **non-pause** unit the duration model is not consulted at all — the
unit is stretched onto its own natural length times 100/N, which makes the
scale the constant N/100. Only **pauses** go through the duration target. Two
further details matter and both are reproduced here:

- **Plosives are never stretched.** `FUN_08ee15a0` classifies a label as a stop
  or affricate (`p b t d k g`, `ch`, `jh` — explicitly *not* `pau`, `dh`, `th`),
  and a unit that would be *lengthened* passes through at its natural length
  instead. Compression is still allowed, so the guard is one-sided. This is why
  the engine's slow speech does not smear the way a flat time-scale does.
- **Pauses always scale**, including an explicit `\!p`. `pau` is excluded from
  that guard twice over. A `\!p500` at `\!rp50` comes out 2.00x longer here
  against the vendor's 2.04x.

`\!rp` also **arms** target-matching for the whole utterance. Without any rate
tag the engine plays every unit at its natural length and never consults the
duration targets at all, so a rate tag changes the audio even when it asks for
no change: `\!rp100` and `\!rpr` both render differently from no tag, while
`\!vp100` is byte-identical. spfy matches that, which is also why the parity
gate still reads 221/221 byte-identical — nothing without a rate tag moves.

> ⚠ `\!rp` used to bias the CART duration target and hope selection delivered.
> It cannot: selection saturates near +9% in the slow direction, so `\!rp50`
> stretched by 1.08x instead of 2x. That was spfy's bug, not the tag's meaning.

#### `\!wp`, the literal escape hatch

`\!wp` is a flat WSOLA time-scale on the rendered audio, with no plosive guard
and no target matching. It takes any factor you ask for and is the right tool
when you want an exact duration rather than a natural-sounding one. It is not
an engine tag — the engine has no equivalent — so reach for `\!rp` first.

SSML `<prosody rate>` maps to `\!rp`. `SPFY_RATE` is unchanged and is still
`\!wp` applied to the whole utterance at once.

`\!pp` splits the same way without asking: it biases selection as far as the
corpus reaches (`spfy_synth_split_pitch`, +1.5 / -2.0 st on tom) and TD-PSOLA
covers the rest. Selection alone delivers +2.43 st of a requested +6 and only
+0.82 st of a requested -6; with the residual it is +5.21 and -6.28.

### The `\![ToBI:...]` accents

Every pitch accent the engine understands is reachable from the tag, and each
name means exactly what it means when the front end assigns it. The tag and the
FE share one table, so they cannot drift apart.

| Tag | Height bias | Notes |
|---|---|---|
| `\![ToBI:H*]` | 0 | the plain high accent; what the FE picks for most content words |
| `\![ToBI:L+H*]` | +2 | the highest accent available |
| `\![ToBI:!H*]` | -2 | downstepped high |
| `\![ToBI:H+!H*]` | -2 | identical in effect to `!H*` |
| `\![ToBI:L*+H]` | -3 | |
| `\![ToBI:L*]` | -5 | the lowest accent available |
| `\![ToBI:0]` or `\![ToBI:NONE]` | - | suppress the FE's accent entirely |

The bias is height, not timing. `L+H*` makes the accent taller; it does not move
where the peak sits. To move the peak later or earlier use
`SPFY_PROSODY_ALIGN_MS` (default -25; negative is earlier), but that is a global
setting, not per-word.

Boundary tones (`L-L%`, `L-H%`, `H-H%`) are not settable from this tag. They
live on a different channel, per syllable, from the FE, feeding both the f0tr
CART and the phrase-final fall rather than the per-word accent. An unrecognised
tag body is deliberately left in the text and spoken, so a typo is immediately
obvious rather than silently doing nothing.

### SAPI feature map

| Tag / state | Implementation |
|---|---|
| `<voice>` | SAPI CLSID switch, handled by the SAPI runtime |
| `<prosody rate>` | WSOLA frame-based time-stretch (post-process) |
| `<prosody pitch>` | Hybrid: corpus selection bias (about +/-1.5 to +/-2 st on Tom) plus TD-PSOLA for the residual |
| `<prosody volume>` | Fragments SAPI merges into one call carry it as an inline `\!vp`, applied per unit before WSOLA (see above); an unmerged fragment's volume is a per-sample gain in the sink |
| `<break time>` | Zero-sample silence emit |
| `<mark name>` | `SPEI_TTS_BOOKMARK` event |
| `<phoneme alphabet ph>` | SAPI phone IDs to ARPAbet to SPR to inline FE escape |
| `<pron sym>` (SAPI XML) | Same path as `<phoneme>` |
| Word / sentence / bookmark boundaries | `SPEI_*` events with byte-accurate `ullAudioStreamOffset` |
| Host rate slider (`ISpVoice::SetRate`) | `ISpTTSEngineSite::GetRate()`, summed with `SPVSTATE.RateAdj` |
| Host volume slider (`ISpVoice::SetVolume`) | `ISpTTSEngineSite::GetVolume()`, multiplied with `SPVSTATE.Volume`. SAPI does **not** apply this for you — until the call existed the slider was inert, measured as byte-identical output at host volume 100 and 30 while `<volume level="30">` on the same harness gave exactly 0.30x |

For pitch specifically: when the requested shift fits Tom's recorded F0 range
(roughly -2 to +1.5 semitones around a 118 Hz median) it is handled entirely by
biasing the F0 target the Viterbi matches against, with no DSP. Past that the
selector hits the corpus ceiling and TD-PSOLA covers the residual.

### Hosts that split on `\!`

Balabolka does not pass tagged text through in one piece. It splits on `\!` and
issues the pieces as separate `Speak()` calls, so

```text
\!s4m \![ToBI:H*]This is a radar indicated threat.
```

reaches the engine as `"\!s4m \!"` and then `"[ToBI:H*]This is..."`, captured
with `SPFY_SAPI_DEBUG=1` in `%TEMP%\_sapi_dbg.log`. Three consequences, all
handled:

* **A tag cut in half is rejoined.** The engine keys on the split's signature, a
  Speak call ending in a dangling `\!`, drops it from that utterance and puts it
  back on the front of the next. That reconstructs the original text, so every
  tag then takes its normal path. Verified on `\![ToBI:]`, `\![SPR]`, `\!vp` and
  `\!rp`: the split form renders byte-identical to the unsplit one, and a second
  half arriving with no dangling predecessor is left alone. Keyed on the
  signature rather than on which tag it is, because which tags a host chops is
  not predictable: `\!vp` and `\![SPR]` are cut where `\!rp` is not.
* **`[ToBI:...]` is also accepted without the `\!`**, as a belt-and-braces path
  for a host that drops the prefix outright rather than splitting.
* **A tag with no words after it is held for the next utterance.** `"\!s4m \!"`
  has nothing to say, so scoping the mode to it would switch it off before the
  sentence arrived. It is spent on the next utterance that has words, then
  restored, so it still does not leak beyond that.

---

## Speechify 2 mode

Speechify 2 mode speaks a voice with its learned model of the lost Speechify
2.1.5 unit selector, the engine NOAA Weather Radio ran. The front end, the
voice files and the audio path stay 3.0.5's; only the choice of units changes.
It is off by default, and with it off the output is byte-identical to 3.0.5.
Background, and what the models are: [SPEECHIFY_2_FINDINGS.md](SPEECHIFY_2_FINDINGS.md).

```sh
spfy_synth -2 tomnoaa "This is a radar indicated threat." out.wav
spfy_synth -2 --16k crysmara "Highs in the lower 60s." out16.wav
spfy_synth tomnoaa '\!s2m This is a radar indicated threat.' out.wav
```

(Single quotes keep the shell away from the `!`.)

### Voices with a model

| voice | model | phrase rules |
|---|---|---|
| TomNOAA | `en-US/tomnoaa/tomnoaa.s215` | `tomnoaa.s2r` |
| CrysMara | `en-US/crysmara/crysmara.s215` | `crysmara.s2r` |

The models are Git LFS objects (see [Quickstart](#quickstart)); the `voices`
release zips include them. Any other voice has no model (see below).

### Switching it on and off

- `-2` or `--s2m`: for the whole run. `SPFY_2_MODE=1` does the same for callers
  that cannot pass flags.
- A file named `.s2m-enable` in the voice folder: the voice turns the mode on by
  itself, in the CLI, the GUI and both SAPI DLLs. It is a local switch: it is not
  in git and not in the voice zips, so create it yourself (`touch
  en-US/tomnoaa/.s2m-enable`).
- `\!s2m` (or `\s2m`) leading the text: for that one utterance, like `\!s4m`.
  Leading whitespace is fine; anywhere else the tag is read out loud. It may
  come before or after a leading `\!s4m`. A tag with no words after it (a SAPI
  host that split the text) is kept for the next utterance that has words.
- The GUI's **Speechify 2 mode** checkbox, enabled only for a voice with a
  model. It starts from the voice's `.s2m-enable` and is remembered per voice.
- `--no-s2m` forces the mode off: it ignores `.s2m-enable` and `\!s2m`.
  `SPFY_2_MODE=0` ignores `.s2m-enable`, but a leading `\!s2m` still turns the
  mode on for its utterance.

In SAPI, a voice in the mode speaks from its 16 kHz bank (`<voice>16.vdb`) when
it has one. On the command line the rate is chosen separately, with `--16k`.

### What it loads

- `<voice>.s215` beside the VIN: the model. `SPFY_S215_MODEL=<file>` loads
  another file instead, and also runs the selector without the mode being on.
- `<voice>.s2r` beside the VIN: phrase rules, text rewrites applied before the
  front end, mostly pauses 2.1.5 made on air that 3.0.5 does not. They apply
  only while a model is speaking. `SPFY_S2M_RULES=<file>` loads another file;
  `SPFY_S215_NO_S2R=1` turns them off.
- `SPFY_S215_THREADS=N`: worker threads for the selector (default: the number
  of CPUs, at most 16; `1` is single-threaded). It is read with `getenv()`, so
  a SAPI host must have it set before the host starts.

Each utterance takes two passes. The stock 3.0.5 search runs once into a sink
that discards the audio, to collect the duration and pitch targets the voice's
own trees give each half-phone. The selector then picks a unit for every
half-phone, and the audible pass plays those picks. When the front end and the
engine disagree on the number of sounds, that utterance is spoken by the stock
search; the trace stream's `s2m_info` event says so (`fallback`).

### When a voice has no usable model

The mode was asked for, but the model is missing, cannot be loaded, or was
built for a voice with a different number of units:

- **CLI:** spfy says why once on stderr, `Speechify 2 mode: this voice has no
  model (.../tom.s215 not found); the 3.0.5 selector speaks instead`, speaks
  with the 3.0.5 selector and exits 0.
- **CLI with `SPFY_S2M_ERROR_FILE=<file>`:** the reason is written to that
  file, nothing is spoken and the exit code is 3. The GUI and the 64-bit SAPI
  DLL set this, so they can show the reason instead of silently speaking 3.0.5.
- **SAPI:** nothing is spoken, and a message box gives the reason, once per
  reason per process. `SPFY_SAPI_NO_MSGBOX=1` suppresses the box for unattended
  hosts.

### Tracing and tuning

`spfy_synth_trace --trace-stream` emits `s2m_slot`, `s2m_path`, `s2m_props`
and `s2m_info` events for the selector's plan; see
[The trace stream](#the-trace-stream). The model's weights can be overridden
for research (`SPFY_S215_W` and others) and its choices dumped; those
variables are listed under
[Appendix: other environment variables](#appendix-other-environment-variables).

---

## Speechify 4 mode (deprecated)

Speechify 4 mode is deprecated: it is still compiled in and still works, but it
is no longer developed, and the premise behind it (that NOAA Weather Radio ran
an unreleased "Speechify 4") turned out to be wrong; see
[SPEECHIFY_2_FINDINGS.md](SPEECHIFY_2_FINDINGS.md). Its measurements and design
notes are in [SPEECHIFY_4_FINDINGS.md](SPEECHIFY_4_FINDINGS.md).

Speechify 3.0.5 performs no pitch modification at all. S4 mode adds a stage
3.0.5 never had: a target F0 contour from the front end's accent marks, applied
to the chosen units by LP-PSOLA on pitch marks measured from the voice's own
audio. It is off by default and everything it touches is identity when off.

```cmd
spfy_synth.exe --s4 tom "This is a radar indicated threat." out.wav
```

- `--s4` or `-4`, or `SPFY_4_MODE=1`, for the whole run. `--no-s4` forces it
  off, beating both the variable and the tag.
- `\!s4m` (or `\s4m`) at the very start of the utterance, for SAPI hosts that
  can only pass text: that utterance only. Every variable the mode writes is
  saved and restored around it. A tag anywhere else is read out loud, and
  `\s4model` is a word, not a tag.
- It needs `<voice>8.pmindex` and `<voice>8.pmdata` beside the VDB (the stem
  comes from the VDB path, `tom8.vdb` gives `tom8`), or `SPFY_PROSODY_PM`. Tom
  and TomNOAA ship with marks.
- The mode only sets environment defaults, the `SPFY4_*` `#define`s at the top
  of `spfy/src/cli/spfy_synth.c`, so any variable you set yourself wins:
  `SPFY_4_MODE=1 SPFY_PROSODY_DECL_ST=-3 spfy_synth ...`. The stage's variables
  are under [Prosody stage](#prosody-stage).

---

## Setting environment variables

Every knob below is an environment variable. The three shells differ enough to
be worth stating once.

**cmd.exe.** `set` persists for the rest of the session; use a subshell or
`set VAR=` to clear it.

```cmd
set SPFY_4_MODE=1
spfy_synth.exe ...
set SPFY_4_MODE=
```

**PowerShell.** `$env:` assignment, and `Remove-Item` to clear. Note that `set`
is an alias for `Set-Variable` here and will not set an environment variable.

```powershell
$env:SPFY_4_MODE = "1"
& spfy_synth.exe ...
Remove-Item Env:\SPFY_4_MODE
```

**bash / zsh.** Prefix the command to scope the variable to that one run, which
is almost always what you want:

```sh
SPFY_4_MODE=1 SPFY_PROSODY_DECL_ST=-3 spfy_synth ...
```

A stale exported `SPFY_*` variable is the most common cause of "it worked
yesterday". The parity gate runs in a cleaned environment for exactly this
reason; if you are chasing a mismatch, clear your `SPFY_*` variables first.

---

## Parity gate

`master_spfy_parity.py` is the single gate: it audits selection and compares the
rendered samples in one run.

```sh
python spfy/test/oracle/master_spfy_parity.py \
  --exe build-linux32/src/cli/spfy_synth
```

```powershell
python spfy\test\oracle\master_spfy_parity.py `
  --exe C:\tmp\spfy_build32\src\cli\spfy_synth.exe
```

Without `--voice` it audits Tom. `--all-voices` audits every voice folder with
a complete 8 kHz trio and prints a per-voice summary like the one at the top of
this file; it already includes Tom, so there is no need to run the gate twice.
Each voice follows its language's corpus (`corpus.jsonl`, `corpus_es_MX.jsonl`,
`corpus_fr_CA.jsonl`) automatically. `--allow-missing-traces` audits what it
can when a voice's traces are incomplete, rather than refusing outright.

What comes with the repository, and what does not:

- **The corpora and the audio answer key are tracked.** `spfy/test/oracle/engine_ref/`
  holds the original engine's renders of every corpus phrase, Tom's at the top
  level and one folder per other voice (WAVs through Git LFS). Voices that are
  no longer in the repo are left out.
- **The selection answer keys are not.** `traces_master*/` (Frida captures from
  the original engine, about 1.2 GB) stay on the maintainer's machine. Without
  them, use `--audio-only`, which measures `BYTE-IDENTICAL` alone;
  `--all-voices` does that by itself for a voice with no traces, and says so.

Exit code is 0 only when everything measured matched; 1 is a mismatch and 2 is a
missing or broken answer key.

The metric lines narrow from inputs to output, and each can pass while the next
fails. `PATH UID` once read 100% while the audio gate was failing. Read
`BYTE-IDENTICAL`; the rest tell you where a regression is, not whether one
exists.

`BYTE-IDENTICAL` compares against `engine_ref/`. With the original engine
running (`bin/Speechify`, see [README.md](README.md)) the gate re-renders a
missing or stale reference through `bin/spfy_dumpwav`; without it, it uses the
tracked WAVs and says they were not re-verified. `--no-audio` skips the stage,
but the selection metrics alone do not imply the audio matches.

Any engine change must leave `--all-voices` exiting 0: 221/221 on each en-US
SpeechWorks voice, 100/100 on each es-MX and fr-CA one. Every feature described
in this file is environment-gated with an identity default specifically so that
stays true.

The gate's audio stage strips `SPFY_*` from the child environment by design, so
a change hidden behind an env switch cannot be scored through it. There is no
`env_bytes.py`; use `spfy/test/oracle/vendor_env_ab.py`, which renders text
files under several `SPFY_*` environments and byte-compares each against a
reference WAV (set `SYNTH` at its top to your build first):

```sh
python spfy/test/oracle/vendor_env_ab.py en-US/tom "base=" "rev=SPFY_ZERO_DUR_SKIP=1" \
  -- text.txt:spfy/test/oracle/engine_ref/text_001.wav
```

The corpus text for an id is in `corpus.jsonl`.

---

## Architecture

```text
  text
   |
   v
+--------------------------------------+
| FE host (host_emu x86 interpreter)   |
|   Runs SWIttsFe-en-US.dll (32-bit)   |
|   Same on every platform and arch    |
+--------------------------------------+
   |  tagged FE output
   v
+--------------------------------------+
| Slot builder (build_graph + link)    |
|   Phrase / Word / Syl / Halfphone    |
+--------------------------------------+
   |
   v
+--------------------------------------+
| Unit selection (Viterbi DP)          |
|   PRSL pool query                    |
|   Per-cand TC (D/F0/SP/S/FLAG)       |
|   Anchor scoring (multi-unit spans)  |
|   Same-recording adjacency join cost |
|   HP histogram prune                 |
+--------------------------------------+
   |  chosen UID path
   v
+--------------------------------------+
| Prosody stage   OPTIONAL, off        |   <-- not in 3.0.5
|   F0 contour from the FE's ToBI marks|
|   LP-PSOLA (S4 default) or TD-PSOLA  |
|   on the VDB's own pitch marks;      |
|   duration untouched                 |
+--------------------------------------+
   |
   v
+--------------------------------------+
| WSOLA streamer                       |
|   Engine UID-batching                |
|   NCC lag search, Hann-windowed OLA  |
|   Optional whole-utterance rate      |
+--------------------------------------+
   |
   v
  WAV
```

The unit-selection scoring stack (D/F0/SP/S target costs, join cost, anchor
cost, HP prune) is bit-for-bit engine-faithful. The WSOLA streamer matches the
engine's "Plain WSOLA" mode, the path every voice here uses; the engine's PSOLA
branch is dead code for all of them.

Both stages are byte-exact rather than merely close. On the synthesis side that
meant reproducing the engine's per-phrase emission arithmetic (each phrase's
first push emits a `hop` prologue before its body; a zero-duration unit is still
a unit and still gets its crossfade) and its lag search's mixed precision: the
correlation accumulates in 80-bit x87 registers while the incumbent best is
stored as a float32, so two lags that tie in float32 need not tie in the
comparison the engine actually makes.

The prosody stage sits between selection and WSOLA and is the one box in that
diagram the original engine does not have.

---

## Env knobs

### Update check

```text
SPFY_NO_UPDATE_CHECK=1        no automatic check anywhere, SAPI included
SPFY_UPDATE_URL=<url>         manifest to poll; file:// works, which is how
                              the whole path is tested without a server
SPFY_UPDATE_INTERVAL_DAYS=N   override the stored interval (0 = every run)
SPFY_UPDATE_TIMEOUT=N         seconds for the whole transfer (5 inline in
                              spfy_synth, 20 in the detached helper)
SPFY_VOICE_DIR=<path>         where voices are searched for and installed
```

### Speechify 2 mode

```text
SPFY_2_MODE=1                 on for the run (as -2); =0 ignores .s2m-enable
SPFY_S215_MODEL=<file>        the model to load instead of <voice>.s215
SPFY_S2M_RULES=<file>         the phrase rules to load instead of <voice>.s2r
SPFY_S215_NO_S2R=1            no phrase rules
SPFY_S215_THREADS=N           selector threads (default: CPUs, at most 16)
```

See [Speechify 2 mode](#speechify-2-mode).

### Speechify 4 mode (deprecated)

```text
SPFY_4_MODE=1                 the whole recipe: accents on, the 95 Hz floor
                              with a 1 st knee, and no contour declination or
                              phrase-final fall
```

### Prosody stage

Only consulted when the stage is on. Every default is identity.

```text
SPFY_PROSODY_STAGE=1          master switch
SPFY_PROSODY_PM=<stem>        pitch-mark stem (<stem>.pmindex/.pmdata)

# Contour shape
SPFY_PROSODY_DECL_ST=N        declination over the phrase, semitones (-2).
                              A fixed SPAN, so its slope depends on how long
                              the phrase happens to be
SPFY_PROSODY_DECL_RATE_ST_S=N declination as semitones PER SECOND, so slope
                              does not depend on phrase length. Non-zero
                              overrides DECL_ST. 0 in S4 mode
SPFY_PROSODY_DECL_MAX_ST=N    bound on the span the rate may produce (6.0,
                              4.0 in S4 mode; 0 = unbounded)
SPFY_PROSODY_DECL_SHAPE=K     ramp exponent, st = decl * u^K  (1.0 = straight)
SPFY_PROSODY_ACCENT_ST=N      pitch-accent height (3.0)
SPFY_PROSODY_DOWNSTEP=F       each accent as a fraction of the last (0.70)
SPFY_PROSODY_DOWNSTEP_FLOOR=F floor under that decay (0.30; 1.0 in S4 mode,
                              i.e. no downstep decay at all)
SPFY_PROSODY_NUCLEAR=F        scale the FINAL accent separately (-1 = off)
SPFY_PROSODY_FALL_ST=N        phrase-final fall (2.57; 0 in S4 mode, because
                              the selected units already carry one)
SPFY_PROSODY_VALLEY_ST=N      low target between grouped accents (0 = off)
SPFY_PROSODY_WIDTH_MS=N       accent bump width (90)
SPFY_PROSODY_ALIGN_MS=N       accent peak alignment, negative = earlier (-25;
                              0 in S4 mode)
SPFY_PROSODY_ZEROMEAN=F       fraction of the contour mean removed (1.0)
SPFY_PROSODY_ZEROMEAN_ACC=F   same, for accents and fall separately
SPFY_PROSODY_LEVEL_ST=N       flat offset applied after zero-meaning

# Where it lands
SPFY_PROSODY_ABSOLUTE=F       0 = ride each unit's own pitch, 1 = impose base_hz
SPFY_PROSODY_BASE_HZ=N        the absolute reference, when ABSOLUTE > 0
SPFY_PROSODY_MAX_ST=N         limit on the shift applied to any mark (4.0;
                              12 in S4 mode, which is also the accepted
                              ceiling)
SPFY_PROSODY_F0_FLOOR_HZ=N    soft absolute floor on realised F0 (0 = off)
SPFY_PROSODY_F0_CEIL_HZ=N     soft absolute ceiling  (0 = off)
SPFY_PROSODY_F0_KNEE_ST=N     compression depth past either bound (2.0)

# How the pitch change is realised
SPFY_PSOLA_METHOD=lp|td       lp = LP-PSOLA, the grain walk runs on the LP
                              residual and formants are rebuilt afterwards
                              (S4 mode default). td = plain TD-PSOLA
SPFY_PSOLA_SMOOTH=N           0 = whole-sample grain placement (the original)
                              1 = sub-sample placement (S4 mode default)
                              2 = 1, plus blending of adjacent grains
SPFY_PROSODY_MAX_UP_ST=N      separate ceiling for UPWARD shifts (0 = same as
                              MAX_ST). Up and down are not the same operation
SPFY_PROSODY_DEADZONE_ST=N    smoothly suppress shifts below N semitones, which
                              cost artifact and buy little prosody (0 = off)
SPFY_PSOLA_LP_STATS=1         report per unit whether LP ran or fell back

# Selection (opt-in, see the warning below)
SPFY_PROSODY_RESELECT=1       post-Viterbi F0-aware substitution
SPFY_PROSODY_RESELECT_BAND=1  target the landing BAND rather than a point
SPFY_PROSODY_RESELECT_BAND_LO=N    lower band bound, Hz (default: F0_FLOOR_HZ)
SPFY_PROSODY_RESELECT_BAND_HI=N    upper band bound, Hz (default: F0_CEIL_HZ)
SPFY_PROSODY_RESELECT_CROSS=N cost of leaving the neighbour's recording (2.0)

# Diagnostics
SPFY_PROSODY_MARK_DUMP=1      one line per pitch mark: uid, period, ratio,
                              output-sample anchor, target, and why
SPFY_PROSODY_SLOT_DUMP=1      per slot: uid, unit F0, contour st, landing Hz
SPFY_PROSODY_WARP_DUMP=1      per unit: requested vs applied shift
SPFY_PROSODY_F0_TABLE=<path>  every unit's F0 + recording + class
SPFY_PSOLA_GRAIN_DUMP=<path>  one line per synthesis grain (position, source
                              mark, window, ratio, sub-sample offset) plus a
                              per-unit coverage summary
SPFY_SP_TARGET_DUMP=1         per half-phone CART prosodic-position target
SPFY_SP_OVERRIDE=<spec>       force that target: half-phone index, then the
                              five values, `-` keeps one, `;` between
                              entries, e.g. 2:-,-,-,2,-;3:-,-,-,2,-
                              (indices as in SPFY_SP_TARGET_DUMP)
SPFY_ETAG_DUMP=1              inline-tag resolver output + per-word map, only
                              for text with `\!` tags (SPFY_ETAGS_DUMP, in
                              the appendix, prints every utterance)
```

`SPFY_PSOLA_SMOOTH=2` is a judgment call, not a defect fix. Level 1 removes a
measured error; level 2 blends each grain with its neighbour to break up the
exact repeats that pitch-raising produces, which trades a little buzz for a
little smearing. Nobody has shown it is better. Listen before using it.

`SPFY_PROSODY_RESELECT` changes which units are chosen. Both variants were
measured: the band form cuts the work the F0 knee has to do by about 27% using
only same-recording joins, but was judged by ear to add a slight microstutter,
and the permissive form (freely crossing recordings) audibly damages some words.
It is off by default and stays that way.

### Rate and pacing

```text
SPFY_RATE=F                   whole-utterance time-scale, applied AFTER
                              selection. >1 faster, <1 slower. Cannot change
                              which units are picked. 1.0 = pass-through
SPFY_INTERWORD_MS=N           inter-word silence (0 = engine-faithful)
SPFY_INTERWORD_FLOOR=N        dither level in those gaps (24)
SPFY_GAP_FADE_MS=N            crossfade width across an inserted gap (28)
SPFY_INTERPHRASE_MS=N         N ms of silence between phrases (0..500, 0 =
                              off); a longer \!pN at that point wins
SPFY_PAUSE_SCALE=F            multiply each phrase's leading and trailing
                              pause (0..8, default 1; result capped at 2 s)
SPFY_PAUSE_EXTRA_MS=N         add N ms (may be negative) to both of them
SPFY_PAUSE_LEAD_EXTRA_MS=N    add N ms to the leading pause only
SPFY_PAUSE_TRAIL_EXTRA_MS=N   add N ms to the trailing pause only
```

The `SPFY_PAUSE_*` knobs touch only phrase-edge pauses, never an inline
`\!pN`, and do nothing while a rate tag (`\!rp` / `\!rd`) is active or with
`SPFY_PAU_FULL_DUR=1`. All of them are identity at their defaults.

### SSML

```text
SPFY_NO_SSML=1                skip the SSML translation pass entirely
SPFY_SSML_DUMP=1              print the translated text and the DSP spans
```

### Diagnostics

```text
SPFY_VERBOSE=1                full pipeline chatter (same as -v)
SPFY_SYNTH_DEBUG=1            per-half-phone JSON: ctx, sp, q5, durt/f0tr
                              mean+var, pool_n, cands. This is the line the
                              parity gate reads
SPFY_FULL_POOL_DUMP=1         emit the WHOLE candidate pool on that line
                              instead of the first 16. Mandatory for any
                              pool-membership question: the cap is a display
                              limit and pool_n reports the truth, so without
                              this a big pool reads as a 16-entry one
SPFY_TRACE_UNITS=1            per-push unit info to stderr
SPFY_WSOLA_VERBOSE=1          per-push lag + NCC diagnostic
SPFY_WSOLA_TRACE=1            per-WSOLA-push [wsolau]/[wsolat]/[wsolask]:
                              uid, run length and pau resizes, then the push's
                              OUTPUT SPAN, lag, pre, content, buf_n and
                              read/stop cursors, plus a line for any slot the
                              concat loop skipped. The output span is what
                              maps a first-differing sample onto one join
SPFY_WSOLA_DUMP_JOIN=<path>   append every join's two inputs as binary records
                              ("SWJ1", 9x u32 header, then hist_n + buf_n
                              int16). Lets the engine's chosen lag be SOLVED
                              for offline, by trying every candidate against
                              the reference, instead of inferred from a
                              length delta
SPFY_DEBUG_MISMATCH=1         per-slot chosen-vs-best diff dump
SPFY_DUMP_PATH=1              the DAG path (slot -> uid, kinds, pred/cand
                              counts) plus `hp N: uid=U` per half-phone
SPFY_PATH_DUMP=1              chosen UID per slot, one JSON line per phrase
SPFY_TC_DUMP=1                per-slot target costs, post-scorer/pre-prune
SPFY_JOIN_DUMP=1              per-edge join cost
SPFY_UID_DUMP=<path>|-        NDJSON: candidate pool, pick, and emit position
SPFY_UID_OVERRIDE=<path>      force specific units in, to hear a hypothesis
SPFY_WORD_EVENTS_FILE=<path>  word-event sidecar TSV (64-bit SAPI shim)
SPFY_HOST_TRACE=1             PE loader phase markers + TIB install info
SPFY_TRACE_TOP=<n>            candidates per half-phone in the trace stream's
                              s2m_slot events (default 20)
```

`SPFY_JOIN_DUMP` and `SPFY_TC_DUMP` write to stderr. Parse merged output or
every edge reads as absent.

### SAPI

```text
SPFY_SAPI_DEBUG=1             SAPI DLL log to %TEMP%\_sapi_dbg.log
                              (must be set in the CONSUMER process env)
SPFY_SAPI_PHONE_DEBUG=1       append raw pPhoneIds to %TEMP%\_sapi_phone_log.txt
SPFY_SAPI_NO_MSGBOX=1         no Speechify 2 mode error box, for unattended
                              hosts (nothing is spoken either way)
```

Internal plumbing, set by the SAPI DLLs, the GUI or the test harnesses. Do not
set these by hand:

```text
SPFY_PITCH_SEMITONES=N        the 64-bit SAPI DLL passes the host's pitch to
                              spfy_synth.exe: scales the selection F0 target
                              by 2^(N/12), +/-12; selection only, no DSP
SPFY_S2M_ERROR_FILE=<file>    Speechify 2 mode model unusable: write why to
                              <file>, speak nothing, exit 3 (GUI, 64-bit SAPI)
SPFY_PHRASE_EVENTS_FILE=<file>  "sample_offset<TAB>phrase_index" per phrase;
                              nothing in the repo sets it yet
SPFY_SAPI_VOICE_ROOT=<dir>    load the voice from <dir>\<name> instead of
                              Documents\Speechify\<lang> (test harness)
SPFY_FIRST_PHRASE_ONLY=1      speak only the first phrase (parity gate)
```

### Engine-faithfulness reverts

Kept for regression diagnosis. Each one restores a behaviour that was wrong;
setting any of them will break parity, which is the point. Every one is a no-op
unset, so the shipped path is the engine-faithful path.

Because the gate strips `SPFY_*`, score these with
`spfy/test/oracle/vendor_env_ab.py` (see [Parity gate](#parity-gate)) rather
than through the gate itself. The per-voice deltas quoted below were measured
when each fix went in, over the voices of the time (aicraig, aimara and
aimara2 have since been removed).

#### Concatenation / WSOLA

```text
SPFY_WSOLA_NO_FIRST_HOP=1     collapse a phrase's first push back into one
                              contiguous write. The engine emits `hop` samples
                              from buf[pre] and THEN starts the body at
                              pre+hop; the two coincide unless the unit is
                              shorter than 2*hop, where the collapsed form
                              emitted nothing at all      (es-MX -11 each)
SPFY_ZERO_DUR_SKIP=1          drop zero-duration units again. The engine still
                              builds their span and still emits the W blend
                              samples; only the body loop finds nothing
                                                          (javier -1)
SPFY_PAU_AVAIL_LEGACY=1       restore the guard that counted each earlier pau
                              splice twice, so the second pau in a run never
                              resized                     (jill -3)
SPFY_WSOLA_LAG_F32=1          round the lag search's accumulators to float32.
                              The engine keeps them in 80-bit x87 registers
                              and compares against a float32 incumbent, so
                              float-everywhere manufactures ties the engine
                              does not have    (jill -1, aicraig/aimara -2/-3)
SPFY_WSOLA_LEGACY=1           the old streaming OLA instead of the engine path
SPFY_WSOLA_NO_PREROLL=1       over-read after the unit instead of before it
SPFY_WSOLA_NO_OVERREAD=1      decode no look-ahead past the unit
SPFY_WSOLA_NO_SILENCE_FADE=1  hard-cut inserted gaps instead of fading
SPFY_NO_RUN_BATCH=1           revert engine UID-batching to pair-only
```

#### Selection

```text
SPFY_HP_MAX=<n>               override HALFPHONE_CAND_MAX_UNITS. The half-
                              phone histogram prune's cap is a VCF parameter
                              (config +0x48, pushed into FUN_08e88830 beside
                              THRESH and SLOPE); 50 is only the constructor
                              DEFAULT. =50 restores the old hardcoded literal
                                                          (aimara2 -8)
SPFY_NO_BOUNDARY_PIN=1        preselect the first and last half-phone of a
                              phrase instead of pinning them. The engine hands
                              those two slots exactly one unit, index 0 and
                              n_units-1, on 983 of 983 phrases across five
                              voices                      (felix: 11 slots)
SPFY_NO_PRSL_BOTH_FALLBACK=1  stop the context substitution at one side. On a
                              double miss the engine drops BOTH contexts and
                              takes the centre-class group
                                                          (aicraig/aimara -1)
SPFY_ANCHOR_NO_TAIL=1         truncate an anchor to its half-phone span again,
                              losing the units it carries beyond it
                                                          (paulina -1)
SPFY_SPR_NO_FINAL_ACCENT=1    let a phrase-final boundary tone replace the
                              pitch accent in an inline SPR literal instead of
                              riding alongside it (`.1,H*;L-L%`). Byte-neutral,
                              but costs tom and jill 12 SLOT each. Only on the
                              SPFY_SPR_LEGACY path, or when SPR is mixed with
                              `\!pN` or `<pron>`
SPFY_SPR_LEGACY=1             build `\![SPR]` words in spfy and splice them
                              between front-end runs, as before 2026-12-05.
                              By default, text whose only markup is SPR goes to
                              the front end in one pass, the way the engine
                              hands it down: it keeps the SPR's stress digits
                              (each marks the vowel after it), draws its own
                              syllable boundaries whatever the dots say, and
                              gives the word accent and phrasing like any
                              other. That is byte-identical to vendor 3.0.5 on
                              40/40 tom and 7/7 jill SPR renders (the legacy
                              path: 9/24 and 2/7), e.g. `\![l1u0iv2Il]` and
                              `\![1lu.0i.2vIl]` mid-sentence and stress swaps
                              (`\![1pR.0mIt]` / `\![0pR.1mIt]`). Also restores
                              the old Speechify 2 mode reading of escaped words,
                              which lost their first syllable's stress

SPFY_ANCHOR_PRUNE_LEGACY=1    anchor histogram prune: divide by norm+best and
                              round rather than divide by norm and truncate
SPFY_ANCHOR_NO_D_CLAMP=1      skip a candidate's tail units instead of
                              clamping the walk index at last_hp
SPFY_C7C_LEGACY=1             force the c80 run-counter branch regardless of
                              the voice's GET_RID_OF_PATH_F0
SPFY_MAX_CANDS=<n>            re-impose a preselect pool clamp (none by
                              default; the old 512 made engine candidates
                              unreachable at any cost)
SPFY_NO_PRSL_92_FALLBACK=1    disable the one-sided context substitution too
SPFY_NO_HP_PRUNE=1            disable HP histogram prune
SPFY_NO_HP_EARLY_EXIT=1       disable FUN_08e88de0 running-min early exit
SPFY_HP_EARLY_EXIT_VAL=<f>    override that early exit's slack (default is
                              HALFPHONE_CAND_PRUNE_THRESH, config +0x4c)
SPFY_HP_BIN_LROUND=1          revert HP_PRUNE truncation-binning fix
SPFY_NO_HP_PRUNE_BIN39_GUARD=1  always filter, ignoring the break-bin<39 gate
SPFY_NO_HP_SORT_UID_TIE=1     sort survivors by cost only (no uid tie-break)
SPFY_NO_UNIT_PHONE_CTX=1      stop reading q3/q4 from the unit table
SPFY_NO_ANCHOR_DURT_WALK=1    skip the anchor's durt walk entirely
SPFY_ANCHOR_VOICING_GATE=1    re-enable voicing gate in anchor init
SPFY_NO_ANCHOR_HEAD_C6C=1     revert c6c head-vs-tail anchor fix
SPFY_PAU_SKIP=1               skip uid 0 / the silence sentinel outright
SPFY_PAU_FULL_DUR=1           emit recorded pauses at full length, ignoring
                              the FE's target
```

`SPFY_ANCHOR_D_TGT_DECOMP=1` (with `SPFY_ANCHOR_D_GROUP=N`) is a research
switch, not a revert: it selects the decompiled anchor target index, which is a
net loss even with the question features correct (tom -5, paulina -2, javier -2,
felix -1). The default stays legacy.

#### Front end

```text
SPFY_PSA_SYL_FROM_RESYL=1     revert to local syllabifier (vs tree walk)
SPFY_NO_SYL_INITIAL_VOWEL=1   revert syllabifier initial-vowel fix
SPFY_FE_LIAISON_LEGACY=1      revert the fr-CA liaison handling
SPFY_FE_HOST_NO_LEXICAL_OVERRIDE=1   disable no-refine lexicon
```

#### Prosody stage (only meaningful when the stage is on)

```text
SPFY_PROSODY_PM_PAU=0         read `pau` units' marks as pitch (they are not)
SPFY_PROSODY_NAT_GUARD=0      stop discarding implausible pitch marks
SPFY_PROSODY_PM_LEADIN=0      treat each unit's lead-in offset as a period
```

---

## Layout

```text
spfy/
  CMakeLists.txt
  build32.bat  build_linux.sh  build_macos.sh   local builds
  build_win_cross.sh                the Windows build, cross-compiled on Linux
  build_hosted.bat                  spfy_synth_trace.exe for the visualizer
  build_sapi64.bat  build64_vb.bat  64-bit SAPI shim; 64-bit voice-builder tools
  build.bat                         x64, SPFY_FE_HOSTED=OFF: in-house front end,
                                    not engine-faithful
  build_emu.bat                     x64 with the real front-end DLL
  ci/
    build_unix.sh                   the one script every CI unix leg runs
    build_gui_linux.sh              the GUI, native or cross, same ceiling
  include/spfy/                     public C API
  gui/                              Tauri desktop app (see its own README)
  wasm/                             Emscripten target + web front end
  third_party/miniz/                vendored zip + inflate, for voice install
  tools/                            codegen, check_env_doc.py (the CI check
                                    that this file names every SPFY_* variable)
  src/
    common/       obfuscation (XOR), riff, file_io, env, log, voice_find,
                  ssml (the SSML-to-inline-tag translator)
    voice/        VIN/VDB/VCF loaders, unit/feat tables, ccos, voice_runtime
    cart/         CART evaluator (durt + f0tr)
    text_norm/    text normalisation
    g2p/          grapheme-to-phoneme
    usel/         hash, PRSL, costs (S/D/SP/F0/FLAG), build_graph, link_graph,
                  slot_ctx, anchor_score, viterbi DP; s215*.c and gbdt.c, the
                  Speechify 2 mode selector
    prosody/      pmarks, contour, psola_unit, reselect     (the S4 stage)
    vb/           voice builder (spfy_vb_build and friends)
    wsola/        ulaw, wav writer/sink, WSOLA streamer, span DSP
    dsp/          pitch_shift (TD-PSOLA), time_stretch (WSOLA frame-based)
    fe_host/      FE driver + parse
    fe_internal/  in-house FE, for A/B against the hosted one
    fe/           earlier hand-written FE stages; hosted builds link a few of
                  its files, and the stage_*.c stages compile only with
                  SPFY_FE_HOSTED=OFF
    host_emu/     x86 interpreter that runs the FE DLL on every platform
    synth/        spfy_voice_t + per-call synth library
    sapi/         Windows SAPI 5 voice DLL (32-bit + 64-bit)
    update/       update check and voice install, split so the SAPI DLL links
                  only what it needs: spfy_update_trigger (paths, state,
                  spawn) and spfy_update_core (fetch, SHA-256, manifest,
                  notify, upd_voice)
    cli/          spfy_synth, spfy_dump_voice, replay tools, and others
  test/
    oracle/    221-entry en-US corpus + 100-entry es-MX and fr-CA corpora,
               engine_ref/ answer-key WAVs (LFS), and master_spfy_parity.py,
               the gate; traces_master*/ are maintainer-local, not in git
    diff/      WAV / per-cand-total diff utilities
    unit/      C unit tests
    ssml_translate_test.py  ssml_effect_test.py   SSML gates
    pron_context_test.py   <pron> must not change its neighbours' phonemization
```

### CLIs

| CLI | Purpose |
|---|---|
| `spfy_synth` | text (or inline-SPR phonemes) to WAV; also lists and installs voices |
| `spfy_gui` | the desktop app; drives `spfy_synth` as a subprocess |
| `spfy_update` | check for a newer engine or rebuilt voices (`--status`, `--disable`, `--dismiss`) |
| `spfy_dump_voice` | introspect a VIN/VDB/VCF (units, ccos, prsl, and so on) |
| `spfy_dump_f0` | per-voice F0 byte distribution |
| `spfy_f0_flatten` | flatten a WAV's F0 to a constant, for A/B listening |
| `spfy_prosody_test` | exercise the contour model without synthesizing |
| `spfy_pitch_shift` | A/B the TD-PSOLA pitch shifter on a WAV |
| `spfy_time_stretch` | A/B the WSOLA time-stretch on a WAV |
| `spfy_concat` | (legacy) concat oracle-chosen units without WSOLA |
| `spfy_*_replay` | replay captured engine traces through the C port |

`spfy_fe_text2tagged` is no longer built: it disagreed with the engine on
48.7% of words. For the front end's tagged output, run `spfy_synth` with
`SPFY_ETAGS_DUMP=1` (or `SPFY_FE_RAW_DUMP=1`).

---

## Cost stack reference

All scoring uses long-double accumulators with a final cast to `float`, matching
MSVC 7.1 / 2003 x87 80-bit semantics.

```text
D-cost  = | (1/stddev) * (unit_mem[+0x12] - durt_mean) |^2 * DUR_WEIGHT
F0-cost = MISSING_F0_COST                                    if voicing[hp_class]==0
        = w_f0_miss                                          if stored_f0 == 0
        = | (1/stddev) * (stored_f0 - f0tr_mean) |^2 * ABS_F0_WEIGHT
SP-cost = sum(k=0..4) weight[k] * matrix[k][target_feat[k]][cand_byte[k]]
S-cost  = ccos_weight * sum(slot=0..3)
              ccos[hp_class*4+slot][s_remap[target.ctx[s]]][s_remap[cand.ctx[s]]]
FLAG    = cand.context_cost * 0.25 * 0.01
JOIN    = 0                                        if curr.uid == prev.uid + 1 && curr.flag_b
        = hash_value                               if hash hit
        = JOIN_COST_OFFSET + smooth_curve(idx)     if the voiced-join precondition is met
        = miss_offset + f0_edge_penalty            otherwise
```

The cache-miss price is not a flat `miss_offset`. `FUN_08e8b620` adds a gated
F0-edge penalty on top, fired only when
`curr.f0_end > 20 && prev.c80 < 15 && prev.c7c > 20`, and whether `prev.c80` can
ever fall below 15 is decided by the per-voice VCF flag `GET_RID_OF_PATH_F0`
(config +0x94):

```c
if (curr.f0_mid < 21) { c7c = prev.c7c;    c80 = cfg94 ? 100 : prev.c80 + 1; }
else                  { c7c = curr.f0_mid; c80 = cfg94 ? 0   : curr.f0_start; }
```

tom and felix set the flag, so their `c80` is pinned to 100 and the penalty can
never fire; a flat 1000.0 is correct for them. The es-MX voices omit it, and
there the engine charges 1000.18 where a flat 1000.0 was wrong. Reading it
per-voice is what unlocked es-MX selection parity.

Engine-truth values for Tom, from the VCF and runtime capture:

| Constant | Value |
|---|---|
| `DUR_WEIGHT` | `0.3` |
| `ABS_F0_WEIGHT` | `0.2` |
| `MISSING_F0_COST` (`w_f0_miss`) | `5.0` |
| `JOIN_COST_OFFSET` | `0.2` |
| `gate_weight` (smooth-curve) | `0.6` |
| `miss_offset` | `1000.0` |
| SP weights | `[0.05, 0.05, 0.05, 0.05, 0]` |

Notable: the VCF param `DUR_WEIGHT` scores `unit_mem[+0x12]`, which is
`f0_context`, not duration, despite the name. The engine's "duration" cost is
really scoring the unit's contextual-pitch byte against the f0tr CART
prediction.

---

## Linux build: how it works

The FE is a 32-bit Windows PE. Rather than load it natively, every platform runs
it through the `src/host_emu` x86 interpreter; the native PE loader was retired
2026-07-22. That is what lets arm64, armv7 and x86_64 all produce byte-identical
output, because no target has to execute x86 code natively.

Two ABI details cost the most time back when the loader was native, and still
document how the DLL behaves:

1. **MSVCRT `_iob` is FILE-structs-inline, not an array of pointers.** MSVCR71
   exports `_iob` as 32-byte `FILE` structs; `stdin`/`stdout`/`stderr` expand to
   `&_iob[0..2]`, pointers into that array. A pointer array runs off the end
   into BSS and `getObject(2)` starts returning garbage.
2. **`getObject` is `__cdecl`, not `__stdcall`.** Its exported thunk ends in a
   plain `ret`, so the caller cleans the stack. Misdeclaring it worked on a
   small test binary (gcc used EBP-relative locals, invariant to post-call ESP)
   and corrupted the full synth's frame, where gcc went ESP-relative. A single
   `ret` versus `ret N` tells the truth; verify against the disassembly.

`SPFY_STRICT_FP`, a CMake option (default ON, not an environment variable),
pins x87 80-bit semantics. Measured 2026-07-22: it is not
load-bearing. ARM matches bit-for-bit without it, because the selection path is
integer and the audio path is IEEE-stable.

---

## Frida hook policy

Function-entry hooks only. Mid-function `Interceptor.attach` inside
`SWIttsUSelUnitSelection`'s x87 loops destabilises the engine stochastically:
accumulated trampoline trips perturb the x87 stack and it eventually
access-violates. The same hook ran clean on 1735 probes one day and crashed at
512 the next.

If hot-path data is needed, use Frida Stalker instead, which is slower but
robust. Retired hot-path hooks are kept in `viz/frida_hooks/`; do not re-add
them to `run_frida_capture.py`'s `HOOK_JS` map without a Stalker rewrite.

---

## Reverse-engineering lessons

The bugs that took the longest:

1. **`feat.filename` is keyed by `stored_id`, not position.** Sort the `feat`
   chunk's filename entries by `stored_id` at load time. Naive positional lookup
   passes boundary tests, because first and last match by coincidence, and
   silently misroutes mid-corpus units to the wrong recordings. This was the
   dominant cause of "Tom but garbled".
2. **`unit_mem[+0x12]` is `f0_context`, not `dur_like`.** Replacing
   `cand.dur_like` with `cand.f0_context` in the D-cost doubled the aggregate
   match overnight.
3. **The four ccos candidate bytes are signed (`MOVSX`); SP/D/FLAG are unsigned
   (`MOVZX`).** Tom's silence sentinel `0xff` is `-1` in the ccos path; read as
   unsigned our score was +18.85 off, as signed it was bit-exact.
4. **`durt` scores `f0_context`; `f0tr` scores `f0_start`, not `f0_mid`; the
   `*_var` fields are precisions (1/sd), not variances.** Field names in this
   format are not to be trusted without a disassembly check.
5. **A constant that fits every voice you hold may be a DEFAULT.** The half-phone
   prune's cap was hardcoded at 50 and commented as an engine global. 50 is the
   config constructor's default (`mov [esi+0x48], 0x32`);
   `tts.voiceCfg.HALFPHONE_CAND_MAX_UNITS` overrides it, and `FUN_08e88de0`
   pushes it into the prune beside `PRUNE_THRESH` and `PRUNE_SLOPE`, two
   parameters already read from the VCF. Six of eight voices omit the key, so
   the literal looked universal. When a hardcoded number has a same-named
   `tts.voiceCfg.` string in the DLL, read the loader.
6. **Precision can be asymmetric within one comparison.** The WSOLA lag search
   accumulates in 80-bit x87 registers but stores its incumbent best as a
   float32, then compares the register against that float32. Computing in float
   throughout is not a rounding nicety: it manufactures ties the engine never
   has, and the tie-break decides the lag, which shifts every sample after it.

---

## See also

* [SPEECHIFY_2_FINDINGS.md](SPEECHIFY_2_FINDINGS.md) - Speechify 2.1.5, the
  engine NOAA Weather Radio ran, and what the Speechify 2 mode models are
* [SPEECHIFY_4_FINDINGS.md](SPEECHIFY_4_FINDINGS.md) - the deprecated
  Speechify 4 mode, kept for reference
* [en-US/README.md](en-US/README.md) - every voice, its files, and using it
  with spfy or the original engine
* [spfy/gui/README.md](spfy/gui/README.md) - the desktop app
* [viz/README.md](viz/README.md) - the visualizer and its tracers
* [AGENTS.md](AGENTS.md) - project background for contributors and agents
* [spfy/test/oracle/README.md](spfy/test/oracle/README.md) - oracle harness usage
* [spfy/test/oracle/TRACE_SCHEMA.md](spfy/test/oracle/TRACE_SCHEMA.md) - JSONL trace format
* [spfy/third_party/miniz/README.md](spfy/third_party/miniz/README.md) - why miniz is vendored
* [installer/updates/pack_voices.py](installer/updates/pack_voices.py) - builds the voice zips and the `voices.json` catalog
* [reveng/voice_cloning/tombwe/README.md](reveng/voice_cloning/tombwe/README.md) - the model behind the 16 kHz banks
* [reveng/README.md](reveng/README.md) - the reverse-engineering notes:
  [FORMATS.md](reveng/FORMATS.md) (VIN/VDB/VCF), [ENGINE.md](reveng/ENGINE.md)
  (selection, costs, WSOLA) and [HISTORY.md](reveng/HISTORY.md)

---

## Appendix: other environment variables

Every other `SPFY_*` variable the engine, the SAPI DLLs and the tools read, one
line each. None is a supported option: they exist for diagnosis and research,
and research ones may be removed. Unset is the shipped behaviour unless a line
says otherwise. A flag shown as `=1` is on when set to anything, `=0`
included. `spfy/tools/check_env_doc.py`, run in CI, fails when a variable read
in `spfy/src` is missing from this file, or when this file names one nothing
reads.

Variables read with plain `getenv()` rather than `spfy_env()` (the `SPFY_S215_*`
weights, `SPFY_S215_THREADS`, `SPFY_GBDT_PLAIN`, `SPFY_FE_DUR_SCAN`,
`SPFY_EMU_VERBOSE`, `SPFY_ESPLOG`, `SPFY_FE_RECOMP`, `SPFY_FE_RECOMP_TRACE`,
`SPFY_FE_HOST_NO_ESPR`) are not seen by a SAPI DLL when the host sets them
after it started.

### Compile options, not environment variables

- `SPFY_FE_HOSTED`: CMake option, default ON: the real front-end DLL through `src/host_emu`. OFF builds the in-house front end.
- `SPFY_STRICT_FP`: CMake option, default ON: strict x87 80-bit floating point.
- `SPFY_HAVE_UPDATE_CHECK`: compile definition on the `spfy_synth` and `spfy_synth_trace` targets: update check and voice install.
- `SPFY_TRACE`: compile definition (`=1`) that makes `spfy_synth_trace`, the build with `--trace-stream`.
- `SPFY_SYNTH_NO_MAIN`: compile definition that builds `spfy_synth.c` as a library (SAPI DLL, WASM).

### Diagnostics

All print to stderr unless a file is named.

- `SPFY_ANCHOR_D_TRACE=1`: each anchor duration-tree walk (questions, mean, var, delta).
- `SPFY_ANCHOR_COMP_UID=N`: cost components of anchors starting at unit N; narrows `SPFY_ANCHOR_D_TRACE` to that unit.
- `SPFY_ANCHOR_STATE_DUMP=1`: one JSON line per word-anchor candidate with its state words.
- `SPFY_ANCHOR_TC_DUMP_ALL=1`: one JSON line per anchor candidate: total, components or rejection reason.
- `SPFY_DAG_FWD_DUMP=1` or `=<file>`: one JSON line per Viterbi cell: uid, pre-DP cost, best predecessor, forward cost.
- `SPFY_DUMP_F0_CURVE=1`: the voice's F0 join-cost curve as one JSON line.
- `SPFY_DUMP_TREE=1`: every slot-tree node (kind, parent, children, predecessors), per phrase.
- `SPFY_FIT_SLOT_DUMP=<file>`: one line per half-phone slot: contexts, SP targets, tree means and variances, candidates.
- `SPFY_FIT_TABLES_DUMP=<dir>`: at voice load, writes `ccos.f32`, `proscost.f32`, `units.bin` and `meta.txt` into `<dir>`.
- `SPFY_HP_COMP_DUMP=1` or `=<file>`: cost components of every half-phone candidate scored (per-slot headers stay on stderr).
- `SPFY_HP_COMP_UID=N`: detailed cost breakdown for unit N.
- `SPFY_MULTI_DEBUG=1`: each phrase's word and phoneme counts.
- `SPFY_PRSL_STATS=1`: at exit, how many slots each preselection back-off rung filled (CLI only).
- `SPFY_PRUNE_DEBUG=1`: one JSON line per half-phone prune: pool size, kept, threshold, kept uids.
- `SPFY_PSA_DEBUG=1`: word and syllable anchor chunk lookups and the candidates kept.
- `SPFY_RATE_DUMP=1`: per unit, natural and rate-target durations (only while a rate tag is active).
- `SPFY_SP_STATE_DUMP=1`: per half-phone syllable, word, accent and stress, before the SP passes.
- `SPFY_TIMELINE_DUMP=1`: accent positions and the half-phone to output-sample timeline (prosody stage only).
- `SPFY_VOICING_DUMP=1`: the voicing table, one entry per half-phone class.
- `SPFY_WSOLA_FRAME_TRACE=1`: one line per time-scaled WSOLA frame (only while rate is armed).
- `SPFY_ETAGS_DUMP=1`: every utterance's text after SSML and tag resolution, plus the tagged stream on the inline-SPR / `<pron>` path. Replaces the retired `spfy_fe_text2tagged`.
- `SPFY_FE_RAW_DUMP=1`: the front-end DLL's tagged output for the raw text.
- `SPFY_FE_HOST_DEBUG=1`: parsed front-end words and phonemes (duration, stress, accent) and slot counts.
- `SPFY_FE_DUR_MODEL=1`: each phrase's lead, trail and inline pause targets from the front end's clock.
- `SPFY_FE_DUR_SCAN=1`: scan the emulated front end's memory for duration-shaped floats.
- `SPFY_FE_DUR_FIND=<ms>`: with `SPFY_FE_DUR_SCAN`, count memory values equal to `<ms>`.
- `SPFY_FE_DUR_LIST=1`: with `SPFY_FE_DUR_SCAN`, list every duration-shaped value found.
- `SPFY_EMU_VERBOSE=1`: a line when the front-end DLL boots and one per guest `exit()`.
- `SPFY_ESPLOG=1`: stack-pointer change around each emulated Win32 import call.
- `SPFY_FE_RECOMP_TRACE=<file>`: append the address of each front-end function called with no recompiled version.

### Speechify 2 mode internals

Weights of the learned selector; each only matters while a `.s215` model is speaking:

- `SPFY_S215_W=name=W,...`: override named model weights (`wE bL wU jtb jtc cw wP wJ wT wLow wLowFree wLowVoiced wF wFree f0Gain`), e.g. `cw=0.3,wF=1.2`.
- `SPFY_S215_SWAP=<file>`: `slot unit` lines replace the selector's pick at those half-phones.
- `SPFY_S215_F0_GAIN=W`: multiply the pitch targets' distance from the voice's mean pitch (default: the model's).
- `SPFY_S215_WF=W`: weight on the distance to the learned pitch, voicing and length targets (default: the model's; 0 also means the model's).
- `SPFY_S215_WF_FREE=N`: with `SPFY_S215_WF`, target distance up to N is free.
- `SPFY_S215_WLOW=W`: cost for voiced units pitched below their target (default: the model's).
- `SPFY_S215_WLOW_END=N`: no below-target cost in a phrase's last N phones.
- `SPFY_S215_WLOW_FREE=N`: with `SPFY_S215_WLOW`, below-target error up to N is free.
- `SPFY_S215_WLOW_VOICED=N`: with `SPFY_S215_WLOW`, skip pitch costs where the voicing target is under N.
- `SPFY_GBDT_PLAIN=1`: score the model's trees one row at a time; same numbers, slower.

Dumps, which need the mode and a model:

- `SPFY_S215_DUMP=<file>`: append a `slot unit` line per half-phone the selector picked (-1 = stock search).
- `SPFY_S215_DUMP_CANDS=<file>`: append every candidate per slot with its landing, unit and stay scores.
- `SPFY_S215_DUMP_TG=<file>`: append each half-phone's pick, its learned targets and the chosen unit's values.
- `SPFY_S2R_DUMP=1`: the text after the `.s2r` phrase rules rewrote it.

Retired rule tables, read only while the mode is on and no model is live:

- `SPFY_S2M_PINS=<file>`: `word prev next uid...` rows pin a word's half-phones to units.
- `SPFY_S2M_STEER=<file>`: `word prev next [=] ±uid` rows add units to, or remove them from, a word's pools.
- `SPFY_S2M_PROSODY=<file>`: `word prev next rate hz...` rows set a word's pitch targets and duration factor.
- `SPFY_S2M_APAT=<file>`: lay recorded audio patches (APT1 file) over words in matching context.
- `SPFY_S2M_APAT_OVERLAY=0`: splice those patches in place of the span instead of crossfading over it.
- `SPFY_S2M_APAT_DUMP=1`: patch context matches and where each patch lands.
- `SPFY_S2M_CTX=1`: each word's context and the pin row it matched.

### Reverts and legacy A/B switches

Each restores an older or less faithful behaviour, or switches off part of the
engine path, and breaks parity when set:

- `SPFY_ANCHOR_STRICT_SPAN=1`: drop anchor candidates whose unit span differs from the anchor's half-phone count.
- `SPFY_ANCHOR_RELAX_SPAN_OFF=1`: exempt the word-anchor pass from `SPFY_ANCHOR_STRICT_SPAN`; nothing on its own.
- `SPFY_ANCHOR_NO_FH_GATE=1`: advance the anchor target index on every unit, not only first-half units.
- `SPFY_D_IDX_UIDX=1`: index anchor duration targets per unit instead of by the engine's target index.
- `SPFY_F0_IDX_UIDX=1`: index anchor F0 targets per unit instead of by the engine's target index.
- `SPFY_DP_ARRAY_ORDER=1`: walk candidates in array order instead of the engine's per-slot shell sort.
- `SPFY_DP_LONG_FWD=1`: keep forward costs in long double instead of the engine's float.
- `SPFY_INLINE_PAU_CEIL_MS=1`: size inline `\!pN` pause units as ceil(N/2) ms instead of the front end's clock.
- `SPFY_INLINE_PAU_LEGACY=1`: split the phrase at `\!pN` and inject silence instead of one inline pause unit.
- `SPFY_FE_INLINE_PAU_LEGACY=1`: drop a mid-utterance front-end pause (a phone number's digit-group pause, say).
- `SPFY_NO_DUR_CLAMP=1`: let a unit run past the end of its recording, zero-filled.
- `SPFY_PAU_SHRINK_ALL=1`: shrink a pause across the whole buffer, padding included.
- `SPFY_RATE_NAT_LEGACY=1`: use the raw unsigned `dur_like` as each unit's natural length in the rate plan.
- `SPFY_RUN_LEGACY=1`: group units into runs without the `flag_b` test.
- `SPFY_FE_HOST_NO_EL_COLLAPSE=1`: keep an unstressed vowel plus `l` instead of syllabic `el` (only where C-side refinement runs).
- `SPFY_FE_HOST_NO_ESPR=1`: turn off the front end's ESPR mode, so C-side refinement makes the reductions.
- `SPFY_FE_HOST_NO_PHONEME_REFINE=1`: skip the post-parse phoneme refinement passes.
- `SPFY_FE_HOST_PHRASE_MERGE=1`: tag every word as phrase 0, merging the front end's utterances into one phrase.
- `SPFY_FE_RECOMP=0`: run the emulated front end fully interpreted instead of through its recompiled functions. Same output, slower.
- `SPFY_NO_PSA=1`: no word or syllable anchors; half-phone units only.
- `SPFY_NO_SENTENCE_IDX_PARA=1`: pass sentence index 0 to the SP targets.
- `SPFY_NO_SILENCE_CART=1`: skip the duration and pitch tree lookups for pause slots.
- `SPFY_NO_V100005_CTX4=1`: on version-100005 voices, use the stored unit contexts as ccos columns.
- `SPFY_NO_F0_CURVE=1`: drop the F0-histogram curve term from the join cost.
- `SPFY_PROSODY_SOFT_ST=0`: hard semitone clamp instead of soft limiting in the prosody stage.

Numeric overrides of engine values (unset = the engine's value):

- `SPFY_ANCHOR_Q8=N`: force tree question 8 (word in phrase) in anchor duration walks.
- `SPFY_SP_FLAG88=N`: override the voice's `ACCENT_PHRASE_SINGLE` flag in SP targets.
- `SPFY_VOICE_D4_FLAG=N`: set the voice-config flag that picks the word-in-phrase SP codes (default 0).
- `SPFY_WSOLA_OLA=N`: the WSOLA window W in samples (80 at 8 kHz, 160 at 16 kHz).
- `SPFY_WSOLA_LAG_STEP=N`: lag-search stride in samples (W/40); `=1` is the dense search.

Only on the legacy WSOLA path (`SPFY_WSOLA_LEGACY=1`) and for inserted silence:

- `SPFY_WSOLA_LAG=N`: largest lag searched at a join (default W).
- `SPFY_WSOLA_LAG_RAW=1`: raw dot product instead of normalised correlation.
- `SPFY_WSOLA_HANN=1`: Hann crossfade instead of linear.
- `SPFY_WSOLA_KEEP_NOMINAL=1`: emit the full span without subtracting the lag.
- `SPFY_WSOLA_NO_HOP=1`: drop the +W/2 hop from each unit's length.
- `SPFY_WSOLA_ENERGY_NORM=1`: scale the incoming chunk to the tail's energy; `SPFY_WSOLA_NO_ENERGY_NORM=1` cancels it.
- `SPFY_WSOLA_PSOLA=1`: two-pitch-period overlap at voiced joins; `SPFY_WSOLA_NO_PSOLA=1` is the default already.
- `SPFY_WSOLA_LOW_NCC=X`: correlation below which a join gets a 2 ms micro-fade (0.2; <= -1 disables).
- `SPFY_WSOLA_TAIL_KEEP=N`: samples held back as the crossfade tail (default and minimum W).

### Research knobs

Not engine behaviour; each changes output when set:

- `SPFY_HP_SORT_UID_ASC=1`: break equal-cost half-phone ties by ascending uid.
- `SPFY_D_IDX_ALL_TYPES=1`: use the engine target index for anchor duration cost on every anchor type (matches the decompile, scores worse).
- `SPFY_DP_F0_CONT=W`: join cost of W per semitone of true-F0 step (needs `SPFY_PROSODY_PM`); the next six need it.
- `SPFY_DP_F0_DEAD=N`: steps within N semitones of the slope are free (1.0).
- `SPFY_DP_F0_UP=N`: multiply the cost of upward steps (1).
- `SPFY_DP_F0_BREAK=N`: cost on joins between voiced and unvoiced units.
- `SPFY_DP_F0_SLOPE=N`: the expected step per join, in semitones.
- `SPFY_DP_F0_SCOPE=0|1|2`: which joins it prices: all, non-continuations (default), hash misses.
- `SPFY_DP_F0_SEAM=N`: flat cost on every join that is not a same-recording continuation.
- `SPFY_DURT_SCALE=N`: scale the duration-tree target (0.1..5).
- `SPFY_EXTEND_SELECTIONS=N`: add up to N same-recording continuations to each pool, as Festival's clunits does.
- `SPFY_EXTEND_TC=min|score`: target cost of those added units (default zero).
- `SPFY_PRSL_MODE=1side|centre`: start preselection back-off at the one-sided or centre-only key.
- `SPFY_FIT_CCOS=<file>`: replace the context-cost tables with raw floats from the file.
- `SPFY_FIT_PROSCOST=<file>`: replace the five prosodic-position cost matrices.
- `SPFY_FIT_UNIT_BIAS=<file>`: add a per-unit bias to each unit's target cost.
- `SPFY_JOIN_EDGE=<file>`: price hash-miss joins by a live edge-frame distance (cache from `spfy_edge_cache`).
- `SPFY_USE_EDGEFRAMES=<file>`: price every non-adjacent join from edge frames, plus the F0-edge curve.
- `SPFY_JOIN_EDGE_ALL=1`: price hash hits by edge frames too.
- `SPFY_JOIN_EDGE_K=N`: scale the edge-frame cost (1).
- `SPFY_JOIN_KIND=<floats>`: join prices per join kind (12, 16 or 20 comma-separated values).
- `SPFY_JOIN_W_APPLY=1`: hash-hit joins cost `JOIN_COST_WEIGHT` x cell + `JOIN_COST_OFFSET`.
- `SPFY_JOIN_W=W`: that weight (default: the VCF's, else 0.25).
- `SPFY_JOIN_OFF=N`: that offset (default: the VCF's, else 0.2).
- `SPFY_MISSING_JOIN=N`: the cost of a join missing from the hash (1000).
- `SPFY_POW_CONT_W=W`: join cost on the energy step across each join.
- `SPFY_POW_CONT_DEAD=N`: energy steps within N are free.
- `SPFY_POW_TGT_W=W`: target cost on unit energy against the voice's `mean` chunk.
- `SPFY_POW_TGT_A=N`: slope of that energy calibration (0.9813).
- `SPFY_POW_TGT_B=N`: intercept of that energy calibration (-3.0232).
- `SPFY_PROSODY_REALIZE=1`: shift boundary-tone syllables' selection F0 target by their tone.
- `SPFY_PROSODY_BT_GAIN=N`: scale that shift (1).
- `SPFY_PROSODY_GROUP_DAMP=N`: prosody stage: scale non-head accents in an accent group (0..1, default 1).
- `SPFY_PROSODY_GROUP_HEAD=1`: prosody stage: the group's first accent is its head, not its last.
- `SPFY_PROSODY_GROUP_MS=N`: prosody stage: accents closer than N ms form a group (250).
- `SPFY_PROSODY_WORD_RAMP_MS=N`: prosody stage: blend width of per-word pitch offsets (40).
- `SPFY_PROSODY_NAT_MIN_HZ=N`, `SPFY_PROSODY_NAT_MAX_HZ=N`: prosody stage: leave marks outside N Hz unwarped (50, 400).
- `SPFY_PROSODY_RESELECT_ALL=1`: re-selection may swap units on every voiced slot.
- `SPFY_PROSODY_RESELECT_CTX=0|1|2`: re-selection context match: none, neighbour (default), both.
- `SPFY_PROSODY_RESELECT_GAIN=N`: smallest F0 gain in semitones a swap must deliver (0.8).
- `SPFY_PROSODY_WORD_PITCH_NOSEL=1`: keep per-word pitch tags out of the selection F0 target.
- `SPFY_SPFY4_ACCTYPE_GAIN=N`: shift the selection F0 target by accent type x N semitones (0..3).
- `SPFY_SPFY4_DEACCENT=1|first`: remove each phrase's accents but the first and last (`first`: but the first).
- `SPFY_SPFY4_DEACCENT_BIAS=N`: accent-type value written on deaccented syllables (-4).
- `SPFY_SPFY4_F0_RANGE=N`: scale selection F0 targets' distance from `SPFY_SPFY4_F0_BASE` (1).
- `SPFY_SPFY4_F0_BASE=N`: the pivot for that, in Hz (120).
- `SPFY_SPFY4_F0_FLATTEN=N`: rewrite the output WAV with F0 compressed toward the base by N (CLI only).
- `SPFY_SPFY4_F0_FLATTEN_BASE=N`: the pivot for that, in Hz (120).
- `SPFY_FINAL_F0_W=W`: multiply the F0 target cost of phrase-final syllables (1).
- `SPFY_W_F0_MISS=W`: flat F0 cost for units with no stored F0 (5.0).
- `SPFY_PIN_FILE=<file>`: `phrase slot uid` lines reduce those slots' pools to one unit.
- `SPFY_TARGET_ORACLE_FILE=<file>`: `phrase slot uid` lines replace those slots' targets with that unit's own values.
- `SPFY_TARGET_ORACLE_WHAT=dfs`: which of those targets apply: duration, F0, prosodic position (default `df`).
- `SPFY_TGT_MS_FILE=<file>`: `label ms` lines override each unit's WSOLA duration target (rate tags only).
- `SPFY_TAGGED_FILE=<file>`: synthesize from a tagged front-end output file, skipping the front end.
- `SPFY_VCF_SET=KEY=val;...`: override voice-config keys at every lookup.
- `SPFY_FE_INTERNAL=1`: use the in-house C front end instead of the DLL (about 91% faithful).

### In-house front end only

Read only by `src/fe/stage_*.c`, which builds only with `SPFY_FE_HOSTED=OFF`
and only into the `spfy_fe_test` and `spfy_fe_synth` tools:

- `SPFY_NO_APOSTROPHE_GLUE=1`: end the word at an apostrophe between letters.
- `SPFY_NO_COMPOUND_DECOMP=1`: do not split unknown long words into two dictionary halves.
- `SPFY_NO_DICT_SYL_CAP=1`: do not cap syllables at the dictionary pronunciation's vowel count.
- `SPFY_NO_INTONATION_BREAK=1`: no clause-boundary breaks in long phrases.
- `SPFY_NO_LTS_REDUCTIONS=1`: no function-word reduction or flapping after letter-to-sound.
- `SPFY_NO_PHON_COMPACT=1`: keep deleted phoneme tokens.
- `SPFY_NO_PICK_STRESS=1`: leave every syllable unstressed.

### Tool-only

Read by research and replay programs, never by `spfy_synth`:

- `SPFY_BG_DEBUG=1` (`spfy_build_graph_replay`): front-end trace parse diagnostics.
- `SPFY_SP_DEBUG=1` (`spfy_build_graph_replay`): each utterance's SP target table.
- `SPFY_CCOS_ROW=N` (`spfy_dump_voice --ccos`): print row N only.
- `SPFY_DUMP_ALL_VCF=1` (`spfy_dump_voice`): list every VCF parameter.
- `SPFY_DAG_JOIN_TRACE=1` (`spfy_viterbi_replay`): each hash-miss gate firing and its join cost.
- `SPFY_DUMP_CAND_TOTALS=1` (`spfy_viterbi_replay`): every candidate's total target cost.
- `SPFY_DUMP_COMPONENTS=1` (`spfy_viterbi_replay`): every candidate's cost components.
- `SPFY_LEGACY_VIT=1` (`spfy_viterbi_replay`): the old linear Viterbi.
- `SPFY_TRACE_CAND=utt:slot:uid` (`spfy_viterbi_replay`): full breakdown of one candidate.
- `SPFY_VR_JSONL_OUT=<file>` (`spfy_viterbi_replay`): one JSON record per phrase with its uid match.
- `SPFY_VR_ID=<id>`, `SPFY_VR_MODE=<mode>` (`spfy_viterbi_replay`): labels written into those records.
- `SPFY_JOIN_MISS=W` (`spfy_viterbi_replay`, `spfy_synth_replay`): cost of a join missing from the hash (1000).
- `SPFY_SAME_REC_COST=W` (`spfy_viterbi_replay`, `spfy_synth_replay`): join cost between consecutive units of one recording (0).
- `SPFY_DEBUG_POSTINGS=1` (`spfy_anchor_replay`): syllable chunk postings for one span.
- `SPFY_ONLY_TEXT=<substring>` (`spfy_anchor_replay`): replay only matching trace files.
- `SPFY_EG_HASH_SCAN=lo:hi:curr` (`spfy_engine_graph_replay`): print those join-hash lookups and exit.
- `SPFY_HP_DBG=1` (`spfy_hp_score_test`): duration and voicing diagnostics and the first mismatches.
- `SPFY_TEXT=<id>` (`spfy_hp_score_test`): which captured text to score (`text_002`).
- `SPFY_VB_DUR_DUMP=1` (`spfy_vb_build`): the full per-phone duration gate table.
- `SPFY_WGN_Q8=N` (`spfy_vb_wagon`): wagon feature 8, 3 = syllable in word, else word in phrase.
- `SPFY_RFX_TRACE=1` (`spfy/tools/ratefx`): each frame's copy or resync decision.
