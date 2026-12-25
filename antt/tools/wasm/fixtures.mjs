// Copyright 2026 Anthropic PBC
// SPDX-License-Identifier: Apache-2.0
// Modified by the Open Rattle contributors, 2026.
//
// Runs `antt check` on the fixtures in the WebAssembly build, under Node's WASI, and says where its
// verdict differs from the native build's: the same files, the same flags, the exit status and the
// printed lines compared (times, this machine's paths and the cache statistics are not part of a verdict).
//
//   node tools/wasm/fixtures.mjs --wasm target/wasm32-wasip1/release/antt.wasm \
//        --native target/release/antt [--jobs 8] [--filter TEXT | --list FILE] [--cache DIR] [--limit N] \
//        [--known tools/wasm/known-differences.txt] [--stack-kib 1100]
//
// What fails, always: a module that traps, and a fixture that the module ACCEPTS where native does not (counted on its own;
// no file can excuse it). A difference that is not named in the known-differences file fails too. The file names the fixtures
// on which the module ends in a limit of its own (its stack budget, its memory) where native answers, each with
// the two exit statuses; such a difference is printed and counted, and does not fail. A fixture that the file names and that
// no longer differs is reported (so that the file can shrink), and does not fail. A --filter or --list that selects nothing is an error.
//
// --stack-kib is the module's stack budget: 1100 unless it is given, which is what the project's web page sets (the module's own
// default is 900, where a proof by `grind` on 32-bit numbers already ends in the limit).
//
// Without --native it only runs the module and reports exit statuses next to what the directory says
// (accept/ 0, reject/ 1). Run it from antt's folder. Node 22.22.3 or later (exnref exceptions).
import { WASI } from "node:wasi";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { spawnSync } from "node:child_process";
import { Worker, isMainThread, parentPort, workerData } from "node:worker_threads";

const here = process.cwd();

function arg(name, fallback) {
  const i = process.argv.indexOf(`--${name}`);
  return i < 0 ? fallback : process.argv[i + 1];
}

function walk(dir, out) {
  for (const e of fs.readdirSync(dir, { withFileTypes: true }).sort((a, b) => (a.name < b.name ? -1 : 1))) {
    const p = path.join(dir, e.name);
    if (e.isDirectory()) walk(p, out);
    else if (e.name.endsWith(".antt")) out.push(p);
  }
}

/** The flags that a fixture's header asks for (`-- flags: --allow-holes`). */
function flagsOf(file) {
  const flags = [];
  for (const line of fs.readFileSync(file, "utf8").split("\n").slice(0, 12)) {
    const m = /^-- flags:\s*(.*)$/.exec(line);
    if (m) flags.push(...m[1].trim().split(/\s+/).filter(Boolean));
  }
  return flags;
}

/** The lines that tell a verdict: the times and the paths of this machine are not part of it. */
function normal(text) {
  return text
    .replaceAll("\r\n", "\n")
    .split("\n")
    .map((l) =>
      l
        .replaceAll(here + "/", "/")
        .replace(/\b\d+(\.\d+)?\s?(ms|s|µs|us)\b/g, "T")
        .replace(/\/tmp\/[^\s:]*/g, "TMP")
        // the cache statistics of the summary line say what an earlier run left in the cache, not what was decided
        .replace(/(\d+ declaration\(s\) admitted, \d+ rejected, \d+ with holes[^;]*);.*/, "$1"),
    )
    .join("\n")
    .trim();
}

