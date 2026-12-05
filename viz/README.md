# Speechify Voice Visualizer

A web tool for looking inside SpeechWorks Speechify 3.0.5 voices (`*.vin`, `*.vdb`, `*.vcf`) and for watching
unit selection happen. HTML/CSS/JS front end, small Flask back end. Synthesis tracing runs **spfy**, our own
byte-exact engine; the vendor's `Speechify.exe` is never involved.

It reads every voice in the repo, in every language: `en-US/*`, `es-MX/*`, `fr-CA/*`, and any other
`<lang>/<voice>/<voice>.vin` you add. Nothing in it is English-only: sound names, half-phone names and trees are
read from the voice itself.

## Quick start

```bash
pip install -r viz/requirements.txt      # flask, numpy
python viz/run_viz.py
```

Open <http://localhost:5000>. `SPFY_VIZ_PORT` changes the port. It listens on 127.0.0.1 only; `SPFY_VIZ_HOST=0.0.0.0`
opens it to the network. `SPFY_VIZ_DEBUG=1` turns on Flask's debug mode (an interactive debugger on errors, so never
on a public instance). Pick a voice in the top bar; voices are grouped by language folder.

The explorer tabs need only the voice files. The two tracer tabs also need a traced build of spfy (see
[Synthesis tracing](#synthesis-tracing)).

## Tabs

Each tab has its own URL hash (`#vin-explorer`, `#trees`, `#vdb-explorer`, `#vcf-explorer`, `#voice-files`,
`#synth-tracer`, `#live-tracer`).

| Tab | What it shows |
|---|---|
| **VIN Explorer** | Every chunk of the `.vin`, each with a real viewer (list below) |
| **Trees** | The `f0tr` pitch tree and the `durt` duration trees (one per sound of the voice), drawn as SVG with pan and zoom |
| **VDB Explorer** | Recordings: waveform with unit boundaries, cuts, word and syllable spans, pitch marks, playback |
| **VCF** | The voice config: selector weights, the position cost matrices as shaded tables, the decoded XML |
| **Voice** | What each file in the voice folder is, the sounds of the voice, how tracing runs on this machine |
| **Synthesis Tracer** | Type a sentence, get the units the engine chose, per word, with candidates and flags; 16 kHz and Speechify 2 mode boxes |
| **Live Tracer** | The same run streamed and animated: source recording, cut slice, growing output waveform; the same two boxes |

### VIN Explorer, chunk by chunk

| Chunk | Viewer |
|---|---|
| `unit` | Unit table with filters (sound, recording by any key, uid range, "after a cut"), record layout for the voice's version, and a page per unit |
| `feat` | Every value list (half-phone names, recording names with stored ids, label sets), searchable |
| `ckls` | The word and syllable spans themselves: text, sounds, first and last unit, recording, position, playback. Filter by text, recording or unit |
| `cklx` | The index over `ckls`: text to occurrences, each linked to its recording |
| `hash` | Stored join costs: look up a pair (with a plain verdict: free, stored, or missing), or list every partner of a unit |
| `prsl` | Candidate lists: find by half-phone names, by key, or by "which lists hold this unit"; candidates in the engine's order, playable |
| `ccos` | Context cost tables as a heat map per sound, half and neighbour slot |
| `f0tr`, `durt` | Tree counts, leaves, depth, every question and how many branches ask it; one click draws a tree on the Trees tab |
| `mean`, `hist` | Normalisation means per half-phone class; the value-to-cost histogram |
| `LIST`, `vers`, `cnts` | Metadata, version string, the three counts |

The page for one unit (click any uid anywhere) shows where it is, its stored pitch, the two sounds recorded
before and after it, whether it continues the unit before, the candidate lists it sits in with its rank, the
spans that hold it, and its cheapest stored joins in both directions.

### Naming a recording or a unit

Every search box that takes a recording, and the **Jump to** box in the header, accepts any of these:

| You type | Meaning |
|---|---|
| `weather1_028` | recording name (or part of one) |
| `uid:156007` or `u:156007` | the unit, and the recording that holds it |
| `id:7467` or `f:7467` | stored file id (the id in `feat`, which is what a unit record carries) |
| `#7484` or `idx:7484` | position in the vdb index |
| `7467` | a bare number: every reading that exists is offered (unit, stored id, index position) |
| `thursday`, `r_ey` | a word or syllable from `ckls` |

The stored file id and the index position are different numbers for the same recording. Audio is always found by
recording **name**.

### Cuts

Speechify voices were pruned: units were dropped from the middle of recordings, and the audio file keeps only
40 ms where they stood. The visualizer shows this everywhere it matters:

- recordings list their cuts, with the sounds that were dropped (the neighbouring units still remember them);
- the waveform draws each cut as a red gap and you can play across it;
- the unit table marks units that follow a cut, and recordings can be sorted by number of cuts;
- a span in `ckls` / `cklx` that has a cut inside it is marked.

## Synthesis tracing

Both tracer tabs run `spfy_synth_trace`, which is `spfy_synth` compiled with `-DSPFY_TRACE=1` from the same
source. With tracing compiled out (the normal build) every trace call is a no-op, so the shipped engine and the
traced one cannot diverge; the WAV is byte-identical either way.

The back end looks for the traced build in this order and uses a **native** one whenever it exists:

1. `$SPFY_SYNTH_TRACE` (or the older `$SPFY_SYNTH_TRACE_EXE`)
2. `bin/spfy_synth_trace` (`.exe` on Windows)
3. the build directory of `spfy/build_linux.sh` (`$BUILD_DIR`, or that script's default)
4. on a non-Windows machine only, as a last resort: the Windows build through `wine`

The page reports how it runs ("native Linux build of spfy"), never a path.

Build it with:

```bash
spfy/build_linux.sh          # Linux
```

```bat
spfy\build_hosted.bat        :: Windows; also copies the binary into bin\
```

The binary embeds the front end, its tables and everything else it needs; it takes the voice's `.vin`, `.vdb`
and `.vcf` as arguments. Any language the engine supports can be traced. On its first run it unpacks those tables
into `fe_assets_<hash>/` beside itself (or under `$TMPDIR` when it cannot write there); the hash names the embedded
contents, so a rebuild with unchanged tables reuses the same folder.

To give a deployed visualizer a new engine without touching anyone's build, build the trace target in its own
directory and copy it into `bin/`:

```bash
BUILD_DIR=/tmp/spfy_build_viztrace spfy/build_linux.sh configure
cmake --build /tmp/spfy_build_viztrace --target spfy_synth_trace
```

`spfy/build_linux.sh` builds 32-bit (i386), the local x87 reference configuration, so the machine running that
binary needs the i386 C library (`libc6:i386`). The hosted front end itself runs on any pointer size; a native
64-bit build works too.

### 16 kHz and Speechify 2 mode

Both tracer tabs have the two options the desktop GUI has (`spfy/gui/web/index.js`), with the same rules:

| Box | Needs, in the voice folder | Passed to spfy |
|---|---|---|
| **16 kHz** | `<voice>16.vdb` | `--16k` and that file instead of `<voice>8.vdb`; the output is 16 kHz, unit selection is unchanged |
| **Speechify 2 mode** | `<voice>.s215` (the learned 2.1.5 selector; `<voice>.s2r` phrase rules are optional) | `-2` when ticked; `--no-s2m` when unticked on a voice whose `.s2m-enable` turns the mode on by itself |

- A box whose file is missing is disabled, and the line beside it names the file. A Git LFS pointer counts as missing,
  as in `spfy_synth --list-voices --json`.
- The choice is remembered per voice (browser `localStorage`) and is the same in both tabs. A voice with
  `.s2m-enable` starts with Speechify 2 mode ticked.
- Every run sets `SPFY_S2M_ERROR_FILE`, so a model spfy cannot use (wrong voice, unreadable, or a leading `\!s2m` on a
  voice without one) is reported as "Speechify 2 mode: ..." and nothing is spoken, instead of the 3.0.5 selector
  speaking quietly in its place.
- The text reaches spfy through a file (`-f`), as in the GUI. The WAV is byte-identical to the same command line
  render (`spfy_synth_trace [--16k] [-2|--no-s2m] <vin> <vdb> <vcf> "<text>" out.wav`).
- With 16 kHz on, the source waveforms and the per-unit play buttons of that run read the 16 kHz bank too.

`--trace-stream` makes it print one NDJSON line per event on stdout:

| Event | Meaning |
|---|---|
| `meta`, `phrase`, `word` | sample rate and counts; phrase start; a word and its sounds |
| `slot` | one half-phone to fill, with the size of its candidate pool |
| `cand` | one candidate scored (unit id, target cost) |
| `viterbi` | the search finished: total cost, path length |
| `pick` | the unit chosen for a half-phone. `anchor: "word"` or `"syllable"` marks a half-phone that belongs to a whole recorded word or syllable which won as a single node |
| `unit` | a run of consecutive units stitched into the output (first unit, run length, position) |
| `done` | sample count |

- **Synthesis Tracer** (`POST /api/synth`) runs the binary to the end and reshapes the stream into per-word
  tables. What was played is taken from the `unit` events, so whole words and syllables are complete even with an
  engine built before the `anchor` picks existed. Such half-phones are flagged **WHOLE** with the span's text.
- **Live Tracer** (`GET /api/synth/stream`) relays the events over SSE as they arrive. The browser owns all
  pacing: the Speed slider scales the animation only, the engine always runs at full speed. Audio comes from the
  voice's own recordings through the Web Audio API.

## API

All routes take `?voice=<lang>/<name>` (a bare name also works). Everything is read-only; the one `POST`,
`/api/voices/select`, only checks that the voice exists (spfy takes the voice per run), and
`/api/voices/current` returns the default voice.

| Route | Returns |
|---|---|
| `/api/voices`, `/api/voice/overview` | voices found; counts, sounds, files of one voice, and `synth`: `{vdb16, s215, s2r, s2m_default}` (file names, `""` when absent) |
| `/api/resolve?q=` | every reading of a key (see the table above) |
| `/api/recording/<key>` | one recording: ids, units, cuts, spans (`?marks=1` adds pitch marks) |
| `/api/vin/chunks`, `/list_info`, `/vers`, `/cnts`, `/mean`, `/hist` | chunk list and the small chunks |
| `/api/vin/units`, `/unit/<uid>`, `/unit_fields` | unit table page (`phone`, `rec`, `lo`, `hi`, `after_hole`); one unit in full; record layout |
| `/api/vin/feat`, `/feat/values/<key>` | value lists |
| `/api/vin/ckls`, `/cklx` | spans (`group`, `q`, `rec`, `uid`); index (`group`, `q`) |
| `/api/vin/hash/stats`, `/hash/lookup`, `/hash/partners` | join costs |
| `/api/vin/prsl/stats`, `/prsl/lookup` | candidate lists (`key`, or `left` / `center` / `right` as ids or names, or `uid`) |
| `/api/vin/ccos`, `/ccos/matrix` | context cost tables |
| `/api/vin/f0tr`, `/durt`, `/durt/<sound>`, `/tree_summary/<tag>` | trees |
| `/api/vdb/recordings` | recording list (`q` takes any key; `sort` = name, duration, index, id, holes, units) |
| `/api/vdb/waveform/<rec>`, `/audio/<rec>.wav`, `/unit_audio/<uid>.wav`, `/span_audio/<a>-<z>.wav` | drawing data and audio (`?vdb=` picks the file, e.g. `tom16.vdb`) |
| `/api/vcf` | decoded voice config |
| `/api/synth`, `/api/synth/stream`, `/api/synth/stream/status` | tracing. `POST /api/synth` takes `{text, voice, k16, s2m}`, the stream the same as query parameters; `s2m` true / false / absent (= the voice's default). A run the voice cannot do is refused before spfy starts (`400`, or one `error` event on the stream) |

## MCP server (Claude Code and Gemini)

`spfy_mcp.py` serves the tracer and the voice files over MCP (stdio), so an agent asks for a trace instead of
running the binaries and writing a one-off parser. It needs no running visualizer: it calls the same routes and the
same engine runner in-process (`pip install mcp` in the venv; MCP SDK 2.x).

```bash
claude mcp add spfy-trace --scope local -- /home/wags/.venvs/speechify/bin/python /home/wags/Documents/Speechify/viz/spfy_mcp.py
```

Gemini: an `spfy-trace` entry in `~/.gemini/config/mcp_config.json` with the same command and argument.

| Tool | What it answers |
|---|---|
| `trace` | runs spfy on a text (`voice`, `k16`, `s2m`, `env` such as `SPFY_S215_MODEL=<file>`, `binary` for another build) and returns a trace id, the WAV and its SHA-256, and one row per half-phone: unit, recording, target cost, rank among the candidates, continue / switch, whole word or syllable |
| `trace_slot` | one half-phone in full: targets, the top N candidates with every 3.0.5 cost component (`pos`, `flag`, `ctx`, `dur`, `f0`, summing to the target cost), the join costs when recorded, and the Speechify 2 selector's own terms in s2m mode |
| `trace_rows`, `trace_list` | reopen / page a stored trace; the recent ones |
| `trace_diff` | two runs (two ids, or one text under two option sets): same audio or not, which half-phones differ, and where each side's unit ranked in the other run |
| `voices`, `voice_info`, `unit`, `recording`, `resolve`, `recordings`, `vcf` | what the VIN, VDB, VCF and Voice files tabs show |
| `vin` | any VIN table by name (`table="help"` lists them and their parameters) |

Where the numbers come from: the trace stream (`--trace-stream`), plus `SPFY_HP_COMP_DUMP` for the cost
components and `SPFY_JOIN_DUMP` (with `joins=true`) for the joins; all are the engine's own switches, set by the
server per run. In Speechify 2 mode the rows and `trace_slot` use the selector's own events (`s2m_info`,
`s2m_slot`, `s2m_path`, `s2m_props`; fields in `SPFY_README.md`, "The trace stream"): its rank and local cost per
candidate (landing cost, unit cost, target distance, stay / leave), the decoder's move at each step (start, stay,
jump, pair) with the transition paid and the running path cost, and the learned targets against the pick. The
3.0.5 cost and rank are left out there: that pass only plays the selector's picks. Traces are stored as JSON beside their WAVs in `~/.cache/spfy-trace/` (`SPFY_TRACE_CACHE`), so a
trace id from one agent opens in another's server. Lists are cut to a page and say how many were left out.

## Layout

```text
viz/
├── __init__.py
├── app.py               Flask app: every route, engine lookup, trace reshaping
├── run_viz.py           entry point
├── spfy_mcp.py          the MCP server (tracer and voice files as tools)
├── check_mcp.py         drives spfy_mcp.py over stdio and checks every tool
├── requirements.txt     flask, numpy
├── parsers/
│   ├── __init__.py
│   └── voice.py         the one reader: VIN chunks, unit records by version, VDB (u-law, PCM16, SPZ1/SPZ2), VCF, pitch marks
├── check_voices.py      loads every voice and prints what it finds
├── check_api.py         calls every read-only route for several voices, 16 kHz banks included
├── check_page.py        headless browser pass over every tab and the synthesis options (needs playwright + Chromium)
├── frida_hooks/         Frida scripts for the VENDOR engine. Not used by the visualizer; kept here because
│                        reveng/ and spfy/test/oracle/ load them by this path
└── static/
    ├── index.html
    ├── css/main.css
    ├── fonts/            recursive-latin.woff2 and its licence, OFL.txt
    └── js/
        ├── app.js            tabs, fetch helpers, voice selector, jump box, audio manager, sortable tables
        ├── audio-player.js   audio playback
        ├── vin-explorer.js   chunk viewers and the unit page
        ├── vdb-explorer.js   recording list and detail
        ├── waveform.js       canvas drawing: units, cuts, spans, pitch marks, cursor
        ├── tree-viz.js       tree drawing
        ├── voice-pages.js    Voice and VCF tabs
        ├── synth-tracer.js   batch tracer
        └── live-tracer.js    streamed tracer
```

No build step: edit a file under `static/` and reload. `static/` is served with caching off.

`waveform.js` matches the repo's `wav*` ignore rule; `.gitignore` carries an exception for it, so keep that line
if the rule changes.

## Checking a change

```bash
python viz/check_voices.py           # every voice loads; counts agree with the file's own
python viz/check_api.py              # every route answers, for five voices in three languages (or the ones named)
python viz/check_page.py             # with the server running: every tab opens, no script errors
python viz/check_mcp.py              # every MCP tool over stdio; the cost components add up to the target cost
```

`check_api.py` also reads recording, unit and span audio from each voice's 16 kHz bank (and checks the WAVs are
16 kHz), and checks that a voice without the bank or the model is refused when a run asks for it.

`check_voices.py` is the one to run first after touching `parsers/voice.py`: a wrong layout shows up there as a
count that disagrees (`cnts` against the unit table, the `ccos` size against the label count, Tom's 1,621,241
hash pairs).

## Format notes the code relies on

Kept short; the readers these were taken from are named at the top of `parsers/voice.py`.

- VIN and VDB are XOR `0xCE` over the whole file. VCF is a nibble cipher (two bytes per character).
- Unit records differ by version (`unit/vers`): 100004 to 100008, 23 to 30 bytes. Positions and lengths are in
  **ms**. The sound is an index into the `ccos` label list; half-phone ids in `prsl` keys and `mean` rows index the
  `feat` `name` list instead, which is a different order.
- A join from unit N to N+1 is free when N+1's "continues" flag is set. After a cut the flag is 0 and the audio
  position jumps.
- Which half of a sound a unit is: the visualizer reads it from the recording (two units of one sound in a row
  are left then right). The engine's own class uses uid parity; where the two disagree the half is marked `*`.
- Stored pitch bytes are on a log scale. The Hz shown beside them is an estimate from a fit on Tom
  (stored = -3.49 + 25.53 ln Hz).
- `prsl` key = left x 10000 + centre x 100 + right, half-phone ids; the id one past the last name is the wildcard
  of the back-off lists, shown as `*`.
- `hash`: a pair (left, right) lives at cell `rows[right] + left` and counts only if that cell names `right`. A
  pair that is not stored costs 1000.
- `ckls` records are `{index, text, first unit, last unit (inclusive), recording name}`; `cklx` postings are
  positions into the same group of `ckls`.
- A 16 kHz `.vdb` is SPZ storage (fmt tag `0x535A`): one coded entry per recording, keeping only the spans units
  use. Data `SPZ1` is lossless; `SPZ2` adds a qstep (header word 3) that scales every residual (CrysMara: 12).
  `parsers/voice.py` decodes it itself (`spz_decode`, checked against `en-US/crysmara/build_tools/spz.py`), so a
  deployed copy needs no build tools. `indx` offsets are PCM16 byte offsets, 4x the 8 kHz ones.
- `.vdb` files are memory-mapped; only the header chunks are read when a voice loads, audio one recording at a time.

## Troubleshooting

- **Tracer says spfy is not built** - build it (above), or point `SPFY_SYNTH_TRACE` at a traced binary.
- **A voice is missing from the selector** - it needs `<lang>/<voice>/<voice>.vin` with a language folder named
  like `en-US`; folders starting with `__` are skipped.
- **A recording has no audio in the selected file** - 16 kHz SPZ files keep only the spans that units use, and
  some index entries are empty; switch the file selector in the VDB tab.
- **The page shows old data after a voice was rebuilt** - voices are cached per process; restart the server.
