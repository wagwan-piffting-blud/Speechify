# Speechify/spfy Changelog

## 2026-12-05

- **New model versions for TomNOAA and CrysMara.** The spfy engine has been updated to include new model versions for the TomNOAA and CrysMara voices. These new models improve on the previously released versions, and should provide more closely aligned and natural-sounding speech synthesis for these voices with regards to CRS accuracy. Please see the [SPEECHIFY_2_FINDINGS.md](SPEECHIFY_2_FINDINGS.md) for information on what the models do and how they work in general. The models are still in active development, and may not be fully stable yet. However, they should provide a significant improvement over the previous version.

- **Add AP-BWE reproducibility notes/checkpoints.** The repository has been updated to include notes and checkpoints for the AP-BWE process, which is used to generate the 16 kHz upscaled audio from the 8 kHz voices. These notes and checkpoints are intended to provide more context and information for those interested in the inner workings of the AP-BWE process, and to help ensure that the process can be replicated and reproduced by others. Please see the [AP-BWE repository](https://github.com/yxlu-0102/AP-BWE) and the [tombwe README](reveng/voice_cloning/tombwe/README.md) for more information on the AP-BWE process and how to use the notes/code and checkpoints.

- **Update the spfy GUI to include 16 kHz/Speechify 2 mode support.** The spfy GUI has been updated to include support for the new 16 kHz voices and Speechify 2 mode, which allows users to synthesize speech using the new model versions for TomNOAA and CrysMara. Please see the [GUI README.md](spfy/gui/README.md) for more information on how to use the GUI and its features.

- **Codebase cleanup/sweep.** The codebase has been updated to remove any remaining references to old, unused code and procedures/processes. Additionally, the codebase has been cleaned up and refactored to improve readability and maintainability. This includes removing any unused code, updating comments, and improving variable names and function signatures where appropriate.

- **Fix a bug in the WASM demo.** The WASM demo now knows when the browser cannot save the voice banks or engine to local storage, and will now display a warning message to the user if this is the case, AND fall back to remote synthesis if so. This should prevent the demo from failing silently and repeatedly attempting to download the voice banks or engine when the browser is unable to save the voice banks or engine by itself. Thanks to Discord user stormhunter264 for reporting this issue.

## 2026-12-01

- **It has officially been one year since the original Speechify for Windows patch was released on Internet Archive!** The patch has been downloaded and used by a large number of people over the past year, and has been a great success in terms of getting Speechify Tom working on modern Windows devices. Thank you to everyone who has supported the project and provided feedback over the past year. The project is still actively maintained, and I am always looking for ways to improve it. If you have any suggestions or feedback, please feel free to open an issue on the repository.

- **Speechify 2.1.5 reverse engineering update.** The spfy engine has been updated to include a new feature that allows for more accurate unit selection in Speechify 2 mode. Note this is **SEPARATE** from Speechify 4 mode, which was mostly pitch modification and WRONG. Please see the now obsolete [SPEECHIFY_4_FINDINGS.md](SPEECHIFY_4_FINDINGS.md) and NEW [SPEECHIFY_2_FINDINGS.md](SPEECHIFY_2_FINDINGS.md) for more information on the differences between the two modes, and how to use them. The new 2.1.5 feature is still in active development, and may not be fully stable yet. However, the models are now more accurate than ever before, and should produce MUCH more natural-sounding and accurate to NOAA Weather Radio speech in Speechify 2 mode. Please report any issues you encounter with this feature in the repository issue tracker.

- **A LOT of additional notes.** The repository has been updated to add over 800 new files this commit, mostly scripts, notes, etc. from the last month or so. These files are mainly relating to the Speechify 2.1.5 reverse engineering process, and are intended to provide more context and information for those interested in the inner workings of the engine. If you have trouble finding a certain file, please use the search function in your code editor or IDE/GitHub to locate it. The notes are organized into folders based on their content, and are mostly Claude output, so proceed with caution. Please feel free to explore the notes and provide feedback on their usefulness or clarity.

- **Various spfy updates.** The spfy engine has been updated to include a number of bug fixes and improvements, including better handling of certain edge cases, improved performance, and the new 2.1.5 statistical model support. Please see the [SPEECHIFY_2_FINDINGS.md](SPEECHIFY_2_FINDINGS.md) for more information on the new features and improvements in this update.

- **Voice bank/lineup changes.** The following voices are now obsolete and should not be used if you can help it:

  - **AI Mara**, **CRS Mara** - This voice has been replaced with a new and improved "CrysMara" voice, which uses Crystal as a proper base. CrysMara also includes the statistical model support from the 2.1.5 reverse engineering update, and is intended to be a more natural-sounding and accurate voice than the original AI Mara.

  - **CRS Tom** - Similar to the Mara voice, CRS Tom has been replaced with a new and improved "TomNOAA" voice, which uses a slightly modified version of Tom as a base. TomNOAA also includes the statistical model support from the 2.1.5 reverse engineering update, and is intended to be a more natural-sounding and accurate voice than the original CRS Tom.

  - **AI Craig** - Replaced with MikeCraig, which uses Craig as a base. No model for this voice as there is not enough data to make one with.

- **Update macOS runner to macOS 15.** The macOS runner has been updated to use macOS 15 for the CI runner, which is different from the minimum supported version for the macOS build of spfy (spfy supports macOS 11 and above). This change was made to ensure that the macOS build of spfy can continue to run on GitHub Actions.

- **Update more CI stuff.**

- **Update the WASM builds.**

---

## 2026-10-23

- **SAPI markup no longer splits a sentence in two.** With SAPI parsing the XML, every tag that changes the voice state (volume, emphasis, spelling) hands the engine a separate piece of text, and the SAPI DLLs spoke each piece as its own sentence. `<volume level="0">A...</volume>The National Weather Service in Paducah has issued a` came out with "The National Weather Service" starting over as a new sentence, where the original Speechify reads it as one. Both SAPI DLLs now speak consecutive pieces as one utterance, carrying the volume changes inline, and SAPI word events still point at the right characters. Rate and pitch changes, `<silence>`, `<bookmark>` and `<pron>` still start a new piece. `SPFY_SAPI_NO_MERGE=1` restores the old behavior. Thanks to GitHub user @InternOfCEOs for reporting this issue.

---

## 2026-10-20

- **Yet another edge-case fix for the spfy engine.** Apparently rate tags were causing some trouble with certain phrases, so the engine was producing 65535 ms of silence in the middle of a word/phrase because of a buffer overflow inside a certain unit of speech for Tom specifically. This has been fixed, and the engine now produces correct output for all tested phrases with rate tags. A regression test has been added to ensure that this issue does not occur again in the future.

---

## 2026-10-15

- **Fix more edge-cases and wrong behavior in the spfy engine.** More edge-cases were found where the spfy engine would produce incorrect/no output or unexpected behavior. These have been fixed alongside the previous fixes.

---

## 2026-09-29

- **Add SAPI markup support.** SAPI is similar to SSML, but has different tag names. spfy allows for either/or, see the [SPFY_README.md](SPFY_README.md) for more information on how to use SAPI markup in spfy.

- **Fix some small bugs related to pauses and rate tags.** The `\!p` pause tag was not being applied correctly in some cases, leading to incorrect timing in the synthesized speech. This has been fixed, and the `\!p` tag now works as expected. Additionally, the `\!r` rate tags were not being applied correctly in some cases, leading to incorrect speech speed. This has also been fixed, and the `\!r` tags now work as expected.

- **The "I am speed" commit, part 1.** The spfy engine now runs faster than ever before, with significant optimizations to the CPU core and memory model. There is now a full static recompilation of the frontend in C (what transforms the text into something Speechify can understand and pick units for), which allows for faster execution of the core spfy engine. The static recompilation is implemented in `cpu.c` and `cpu_ops.h`, and spread across `recomp_gen_{000-007}.c` and `recomp_big_000.c`, and allows for the frontend (IBM/ECI Delta, Susan Hertz) to be compiled into the main spfy code so that it can be executed directly, rather than being interpreted at runtime/emulated. This results in significant speed improvements, especially for math-heavy MSVC code.

- **The "I am speed" commit, part 2.** Addendum to the above commit to make some more optimizations and fixes to the spfy engine.

- **Fix some very edge-case bugs related to the spfy engine.** Some very specific and rare cases were found where the spfy engine would produce incorrect output or unexpected behavior. These have been fixed, and the engine is now more robust and stable.

---

## 2026-09-25

- **Add macOS Speechify binaries to the release assets.** This is a macOS build of the spfy re-implementation engine that can be used on both types of macOS systems. It is built using the same source code as the Windows and Linux builds, and is intended to provide a native macOS experience for users who prefer to use the command line on macOS. NOTE: Does NOT include the GUI yet. It will soon, however. Builds are available for both Intel and Apple Silicon (M1/M2) Macs, as well as a single universal build.

- **Update broken workflow.**

---

## 2026-09-06

- **spfy is now BYTE-IDENTICAL with \!r[p|d]N rate tags.** spfy had a "missing feature", where the `\!r` rate tags were not being applied to the synthesized speech correctly, leading to the output being different from the original Speechify engine. This has been fixed, and spfy now produces byte-identical output with the original engine when using `\!r` rate tags. This means that using the rate tags like `\!rp120 Tom will say this sentence twenty percent faster than normal.` or `\!rd33 Tom will say this really slowly.` will now produce the same hashed output as the original Speechify engine when either `\!rpN` or `\!rdN` is used with the integer N specified (a percentage greater than zero for rp, and between 33-300 for rd, per the 2003 Speechify User's Guide).

---

## 2026-08-31

- **spfy now has a GUI!** The GUI is a simple wrapper around the CLI, and is intended to make it easier for users to synthesize speech without having to use the command line. It is built using [Tauri](https://tauri.app/) and is available for Windows, macOS, and Linux. The GUI can be launched by running `spfy_gui` from the command line, or by double-clicking the executable in the installation directory.

- Various voice and engine updates.

---

## 2026-08-22

- **spfy now tells you when there is a newer engine, or a rebuilt version of a voice you already have.** It checks at most once a week, and only when you actually use the engine - there is no background service, no scheduled task and nothing running when you are not synthesizing. `spfy_synth --check-update` asks immediately; `spfy_update --status` shows what it knows; `spfy_update --disable`, `--no-update-check` or `SPFY_NO_UPDATE_CHECK=1` turn it off, as does clearing the "Check for engine and voice updates" box in the installer (which switches it off for every account on that machine).

  - Voices are compared by **content**, not by a version string: the manifest carries each file's size and SHA-256, sizes are checked first and the hash only when they match, and a computed hash is cached against the file's size and mtime - so a 96 MB VDB is read once per rebuild, not once per check. That is what makes "CRS Mara and CRS Tom will keep being rebuilt" a thing the update check can actually notice.

  - **The SAPI voice never checks for updates itself.** It runs in-process inside Narrator and Balabolka, so on the first `Speak` it stats one small file and, at most once per process, starts a detached helper. No network call, no hashing and no window ever happens on a screen reader's thread, and the result arrives as a tray balloon that takes no focus. Verified: rendering "The quick brown fox jumps over the lazy dog." through Tom with the check firing is byte-identical to rendering it with the check disabled, and both match the CI reference hash.

- **Voices are now published as release assets**, one zip per voice plus one per language, on the rolling `voices` tag. Per voice rather than per language because a rebuilt CRS Tom is then a 107 MB download instead of the 413 MB the whole en-US bundle costs. Every zip already contains the `<lang>\<voice>\` folders, so unzipping it into `%USERPROFILE%\Documents\Speechify\` puts each file exactly where the SAPI scan looks.

- **Paulina is downloadable again without git-lfs.** Her 264 MB VDB is over GitHub's per-file push limit, which is why `es-MX/paulina/` is not in the repo - but that limit applies to files pushed *into* a repository, not to release assets, which are not git objects. Her zip is packed on a machine that has the files and published like any other; `installer/updates/external_voices.json` (1.7 KB of hashes, committed) is what lets CI carry the entry forward without repacking her. A language bundle that would be incomplete without her is not rebuilt at all, and the publish fails outright if any manifest URL names an asset nobody uploaded.

- **Alpine Linux and musl are supported now, with two statically-linked builds.** The glibc tarballs could never run there - their interpreter is `/lib64/ld-linux-x86-64.so.2` and musl systems have `/lib/ld-musl-x86_64.so.1`, which is why the failure on Alpine is the famously unhelpful "not found" on a file that plainly exists. `spfy-linux-x86_64-musl-*.tar.gz` and `spfy-linux-arm64-musl-*.tar.gz` are linked `-static` against musl: no interpreter, no `libc.so`, no version floor at all. They run on Alpine, in a `FROM scratch` container, and on glibc distros far older than anything CI can build on - so if you are ever unsure which Linux download to take, take a musl one. Verified byte-exact against the reference WAV: musl's libm does not move a single output sample.

- **The Linux and macOS builds run on far older systems now, and CI keeps them that way.** Both floors were being set by whatever machine GitHub happened to build on, silently: the Linux tarballs referenced `__isoc23_strtol@GLIBC_2.38` - a redirect Ubuntu 24.04's glibc headers introduce with no source change and no warning - so they refused to run on Debian 12, RHEL 9, Ubuntu 22.04 and **every Raspberry Pi OS bookworm install**. The Intel macOS build, meanwhile, declared a minimum of macOS 15, which excludes every Intel Mac older than 2018 - most of the machines an Intel build exists for.

  - Every Linux target now builds inside a `debian:bookworm` container (armv7 already did, and was the only leg that stayed portable), and both macOS targets set an explicit 11.0 deployment target. Neither is left to trust: `spfy/ci/build_unix.sh` reads the linked binary back - highest `GLIBC_*` symbol on Linux, `LC_BUILD_VERSION` on macOS - and fails the build if it drifts. Verified by running that check against the 2026.08.23 binary, where it correctly fires on the 2.38 reference.

- Binaries now know what version they are. `spfy_synth --version` prints the calver CI stamped in, or `dev-<sha>` for a build made by hand - and a `dev-` build is never told about an engine release, because a working copy is by definition ahead of the newest one.

- Overall engine and WASM deployment updates. Also backport the Inno installer for spfy to as far back as Windows 7. The Inno installer is the recommended way to install spfy/Speechify voices on Windows overall.

- Fix build error in WASM/Windows builds due to the recent changes made last commit. Non-CI local testing can only catch so much...

- CRS Tom is now available for use in both Speechify and spfy. See the note below for CRS Mara for more info.

- CRS Mara has been fixed to work in both Speechify and spfy reliably and more correctly than the previous build. [See the rationale for the fix here](https://github.com/wagwan-piffting-blud/Speechify/blob/a64b342f5230ccd0724ef7713496c8103e90bea9/en-US/crsmara/README.md#L228-L256). In short, the previous build of CRS Mara was not fully compatible with the Speechify base engine due to spfy_voice_vb generating a malformed container. The new build of CRS Mara has been fixed to be fully compatible with the Speechify base engine and should work correctly in both Speechify and spfy. CRS Tom revealed this issue when it was being built, and the fix has been applied to both CRS Mara and CRS Tom. If you downloaded CRS Mara before this fix, you will need to re-download the VIN **ONLY** to get the fix. If the voice crashes in Speechify, that is why. Tom should not have this issue (nor should Mara any longer), but if either do, please report it in the repository issue tracker. Thank you!

---

## 2026-08-21

- CRS Mara is now available for use in both Speechify and spfy (yes, it works in both engines just fine, though don't expect byte-identical parity with this specific voice!). This is a new voice that is partially made with real CRS-era direct synthesis from the NOAA Weather Radio archived webpages on Internet Archive, and partially with synthesis from [StyleTTS 2](https://github.com/yl4579/styletts2), a neural TTS engine known for being able to generate high-quality speech. It is a more natural-sounding voice than the original AI Mara, and is intended to be a replacement for it. Give it a try and let me know what you think! Feedback is always welcome. CRS Tom is Coming Soon™. The old AI Mara voice has been deleted, if you REALLY want it back, you can find it in the git history, but it is now considered **deprecated**.

---

## 2026-08-12

- Speechify 4 mode now works on **every** platform, not just the Windows CLI and SAPI. In the WASM builds, `\!s4m` used to turn itself on, and then synthesize as plain 3.0.5, which is the worst possible failure mode: no error, just plain, incorrect audio. Two things were missing on both: the loaded VDB's path was never recorded, so the prosody stage had nothing to derive the pitch-mark filenames from, and the pitch marks themselves (`tom8.pmdata` / `tom8.pmindex`) were never shipped with the voice. Both are fixed, and the pitch marks are staged as *optional* files so voices that have none still ship.

- **The emulator can now switch language mid-process.** `spfy_dll_emu_boot` returned early whenever *anything* was already booted, so loading a second voice in another language silently kept running through the **first** voice's front end - Spanish text phonemized by the English FE, no error anywhere. It now records which image is mapped and re-boots on a different one; `mem_init` / `cpu_reset` / `win32_reset` already reset every piece of guest state, so only the guard had to go. A re-boot frees all guest memory, so the previous FE must be closed first - `spfy_voice_free()` does, and that ordering is now the documented contract.

- Add and ship a new and improved AI Mara voice. This is very similar to the existing AI Mara cloned voice, but uses Jill as a base instead of Tom, and has a much more natural and realistic-sounding pitch contour and timbre. The new AI Mara voice is available for both Speechify and spfy usage. Give it a try and let me know what you think! Feedback is always welcome. The old AI Mara voice is still available for use, but it is now considered deprecated.

---

## 2026-08-11

- Initial release of the Speechify project changelog. This is similar to other changelogs I maintain in my other repositories (like EAS Tools).

- Comment cleanup across the spfy re-implementation engine source. Reverse-engineering references (Ghidra addresses, DLL struct offsets) and hazard notes are **kept verbatim**; commentary that restated the code has been removed and long prose truncated to its point.

- Introduction of byte-for-byte parity with the original Speechify engine in spfy. _MOST_ changes in the changelog will revolve around this engine, as it is the only one we have official source code for (because, well, we made it ourselves). The original Speechify 3.0.5 engine is, and will always remain, available for software preservation purposes.

- Introduction of Speechify 4 mode in spfy, which adds pitch modification to the synthesized speech via LP-PSOLA (Linear Predictive Pitch Synchronous Overlap and Add), which aims to produce a more natural-sounding (and closer to NOAA Weather Radio) voice. This mode is **still in active development** and is not yet considered stable enough for "mock" use. Note that audio produced in Speechify 4 mode may not be correct-sounding for certain, untested phrases or whole bulleting. If something sounds completely incorrect (specific phrases/words) or audio synthesis fails entirely/is broken under Speechify 4 mode, please report it in the repository issue tracker. More information on Speechify 4 mode is available in [SPEECHIFY_4_FINDINGS.md](SPEECHIFY_4_FINDINGS.md).

- spfy now loads **16 kHz voice databases** as well as 8 kHz ones. SpeechWorks seemingly shipped Speechify 3.0 at both rates, and the engine has always had a native 16 kHz path. Storage is chosen from the VDB's `wFormatTag`: 7 for 1-byte u-law, 1 for 16-bit PCM, and never from `blockAlign`/`bitsPerSample`, which the 8 kHz database misreports. Output rate and the WSOLA window follow the database, so durations are identical in milliseconds at either rate. Unsupported formats are now refused at load instead of being decoded into noise. Byte-for-byte parity on the 8 kHz path is unchanged with the current corpus.

- Update hash to parity with Speechify 3.0.5 engine for the reference text "The quick brown fox jumps over the lazy dog." The new hash is `86dde7edb10eb9246ae997f70742cc2f1320de30f5fcb87412a052596bae0bdb`. This hash is used to verify that the engine produces the same output as the original Speechify engine for this reference text.

- Update WASM build to succeed under CI.