async function runWasm(module, file, flags, cache, stackKib) {
  const out = path.join(os.tmpdir(), `antt-wasm-${process.pid}-${Math.random().toString(36).slice(2)}`);
  const fd = fs.openSync(out, "w+");
  const wasi = new WASI({
    version: "preview1",
    args: ["antt", "check", ...flags, file],
    env: { ANTT_CACHE_DIR: "/cache", ANTT_STACK_KIB: stackKib },
    preopens: { "/": here, "/cache": cache },
    stdout: fd,
    stderr: fd,
    returnOnExit: true,
  });
  let status;
  let trap = null;
  try {
    const instance = await WebAssembly.instantiate(module, wasi.getImportObject());
    status = wasi.start(instance);
  } catch (e) {
    trap = String(e && e.message ? e.message : e);
    status = -1;
  }
  fs.closeSync(fd);
  const text = fs.readFileSync(out, "utf8");
  fs.unlinkSync(out);
  return { status, text, trap };
}

function runNative(bin, file, flags, cache) {
  const r = spawnSync(bin, ["check", ...flags, file], {
    cwd: here,
    env: { ...process.env, ANTT_CACHE_DIR: cache },
    encoding: "utf8",
    maxBuffer: 1 << 28,
  });
  return { status: r.status ?? -1, text: (r.stdout ?? "") + (r.stderr ?? "") };
}

async function job({ wasm, native, cacheWasm, cacheNative, stackKib, files }) {
  const module = await WebAssembly.compile(fs.readFileSync(wasm));
  const results = [];
  for (const file of files) {
    const rel = path.relative(here, file).replaceAll("\\", "/");
    const flags = flagsOf(file);
    const w = await runWasm(module, rel, flags, cacheWasm, stackKib);
    const n = native ? runNative(native, rel, flags, cacheNative) : null;
    const expected = rel.includes("/reject/") ? 1 : rel.includes("/accept/") ? 0 : null;
    results.push({
      file: rel,
      wasm: w.status,
      trap: w.trap,
      native: n ? n.status : null,
      expected,
      same: n ? n.status === w.status && normal(n.text) === normal(w.text) : null,
      wasmText: w.text.slice(0, 600),
      nativeText: n ? n.text.slice(0, 600) : null,
    });
  }
  return results;
}

