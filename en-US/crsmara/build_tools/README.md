# build_tools: CRS Mara's recipe tools, and two shared ones

These are the scripts and word lists CRS Mara's recipe used (the recipe itself is in the history of `../README.md`: `git show 0ff49d45:en-US/crsmara/README.md`). Two of them are still used by current builds:

- `vb_shipvcf.py` writes the shipped VCF for CrysMara and MikeCraig (both `rebuild.sh` files call it).
- `vcf_variant.py`, the VCF nibble cipher, is imported by `vcf_editor.py`, `reveng/tools/pe_survey.py` and `reveng/s215/vcf_rename.py`.

```text
paths.py            path anchors; `python paths.py` reports what resolves
vb_pickmap.py       which units the selector actually chooses
vb_demandmap.py     which preselection contexts real speech asks for
vb_keepspans.py     turns those two into the --compress keep list
vb_vcfarm.py        a VCF-only copy of a voice, for one-variable tests
vb_shipvcf.py       adds the keys --vcf-set refuses; writes the ship VCF
vb_hashpad.py       pads a built VIN's join hash to the vendor width (--write repairs it)
vb_vin.py           VIN/VDB RIFF reader (XOR 0xCE)
vb_ckls.py          the whole-word / whole-syllable anchor index
vb_prsl.py          the preselection table
vb_listen.py        voice discovery by name over en-US/
vcf_variant.py      the VCF nibble cipher, and what may be added to one
data/               the word lists and the demand sample (see below)
```

Most of these are copies of the originals under `reveng/spfy4/tools/`. Byte-identical: `vb_ckls.py`, `vb_hashpad.py`, `vb_pickmap.py`, `vb_prsl.py`, `vb_shipvcf.py`, `vb_vcfarm.py` and `vb_vin.py` (against `reveng/spfy4/tools/voicebuild/`), and `vcf_variant.py` (against `reveng/spfy4/tools/vcf_variant.py`). Three have drifted from their originals in `reveng/spfy4/tools/voicebuild/`: `vb_keepspans.py`, `vb_demandmap.py` and `vb_listen.py`. `paths.py` is a depth-corrected stand-in: the originals sit four directories below the repo root and this sits three.

## Running them

Python 3 with `numpy`. From `en-US/crsmara/`:

```sh
python3 build_tools/paths.py          # what resolves on this machine
python3 build_tools/vb_keepspans.py --help
```

Machine-specific locations are environment variables with defaults (`paths.py`):

```text
SPFY4_SCRATCH   working directory for build arms      default /home/wags/ctmp
SPFY4_BUILD     the built spfy CLI tree               default $SPFY4_SCRATCH/spfy_build_linux32
SPFY4_CRS       the audio archive, if you have one    default /mnt/d/__crs
```

## data/

```text
keep_words_wx.txt      words the cut must keep WHOLE. Load-bearing:
                       `tornado` has 13 word anchors and the demand sample
                       touches none, so without this line the builder drops
                       all 13 and the word gets spliced out of half-phones.
                       214 units, 0.09 MB
gate_rare_both.txt     words withheld from preselection: mostly rare
                       non-English tokens the front end mispronounces, whose
                       units then leak into ordinary words
drop_it2.txt           recordings withheld outright
texts_brown.txt        2,588 general-prose lines. The recipe uses `--skip
                       1000`, so 1,588 of them are held out of the corpus
arpa_fekey_px2.dict    9,511 headwords, 0 OOV. Keyed on the FE spelling,
                       not the .txt word
```

**Held out means held out.** Text folded into the corpus asks for exactly the contexts that text created; measuring demand on it protects the material that was just added and calls the circularity a result.

## What is not here

The corpus: 9,686 recordings and their TextGrids, several gigabytes. The recipe's two builds need it; the demand and keep-span steps only need a built voice.
