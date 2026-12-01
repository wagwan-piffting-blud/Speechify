// Does Speechify 2 mode (`\!s2m`, the voice's learned 2.1.5 selector) in the
// WASM build play exactly what the native CLI plays?
//
// The selector's models are evaluated in plain IEEE arithmetic; the native
// build pins those files to SSE to get that, and WebAssembly has nothing else.
// So the two should agree sample for sample, and this proves it, at 8 kHz and
// at 16 kHz, with the 3.0.5 path as the control on the same files.
//
//   node tools/s2m_wasm_check.mjs [voice] [--synth /path/to/spfy_synth]
//
// The voice (default tomnoaa) is read from the repo's <lang>/<voice>/ folder:
// vin, vcf, 8 and 16 kHz banks, <voice>.s215, <voice>.s2r. Also checks that a
// voice WITHOUT a model reports that. Exit 0 when every assertion holds.

import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { execFileSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import { createRequire } from "node:module";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const DIST = path.resolve(__dirname, "..", "dist");
const REPO = path.resolve(__dirname, "..", "..", "..");
const require = createRequire(import.meta.url);

const args = process.argv.slice(2);
const si = args.indexOf("--synth");
const SYNTH = si >= 0 ? args.splice(si, 2)[1]
    : (process.env.SPFY_SYNTH || "/home/wags/ctmp/spfy_build_linux32/src/cli/spfy_synth");
const voiceId = args[0] || "tomnoaa";
const TEXT = "The National Weather Service in Sioux Falls has issued a tornado warning "
           + "for southeastern South Dakota. Take cover now in the lowest floor of a sturdy building.";

function voiceDir(id) {
    for (const lang of fs.readdirSync(REPO)) {
        if (!/^[a-z]{2}-[A-Z]{2}$/.test(lang)) continue;
        const d = path.join(REPO, lang, id);
        if (fs.existsSync(path.join(d, `${id}.vin`))) return d;
    }
    console.error(`no voice folder for '${id}' under ${REPO}`);
    process.exit(2);
}

// package.json is "type":"module" and the build is ENVIRONMENT=web,worker:
// load a .cjs copy and hand it the wasm bytes (see ssml_wasm_check.mjs).
const CJS = path.join(DIST, "spfy_wasm.s2m.cjs");
fs.copyFileSync(path.join(DIST, "spfy_wasm.js"), CJS);
process.on("exit", () => { try { fs.unlinkSync(CJS); } catch { /* ignore */ } });
const createSpfyModule = require(CJS);
const errLines = [];
const mod = await createSpfyModule({
    wasmBinary: fs.readFileSync(path.join(DIST, "spfy_wasm.wasm")),
    print: () => {},
    printErr: (s) => { errLines.push(s); if (process.env.SPFY_WASM_VERBOSE) console.log(s); },
});

function put(dir, file) {
    const data = fs.readFileSync(file);
    const stream = mod.FS.open(`${dir}/${path.basename(file)}`, "w");
    for (let pos = 0; pos < data.length; pos += 1 << 24) {
        const end = Math.min(pos + (1 << 24), data.length);
        mod.FS.write(stream, data, pos, end - pos, pos);
    }
    mod.FS.close(stream);
    return data.length;
}

const initKhz = mod.cwrap("spfy_wasm_init_khz", "number", ["string", "string", "number"]);
const synth = mod.cwrap("spfy_wasm_synth", "number", ["string"]);
const s2mError = mod.cwrap("spfy_wasm_s2m_error", "string", ["string"]);
const pcmPtr = mod.cwrap("spfy_wasm_pcm_ptr", "number", []);
const pcmLen = mod.cwrap("spfy_wasm_pcm_len", "number", []);
const rate = mod.cwrap("spfy_wasm_sample_rate", "number", []);
const reset = mod.cwrap("spfy_wasm_reset", null, []);

function wasmPcm(text) {
    reset();
    const t0 = performance.now();
    const rc = synth(text);
    const ms = performance.now() - t0;
    if (rc !== 0) return { rc, ms, pcm: new Int16Array(0) };
    const n = pcmLen();
    return { rc, ms, pcm: new Int16Array(mod.HEAP16.buffer, pcmPtr(), n).slice() };
}

function nativePcm(dir, id, khz, mode) {
    const out = path.join(os.tmpdir(), `s2m_wasm_check_${process.pid}_${khz}_${mode}.wav`);
    execFileSync(SYNTH, ["-s", "--no-update-check", mode ? "-2" : "--no-s2m",
        path.join(dir, `${id}.vin`), path.join(dir, `${id}${khz}.vdb`), path.join(dir, `${id}.vcf`), TEXT, out],
    { stdio: ["ignore", "ignore", "pipe"], env: { ...process.env, SPFY_2_MODE: undefined } });
    const b = fs.readFileSync(out);
    fs.unlinkSync(out);
    let p = 12;
    while (p + 8 <= b.length) {
        const id4 = b.toString("latin1", p, p + 4), n = b.readUInt32LE(p + 4);
        if (id4 === "data") return new Int16Array(b.buffer, b.byteOffset + p + 8, n >> 1).slice();
        p += 8 + n + (n & 1);
    }
    return new Int16Array(0);
}

function same(a, b) {
    if (a.length !== b.length) return false;
    for (let i = 0; i < a.length; i++) if (a[i] !== b[i]) return false;
    return true;
}

let failed = 0;
function check(ok, what) {
    console.log(`  ${ok ? "ok  " : "FAIL"} ${what}`);
    if (!ok) failed++;
}

const dir = voiceDir(voiceId);
mod.FS.mkdir("/voice");
let bytes = 0;
for (const f of [`${voiceId}.vin`, `${voiceId}.vcf`, `${voiceId}8.vdb`, `${voiceId}16.vdb`, `${voiceId}.s215`, `${voiceId}.s2r`]) {
    const p = path.join(dir, f);
    if (fs.existsSync(p)) bytes += put("/voice", p);
    else console.log(`  (no ${f})`);
}
console.log(`${voiceId}: ${(bytes / 1048576).toFixed(0)} MiB written to the module's file system`);

for (const khz of [8, 16]) {
    if (!fs.existsSync(path.join(dir, `${voiceId}${khz}.vdb`))) continue;
    console.log(`${khz} kHz`);
    check(initKhz("/voice", voiceId, khz) === 0 && rate() === khz * 1000, `voice loads at ${khz} kHz`);
    const plain = wasmPcm(TEXT);
    check(plain.rc === 0 && same(plain.pcm, nativePcm(dir, voiceId, khz, 0)),
          `3.0.5 path: ${plain.pcm.length} samples, identical to native (${plain.ms.toFixed(0)} ms)`);
    check(s2mError("\\!s2m " + TEXT) === "", `the model is found (${s2mError("\\!s2m " + TEXT) || "no error"})`);
    const mode = wasmPcm("\\!s2m " + TEXT);
    const nat = nativePcm(dir, voiceId, khz, 1);
    check(mode.rc === 0 && same(mode.pcm, nat),
          `Speechify 2 mode: ${mode.pcm.length} samples (native ${nat.length}), identical to native (${(mode.ms / 1000).toFixed(1)} s)`);
    check(!same(mode.pcm, plain.pcm), "the mode's audio differs from the 3.0.5 path's");
    const again = wasmPcm("\\!s2m " + TEXT);
    check(same(again.pcm, mode.pcm), `a second mode render is the same (${(again.ms / 1000).toFixed(1)} s with the model already loaded)`);
}
console.log(`wasm memory after the renders: ${(mod.HEAPU8.length / 1048576).toFixed(0)} MiB`);

// A voice with no model must say so and not quietly speak in 3.0.5.
const tomDir = voiceDir("tom");
mod.FS.mkdir("/tom");
for (const f of ["tom.vin", "tom.vcf", "tom8.vdb"]) put("/tom", path.join(tomDir, f));
console.log("a voice without a model");
check(initKhz("/tom", "tom", 8) === 0, "tom loads");
const why = s2mError("\\!s2m " + TEXT);
check(/no model/.test(why), `the mode reports: ${why}`);
check(s2mError(TEXT) === "", "no report when the mode is not asked for");

console.log(failed ? `${failed} check(s) FAILED` : "all checks passed");
process.exit(failed ? 1 : 0);
