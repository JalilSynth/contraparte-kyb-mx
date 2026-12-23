// Checks the browser engine against the Python package.
// golden.json holds Python's answers for benchmark queries on the same index
// (written by scripts/build_web_index.py). Runs with: node --test "site/tests/*.test.mjs"
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFile, access } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import path from "node:path";

import { Engine, jaroWinkler, phonetic, rfcCheckDigit, rfcHasValidCheckDigit, Normalizer } from "../js/engine.mjs";

const here = path.dirname(fileURLToPath(import.meta.url));
const DATA = path.join(here, "..", "data");
const hasData = await access(path.join(DATA, "meta.json")).then(() => true, () => false);
const load = async (p) => JSON.parse(await readFile(path.join(DATA, p), "utf8"));

test("jaro-winkler matches rapidfuzz on known pairs", () => {
  // values from rapidfuzz.distance.JaroWinkler.similarity
  assert.ok(Math.abs(jaroWinkler("MARTHA", "MARHTA") - 0.9611111) < 1e-6);
  assert.ok(Math.abs(jaroWinkler("TROAMX", "TROMAX") - 0.9611111) < 1e-6);
  assert.equal(jaroWinkler("ABC", "XYZ"), 0);
});

test("phonetic folds Spanish spellings like Python", () => {
  assert.equal(phonetic("VAZQUEZ"), phonetic("BASQUES"));
  assert.equal(phonetic("JIMENEZ"), phonetic("GIMENEZ"));
  assert.notEqual(phonetic("CHAVEZ"), phonetic("JAVES"));
});

test("rfc check digit", () => {
  const base = "LOGJ800101AB";
  assert.ok(rfcHasValidCheckDigit(base + rfcCheckDigit(base)));
});

test("golden: same top hit and score as Python", { skip: !hasData && "no data/ (run scripts/build_web_index.py)" }, async () => {
  const golden = JSON.parse(await readFile(path.join(here, "golden.json"), "utf8"));
  const engine = await new Engine(load).init();
  let same = 0;
  const misses = [];
  for (const g of golden) {
    const hits = await engine.searchName(g.q, { top: 5, minScore: 0.5 });
    const js = hits[0] ? [hits[0].entity.id, hits[0].score] : null;
    const py = g.hits[0] || null;
    const ok = (!js && !py) || (js && py && js[0] === py[0] && Math.abs(js[1] - py[1]) < 1e-4);
    if (ok) same++;
    else misses.push({ q: g.q, js, py });
  }
  const rate = same / golden.length;
  console.log(`agreement ${same}/${golden.length}`, misses.slice(0, 5));
  assert.ok(rate >= 0.97, `agreement ${rate}`);
});

test("normalizer matches Python canonical forms", { skip: !hasData }, async () => {
  const n = new Normalizer(await load("normalize.json"));
  assert.equal(n.tokens("ASESORES EN AVALÚOS Y ACTIVOS, S.A. DE C.V.").join(" "), "ASESORES AVALUOS ACTIVOS");
  assert.equal(n.tokens("Noida Mart S.A.S. de C.V.").join(" "), "NOIDA MART");
});

test("nameCore drops the notes typed around a name, like Python", { skip: !hasData && "no data/" }, async () => {
  const norm = new Normalizer(await load("normalize.json"));
  assert.equal(norm.nameCore("Vicente Carrillo Fuentes (proveedor nuevo)"), "VICENTE CARRILLO FUENTES");
  assert.equal(norm.nameCore("Vicente Carrillo Fuentes, socio"), "VICENTE CARRILLO FUENTES");
  assert.equal(norm.nameCore("Vicente Carrillo Fuentes - cliente desde 2019"), "VICENTE CARRILLO FUENTES");
  assert.equal(norm.nameCore("Vicente Carrillo Fuentes proveedor nuevo"), "VICENTE CARRILLO FUENTES");
  assert.equal(norm.nameCore("CARRILLO FUENTES, Vicente"), "");
  assert.equal(norm.nameCore("Tromax SA de CV"), "");
});

test("a listed name with a note after it is still found", { skip: !hasData && "no data/" }, async () => {
  const engine = await new Engine(load).init();
  const plain = await engine.searchName("Vicente Carrillo Fuentes", { top: 1 });
  const noted = await engine.searchName("Vicente Carrillo Fuentes (proveedor nuevo)", { top: 1 });
  assert.ok(plain[0] && noted[0]);
  assert.equal(noted[0].entity.id, plain[0].entity.id);
  assert.equal(noted[0].via, "name_core");
  assert.ok(noted[0].score >= 0.92);
});
