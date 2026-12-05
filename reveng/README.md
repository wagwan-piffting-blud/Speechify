# reveng

Reverse-engineering notes and tools behind spfy. The Speechify 3.0.5 engine is fully
reimplemented in `spfy/src` and byte-identical to the vendor DLLs; this folder holds the
reference for how it works and the tools used to find out.

## Documents

| File | Content |
|---|---|
| [FORMATS.md](FORMATS.md) | the voice files: `.vin` chunks, unit records, `.vdb`, `.vcf`, pitch marks, builder invariants |
| [ENGINE.md](ENGINE.md) | unit selection, target and join costs, pruning, Viterbi, WSOLA, provenance |
| [HISTORY.md](HISTORY.md) | what was tried and dropped, with commits; refuted claims; files removed from the tree |

The old notebooks (`README_TECHNICAL.md`, `DLL_ANALYSIS.md`, `EXPERIMENTS.md` and the earlier
`README.md`) are in git history: `git show 0ff49d45:reveng/<file>`.

## Folders and files

| Path | What it is | Status |
|---|---|---|
| `s215/` | Speechify 2 mode: the learned `.s215` selector models and their build scripts | current, maintained separately |
| `voice_cloning/tombwe/` | the 16 kHz banks: AP-BWE bandwidth extension of the 8 kHz voices ([README](voice_cloning/tombwe/README.md)) | current |
| `spfy4/` | the Speechify 4 investigation and the Python CRS voice builder ([README](spfy4/README.md)) | deprecated; about 20 files are still imported |
| `tools/pe_survey.py` | survey of the 3.0.5 binaries for leftovers of 2.x behaviour (versions, PDB paths, config-key strings against the shipped VCFs) | one-shot, 2026-11 |
| `tools/hive_dump.py` | dump a subtree of an offline Windows registry hive as a `.reg` file (used to move AT&T NaturalVoices SAPI tokens into Wine) | one-shot, 2026-11 |
| `tools/patch_*.py`, `tools/wsola_boundary_smooth.py` | patch scripts from the 2026-03 voice work, and the vendor DLL speed patch | historical, see HISTORY.md |
| `fe_carve_tables.py` | carves the front-end dictionary tables out of `SWIttsFe-en-US.dll` into `spfy/data/fe_tables/` (shipped, embedded by `spfy/tools/embed_assets.py`) | current generator |
| `fe_decode_tables.py` | prints the carved tables as text | current companion |
| `fe_capture_espr_strings.py`, `fe_capture_phoneset.py`, `fe_vtable_capture.py`, `fe_data_analyze.py`, `fe_dump_data_section.py` | Frida and `.data` probes of the vendor front end from its decompilation (2026-05, `fc4edc68`) | historical, kept runnable |

`att/` and `en-US/` here are local working folders and not tracked.

## Where things live now

- Building a voice: `en-US/<voice>/build_tools` (for example `en-US/crysmara/build_tools`) and
  the C builder in `spfy/src/vb` (`spfy_vb_build`, `spfy_vb_verify`).
- spfy's own voice files (`.s215`, `.s2r`, `voice.json`, 16 kHz `.vdb`): [en-US/README.md](../en-US/README.md).
- The vendor binaries and the Wine client `spfy_dumpwav`: `bin/`, with the speed patch in
  [bin/SPEED_FIX.md](../bin/SPEED_FIX.md).
- Frida hooks for the vendor DLLs: `viz/frida_hooks/`.
