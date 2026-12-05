# host_emu: the x86 emulator that runs the vendor front end

spfy does not reimplement Speechify's text front end (text normalisation,
pronunciation, POS, phrasing, accents). It runs the vendor's own
`SWIttsFe-<lang>.dll` inside a 32-bit x86 interpreter, PE32 loader and Win32 /
MSVCR71 shim layer, all in this directory. That is why the front end is
byte-identical to the engine's on every platform: it is the engine's code.

host_emu is the only front-end backend in every build:

| build | where it is wired |
|---|---|
| desktop CMake (Windows, Linux, macOS; any pointer size) | `spfy/CMakeLists.txt` (`SPFY_FE_HOSTED`, ON by default) adds `src/fe_host/`, which adds this directory and links `spfy_fe` `PUBLIC` against `spfy_host_emu` |
| WASM | `spfy/wasm/CMakeLists.txt` adds this directory directly |
| Android | the Android project lives outside this repo and builds this directory from the repo through `SPFY_ROOT` |

Every binary that links `spfy_fe` therefore carries the emulator:
`spfy_synth`, `spfy_synth_trace`, `spfy_dump_voice`, the 32-bit SAPI DLL
(`spfy_sapi`) and the WASM module. `spfy_sapi64` does not; it runs
`spfy_synth` as a subprocess. CI builds the same way on every leg.

## Files

| file | role |
|---|---|
| `cpu.c`, `cpu_ops.h`, `emu_fast_mem.h` | x86 + x87 interpreter; ALU/flag helpers; inline guest memory access |
| `mem.c` | guest page map |
| `loader.c` | PE32 loader (`pe_load_mem`, exports, TLS, `DllMain`) |
| `win32_donor.c`, `spfy_extra_shims.c` | Win32 and MSVCR71 imports the FE DLLs pull in |
| `host_glue.c` | `call_guest` and logging |
| `spfy_dll_boot.{c,h}` | the API the rest of spfy uses (below) |
| `recomp.h`, `recomp/` | statically recompiled en-US FE functions (below) |
| `test_emu_boot.c` | smoke test |
| `build.bat` | Windows (MSYS2) standalone build of the smoke test |

The consumer is `spfy/src/fe_host/fe_host_emu.c`, which drives the FE object
through its vtable as described in [PROTOCOL.md](PROTOCOL.md).

## Data it needs

- `bin/SWIttsFe-en-US.dll`, `bin/SWIttsFe-fr-CA.dll`, `bin/SWIttsFe-es-MX.dll`.
  `spfy/src/fe_host/CMakeLists.txt` embeds each language listed in
  `SPFY_FE_LANGS` (default `en-US;fr-CA;es-MX`, en-US first as the fallback)
  into the binary with `embed_dll.py`, plus a registry that maps a voice's VCF
  language tag to its image. Nothing is read from disk at run time.
- The recompiled sources in `recomp/`, generated from
  `spfy/tools/fe_recomp/data/` (see below). They are committed; regenerating
  them is only needed when the translator changes.

## API (`spfy_dll_boot.h`)

- `spfy_dll_emu_boot(bytes, len)`: map the image, run `DllMain`. A second
  call with the same bytes is a no-op; different bytes re-map the guest from
  scratch, which is how a language switch works.
- `spfy_dll_emu_is_booted()`
- `spfy_dll_emu_get_export(name)`: guest VA of an export (`getObject`).
- `spfy_dll_emu_call(fn, args, n)`: run a guest function to completion.
- `spfy_dll_emu_alloc(n, zero)`, `spfy_dll_emu_free(va)`: guest heap.
- `spfy_dll_emu_read(va, dst, n)`, `spfy_dll_emu_write(va, src, n)`: copy
  across the host/guest boundary.
- `spfy_dll_emu_region(i, &va, &size, &name)`: enumerate mapped regions.
  Reading an unmapped VA halts the CPU, so anything that sweeps guest memory
  walks this list.

A re-boot frees all guest memory, so the previous front end must be closed
first. `spfy_voice_free()` does that; calling it before the next
`spfy_voice_load()` is the only supported order.

## Static recompilation