if (isMainThread) {
  const wasm = arg("wasm");
  const native = arg("native", null);
  const jobs = Number(arg("jobs", 4));
  const filter = arg("filter", "");
  const listFile = arg("list", null);
  const knownFile = arg("known", path.join(here, "tools/wasm/known-differences.txt"));
  const limit = Number(arg("limit", 0));
  const stackKib = arg("stack-kib", "1100");
  if (!/^[1-9]\d*$/.test(stackKib)) {
    console.error(`--stack-kib is a whole number of KiB, not ${JSON.stringify(stackKib)}`);
    process.exit(2);
  }
  const cacheWasm = path.resolve(arg("cache", path.join(os.tmpdir(), "antt-wasm-cache")));
  const cacheNative = path.resolve(arg("native-cache", path.join(os.tmpdir(), "antt-native-cache")));
  fs.mkdirSync(cacheWasm, { recursive: true });
  fs.mkdirSync(cacheNative, { recursive: true });
  // the fixtures that can be run, and the ones that this run selects
  let files = [];
  walk(path.join(here, "fixtures"), files);
  const rel = (f) => path.relative(here, f).replaceAll("\\", "/");
  if (listFile) {
    const named = fs.readFileSync(listFile, "utf8").split("\n").map((l) => l.replace(/#.*/, "").trim()).filter(Boolean);
    const known = new Set(files.map(rel));
    const missing = named.filter((n) => !known.has(n));
    if (missing.length) {
      console.error(`${listFile} names fixtures that do not exist: ${missing.join(", ")}`);
      process.exit(2);
    }
    const wanted = new Set(named);
    files = files.filter((f) => wanted.has(rel(f)));
  }
  files = files.filter((f) => f.replaceAll("\\", "/").includes(filter));
  // the core fixtures and the surface ones: a project's own files (Lib.antt, modules) are checked as files too
  if (limit) files = files.slice(0, limit);
  if (files.length === 0) {
    console.error(`no fixture is selected (filter ${JSON.stringify(filter)}${listFile ? `, list ${listFile}` : ""}): that is an error, not a pass`);
    process.exit(2);
  }
  // the differences that are known: "PATH wasm=STATUS native=STATUS", and what follows a # is the reason
  const knownDifferences = new Map();
  if (native && fs.existsSync(knownFile)) {
    for (const line of fs.readFileSync(knownFile, "utf8").split("\n")) {
      const text = line.replace(/#.*/, "").trim();
      if (!text) continue;
      const m = /^(\S+)\s+wasm=(-?\d+)\s+native=(-?\d+)$/.exec(text);
      if (!m) {
        console.error(`${knownFile}: a line that is not "PATH wasm=N native=N": ${line}`);
        process.exit(2);
      }
      if (m[2] === "0" && m[3] !== "0") {
        console.error(`${knownFile}: ${m[1]} is a fixture that the module accepts and native does not; no file can excuse that`);
        process.exit(2);
      }
      knownDifferences.set(m[1], { wasm: Number(m[2]), native: Number(m[3]) });
    }
  }
  const shares = Array.from({ length: jobs }, (_, i) => files.filter((_, k) => k % jobs === i));
  const all = (
    await Promise.all(
      shares.map(
        (share) =>
          new Promise((resolve, reject) => {
            const w = new Worker(new URL(import.meta.url), {
              workerData: { wasm, native, cacheWasm, cacheNative, stackKib, files: share },
              execArgv: ["--no-warnings"],
            });
            w.on("message", resolve);
            w.on("error", reject);
          }),
      ),
    )
  ).flat();
  const traps = all.filter((r) => r.trap);
  const differs = native ? all.filter((r) => r.same === false) : [];
  // the one difference that is never a limit: the module says yes where native does not
  const accepts = differs.filter((r) => r.wasm === 0 && r.native !== 0);
  const isKnown = (r) => {
    const k = knownDifferences.get(r.file);
    return k !== undefined && k.wasm === r.wasm && k.native === r.native;
  };
  const known = differs.filter((r) => !accepts.includes(r) && isKnown(r));
  const fresh = differs.filter((r) => !accepts.includes(r) && !isKnown(r));
  const against = all.filter((r) => r.expected !== null && r.wasm !== r.expected && r.wasm !== -1);
  fs.writeFileSync("wasm-fixtures.json", JSON.stringify(all, null, 1));
  console.log(`fixtures run: ${all.length}`);
  console.log(`traps (module died, no verdict): ${traps.length}`);
  if (native) {
    console.log(`MODULE ACCEPTS WHERE NATIVE DOES NOT: ${accepts.length}`);
    console.log(`differ from native, and named in ${path.relative(here, knownFile)}: ${known.length}`);
    console.log(`differ from native, and NOT named there: ${fresh.length}`);
  }
  console.log(`status other than the directory says (accept 0 / reject 1; informational): ${against.length}`);
  for (const r of traps) console.log(`TRAP ${r.file}: wasm ${r.wasm} ${r.trap}`);
  for (const r of accepts) console.log(`ACCEPTS ${r.file}: wasm ${r.wasm}, native ${r.native}`);
  for (const r of fresh) console.log(`NEW ${r.file}: wasm=${r.wasm} native=${r.native}\n    wasm:   ${r.wasmText.split("\n")[0].slice(0, 200)}\n    native: ${r.nativeText.split("\n")[0].slice(0, 200)}`);
  for (const r of known) console.log(`known ${r.file}: wasm=${r.wasm} native=${r.native}`);
  // a whole run can say which names of the file are no longer needed
  if (native && !listFile && !filter && !limit) {
    const seen = new Set(differs.map((r) => r.file));
    const stale = [...knownDifferences.keys()].filter((k) => !seen.has(k));
    if (stale.length) console.log(`named in the file and no longer different (${stale.length}; they may be taken out): ${stale.join(", ")}`);
  }
  process.exit(traps.length || accepts.length || fresh.length ? 1 : 0);
} else {
  parentPort.postMessage(await job(workerData));
}
