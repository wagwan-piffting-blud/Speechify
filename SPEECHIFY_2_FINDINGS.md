# Speechify 2.1.5 Findings

## ...What? What about Speechify 4?

Yeah. So turns out after doing a fair amount of research, I found out that "Speechify 4" is not a real thing, and never was. Any references online you see to "Speechify 4 (or to a similar version 4.4.3)" are likely referring to a misnomer or a misunderstanding. There never was a "Speechify 4" in the first place. If you want to see the old, now obsolete, document that I wrote about _it_ a few months back, you can find it [here](SPEECHIFY_4_FINDINGS.md). The information in that document is provided for historical context only. Please refer to **this** document instead for the actual engine used on NOAA Weather Radio broadcasts, and some of the features of Speechify 2.1.5 that make it unique compared to Speechify 3.0.5.

## Speechify 2.1.5 vs Speechify 3.0.5

So, there's a few differences between 2.1.5 and 3.0.5 that should be noted (going off the main 2.1.5 User Guide compared to the 3.0.5 User Guide and available DLL code for 3.0.5), the main one being the **file format**. As far as I can tell, Speechify 2.1.5 used its own voice file format, not the VIN/VDB/VCF files 3.0.5 uses, so 2.1.5 voice files (if any turn up) would need converting before 3.0.5 could use them. There are also signs that SpeechWorks built on ideas from Festival, the **open-source** speech synthesis system from the University of Edinburgh (flite is its small sibling from Carnegie Mellon): a 3.0.5 VIN carries its duration and pitch models as Festival-style CART trees (`durt` and `f0tr`), and the unit selection works much like Festival's clunits. That is an inference from the files, not something SpeechWorks documented, but if it holds, it may be possible to "recreate" the same voices in tools that use Festival/flite-style voices more directly. This is something that I am willing to explore further in the future, but for now, prosodic work continues on TomNOAA and CrysMara. Speaking of:

## The AT&T Contract

SpeechWorks International, the company that developed Speechify, had a contract with AT&T to provide TTS services for their products. This contract was in place during the time that Speechify 2.1.5 was being developed and released, which is why you may see references to AT&T in some of the period documents from sources like EDGAR (SEC) filings. However, it is important to note that this contract led to Speechify making their own engine and not using AT&T's "base" engine, which is why the voices in Speechify 2.1.5 sound different from the voices in AT&T's TTS products. A perfect example is Speechify Mara, who is the same voice as AT&T's Crystal voice, but with a different prosody and way of speaking. This is because SpeechWorks was able to take the base voice from AT&T and modify it to create their own unique voice for Speechify, which is why you may notice differences in the way that Mara speaks compared to Crystal (especially noticeable on period NWR broadcasts).

## Making an engine... without an engine

This is a bit of a paradox, but it's a common one in the world of software development. When software is considered "lost media" or "abandonware", it is often the case that the original developers are no longer able to provide support, updates, or even the software as a whole. This is the same paradox we now find ourselves in: Speechify 3.0.5 is not lost, nor is it particularly rare if you know where to look for the files. But, 2.1.5 IS currently lost media as of late November, 2026. However, due to the breakneck pace that software development moved at, both in 2003 when Speechify was still active and in development, and even in 2026 when you're reading this: it is possible to "recreate" the engine used in Speechify 2.1.5 by using 3.0.5 as a base and modifying it to match the behavior of 2.1.5 based on the period NWR broadcasts, User Guide, and other sources of information.

## How do you know that 2.1.5 is the "real" engine?

Thankfully, we have a good, solid piece of evidence that reinforces the idea that 2.1.5 is the "real" engine used by NOAA Weather Radio: the NOAA [CRS VIP (Voice Improvement Processor) User's Guide](https://web.archive.org/web/20170215211205/http://www.nws.noaa.gov/ops2/crs/document/VIP%20USERSGUIDEVIP%20V4.0.pdf). This document, archived directly from noaa.gov, was published in May 2007, and CLEARLY states that the CRS VIP uses Speechify 2.1.5 as its TTS engine as late as 2007(!). This is a strong piece of evidence that supports the idea that 2.1.5 is the "real" engine used by NOAA Weather Radio across the entire fleet of CRS computers, and **not** 3.0.5 or any other version. Earlier releases of VIP used Speechify v1 or v2.01, but 2.1.5 was the last version used before the switch to BMH in the mid-2010s, which also meant NeoSpeech Paul came onto the scene to replace Speechify entirely. This is why you may notice that the voices in 2.1.5 sound different from the voices in 3.0.5, because the software was different, and we don't have it.

## So... what do we do now?

Now, we focus on getting the voices as close as we can to 2.1.5, and we do this by using 3.0.5 as a base and modifying it to match the behavior of 2.1.5 based on the period NWR broadcasts, User Guide, and other sources of information. This is a process that will take time, but it **IS possible** to do.

## What the models are

spfy's "Speechify 2 mode" is the result so far. It keeps the 3.0.5 front end, voice files and audio stage, and replaces the unit selector for a voice that has a model:

- `<voice>.s215` is a learned selector over that voice's own units. It holds gradient-boosted tree models that score each candidate unit, staying in one recording versus jumping to another, and the pitch, length and voicing each sound should land on. The engine plans the whole utterance with it, then plays its picks through the normal 3.0.5 audio path (`spfy/src/usel/s215.c`, `s215_text.c`, `gbdt.c`).
- `<voice>.s2r` holds phrase rules: text rewrites applied before the front end while the model speaks, mostly pauses 2.1.5 made on air that the 3.0.5 front end does not (for example "warning for, northern").
- The models are trained on period NWR audio, chiefly the Tom/Donna CRS Wayback Archive below, analysed with MTCUF. The training scripts are in `reveng/s215/` (for example `s215_pack.py`, which writes the `.s215` file).

TomNOAA and CrysMara ship with models. A voice without one falls back to the 3.0.5 selector.

## Using it

How to switch the mode on (`-2` / `--s2m`, the `\!s2m` tag, a `.s2m-enable` file, `SPFY_2_MODE`, the GUI checkbox), what happens when a model is missing, and the related settings are in [SPFY_README.md, "Speechify 2 mode"](SPFY_README.md#speechify-2-mode). Per-voice notes are in [en-US/README.md](en-US/README.md).

## Resources

- [MTCUF - Multi-Take Coherent Unit Forensics](https://github.com/wagwan-piffting-blud/MTCUF): This is a tool that I created to help with the process of analyzing and comparing different TTS engines, including Speechify 2.1.5 and 3.0.5. It allows for the comparison of audio files, as well as the extraction of prosodic features from the audio, which can then be used to modify the behavior of 3.0.5 to match that of 2.1.5.

- [Tom/Donna CRS Wayback Archive](https://archive.org/details/crs-wayback-archive): This is a collection of archived NOAA Weather Radio broadcasts that were made using Speechify 2.1.5. These broadcasts are a valuable resource for analyzing the behavior of 2.1.5 and comparing it to 3.0.5.