`recomp/` holds en-US FE functions translated to C by
`spfy/tools/fe_recomp/recomp.py` (inputs: `data/ghidra_export.jsonl.gz` from
`FeRecompExport.java`, `data/fnset.json`, `data/big_hot.json` and the DLL).
Each translated instruction calls the same helper the interpreter would, and
anything untranslated is single-stepped, so output is byte-identical by
construction. The table in `recomp_tab.c` records the image base, size and PE
timestamp it was built for; any other image (fr-CA, es-MX) runs fully
interpreted.

- `SPFY_FE_RECOMP=0` turns it off.
- `SPFY_FE_RECOMP_TRACE=<file>` logs call targets that fell back to the
  interpreter, which is how `data/fnset.json` was grown.

Gates after regenerating: master parity (`spfy/test/oracle/master_spfy_parity.py`)
and `spfy/tools/fe_recomp/data/equiv_corpus.py` (recompilation on vs off over
1,349 transcripts, byte-identical). Measured 2026-09-29 on a Ryzen 7900X, Tom,
CLI: 0.55 to 0.14 ms per input character, plus about 65 ms fixed.

Only the over-8 KB functions listed in `data/big_hot.json` are translated
(`recomp_big_*.c`, built at `-O1` because larger ones exhaust 32-bit `cc1`);
the rest are about 3% of run time and stay interpreted.

## x87 correctness

The interpreter carries four x87 fixes without which MSVC-compiled math
returns wrong results: `FSCALE` without a pop (`jit_fscale`, and opcode `D9 FD`
in `do_x87`), the `DC` register-form `FSUB`/`FSUBR`/`FDIV`/`FDIVR` operand
order, `FXAM` classification (`D9 E5`), and integer stores / `FRNDINT` honouring
the FPU control word's rounding mode (`fpu_round_rc`).

## Building and the smoke test

The library is built by the normal spfy build; nothing extra is needed. To
check the emulator alone on Linux:

```sh
cmake -S spfy/src/host_emu -B /tmp/host_emu_smoke -G Ninja \
      -DCMAKE_BUILD_TYPE=Release -DSPFY_HOST_EMU_BUILD_TESTS=ON
cmake --build /tmp/host_emu_smoke --target test_emu_boot
/tmp/host_emu_smoke/test_emu_boot bin/SWIttsFe-en-US.dll
```

It boots the DLL, calls `getObject(2)`, feeds "Hello world." and prints the
169 bytes of tagged text the FE returns. On Windows, `build.bat run` does the
same with MSYS2 mingw-w64.

## Diagnostics (environment variables)

| variable | effect |
|---|---|
| `EMU_VERBOSE=1`, `SPFY_EMU_VERBOSE=1` | import resolution, faults and boot messages |
| `EMU_IATDUMP=1` | print every import as it is registered |
| `EMU_IMPLOG=1` | log every import call with ESP and stack cleanup |
| `SPFY_ESPLOG=1` | ESP delta around every import dispatch and nested call |
| `EMU_HEAPSTAT=1` | guest heap statistics |
| `EMU_FPUTRACE=lo,hi,max` | x87 state per instruction in an EIP range; `EMU_FT8=1` adds all eight ST registers |
| `EMU_OLDBT`, `EMU_DUMPAT`, `EMU_DUMP11570IN` | one-off dumps in `cpu.c`; read the code before using them |

## History

The interpreter, loader and Win32 shims started as copies of `_emu`, an x86
VST/LADSPA plugin host of the project owner's (outside this repo), whose
`cpu.c` already carried the four x87 fixes. Local changes since: the ESP
snapshot in `win32_dispatch` (a nested import call during `_initterm`
overwrote the outer call's stack-cleanup count, so `DllMain` returned to the
image base), the MSVCR71 shims, `pe_load_mem`, the boot API, static
recompilation and inline memory access (2026-09-29), and language switching
(2026-08-12).

Until 2026-07-22 the 32-bit x86 builds used a native PE loader (`src/host/`,
`fe_host.c`) instead, with this emulator as the portable fallback. It was
removed once the emulator was byte-exact on every target, including i686,
where it costs about 7% wall clock. An in-house pure-C front end (`src/fe/`,
91.2% of engine unit IDs at its last audit) remains behind
`-DSPFY_FE_HOSTED=OFF` (desktop) and `-DSPFY_WASM_INHOUSE_FE=ON` (WASM); it is
not what ships.
