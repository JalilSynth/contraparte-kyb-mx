// Contraparte screening engine for the browser: a port of the Python package
// (normalize.py, matcher.py, screen.py, rfc.py). It reads the static index that
// scripts/build_web_index.py writes to data/, loading only the shards a query needs.
// Nothing typed here is sent anywhere: the lists come to the browser, not the reverse.
// site/tests/engine.test.mjs checks this port against Python's answers (golden.json).

const JW_MIN = 0.9;
const CANDIDATE_LIMIT = 300;
const CORE_FACTOR = 0.98; // score of the name once the notes typed around it are removed
const CHUNK_FALLBACK = 2000;

// ---------------------------------------------------------------- normalization

export class Normalizer {
  constructor(spec) {
    this.stop = new Set(spec.stopwords);
    this.abbr = spec.abbreviations;
    this.generic = new Set(spec.generic);
    this.roles = new Set(spec.role_words || []);
    const esc = (s) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    this.legal = new RegExp("(?:\\s|^)(?:" + spec.legal_forms.map(esc).join("|") + ")(?=\\s|$)", "g");
  }

  static stripAccents(text) {
    return text.normalize("NFKD").replace(/\p{M}/gu, "");
  }

  basic(text) {
    if (!text) return "";
    let t = Normalizer.stripAccents(text).toUpperCase();
    t = t.replaceAll("&", " Y ").replaceAll("@", " ");
    t = t.replace(/[^A-Z0-9 ]+/g, " ");
    return t.replace(/\s+/g, " ").trim();
  }

  removeLegalForm(text) {
    let prev = null;
    let t = ` ${text} `;
    while (prev !== t) {
      prev = t;
      t = t.replace(this.legal, " ");
    }
    return t.replace(/\s+/g, " ").trim();
  }

  tokens(name) {
    const t = this.removeLegalForm(this.basic(name));
    const out = [];
    for (let tok of t.split(" ")) {
      tok = this.abbr[tok] ?? tok;
      if (!tok || this.stop.has(tok)) continue;
      out.push(tok);
    }
    return out;
  }

  _isNote(segment) {
    const toks = this.basic(segment).split(" ").filter(Boolean);
    return toks.length > 0 && toks.every((t) => this.roles.has(t) || this.stop.has(t) || /^\d+$/.test(t));
  }

  // The name without the notes typed around it ("JUAN PEREZ (PROVEEDOR NUEVO)",
  // "JUAN PEREZ, SOCIO"), or "" when there are none. Mirrors normalize.name_core.
  nameCore(name) {
    if (!name || !this.roles.size) return "";
    const t = name.replace(/[([{][^)\]}]*[)\]}]?/g, " ");
    const parts = t.split(/\s+[-–—/|]\s+|[;,]/);
    const keep = [parts[0], ...parts.slice(1).filter((p) => !this._isNote(p))];
    const toks = this.basic(keep.join(" ")).split(" ").filter(Boolean);
    while (toks.length && this.roles.has(toks[toks.length - 1])) toks.pop();
    const core = toks.join(" ");
    return core && core !== this.basic(name) ? core : "";
  }

  isGeneric(tok) {
    return this.generic.has(tok) || tok.length <= 2;
  }
}

const PHONETIC_RULES = [
  [/^X(?=[AEIOU])/g, "J"],
  [/CH/g, "0"],
  [/LL/g, "Y"],
  [/QU/g, "K"],
  [/C(?=[EI])/g, "S"],
  [/G(?=[EI])/g, "J"],
  [/GU(?=[EI])/g, "G"],
  [/C/g, "K"],
  [/Z/g, "S"],
  [/V/g, "B"],
  [/W/g, "U"],
  [/PH/g, "F"],
  [/TH/g, "T"],
  [/SH/g, "0"],
  [/(?<!^)H/g, ""],
  [/^H/g, ""],
  [/Y$/g, "I"],
];

export function phonetic(token) {
  let t = token;
  for (const [rx, rep] of PHONETIC_RULES) t = t.replace(rx, rep);
  return t.replace(/(.)\1+/g, "$1");
}

export function shardKey(tok) {
  const p = phonetic(tok);
  return (p.slice(0, 2) || "_").padEnd(2, "_");
}

// Jaro-Winkler as rapidfuzz computes it (prefix weight 0.1, up to 4 characters).
export function jaroWinkler(a, b) {
  if (a === b) return 1;
  const la = a.length;
  const lb = b.length;
  if (!la || !lb) return 0;
  const window = Math.max(0, Math.floor(Math.max(la, lb) / 2) - 1);
  const ma = new Array(la).fill(false);
  const mb = new Array(lb).fill(false);
  let m = 0;
  for (let i = 0; i < la; i++) {
    const lo = Math.max(0, i - window);
    const hi = Math.min(i + window + 1, lb);
    for (let j = lo; j < hi; j++) {
      if (!mb[j] && a[i] === b[j]) {
        ma[i] = mb[j] = true;
        m++;
        break;
      }
    }
  }
  if (!m) return 0;
  let k = 0;
  let trans = 0;
  for (let i = 0; i < la; i++) {
    if (!ma[i]) continue;
    while (!mb[k]) k++;
    if (a[i] !== b[k]) trans++;
    k++;
  }
  const jaro = (m / la + m / lb + (m - trans / 2) / m) / 3;
  let prefix = 0;
  while (prefix < Math.min(4, la, lb) && a[prefix] === b[prefix]) prefix++;
  return jaro > 0.7 ? jaro + prefix * 0.1 * (1 - jaro) : jaro;
}

// ---------------------------------------------------------------- RFC

const CHECK_ALPHABET = "0123456789ABCDEFGHIJKLMN&OPQRSTUVWXYZ Ñ";
const RFC_RE = /^([A-ZÑ&]{3,4})(\d{2})(\d{2})(\d{2})([A-Z\d]{2})([A\d])$/;
export const GENERIC_RFCS = new Set(["XAXX010101000", "XEXX010101000"]);

export function rfcCheckDigit(base) {
  let b = base.toUpperCase();
  if (b.length === 11) b = " " + b;
  if (b.length !== 12) throw new Error("expected 11 or 12 characters");
  let total = 0;
  for (let i = 0; i < 12; i++) {
    const v = CHECK_ALPHABET.indexOf(b[i]);
    total += (v < 0 ? 0 : v) * (13 - i);
  }
  const r = 11 - (total % 11);
  return r === 11 ? "0" : r === 10 ? "A" : String(r);
}

export function rfcHasValidFormat(rfc) {
  const m = RFC_RE.exec(rfc || "");
  if (!m) return false;
  const yy = Number(m[2]);
  const mm = Number(m[3]);
  const dd = Number(m[4]);
  for (const century of [2000, 1900]) {
    const d = new Date(Date.UTC(century + yy, mm - 1, dd));
    if (d.getUTCMonth() === mm - 1 && d.getUTCDate() === dd) return true;
  }
  return false;
}

export function rfcHasValidCheckDigit(rfc) {
  if (GENERIC_RFCS.has(rfc)) return true;
  if (!rfcHasValidFormat(rfc)) return false;
  return rfcCheckDigit(rfc.slice(0, -1)) === rfc.slice(-1);
}

// ---------------------------------------------------------------- severities and texts

const SEVERITY = {
  "SAT_69B|DEFINITIVO": "ALTO", "SAT_69B|PRESUNTO": "ALTO", "SAT_69B|DESVIRTUADO": "INFO",
  "SAT_69B|SENTENCIA FAVORABLE": "INFO", "SAT_69B_BIS|DEFINITIVO": "ALTO", "SAT_69B_BIS|PRESUNTO": "ALTO",
  "SAT_69B_BIS|SENTENCIA FAVORABLE": "INFO", "SAT_69_NO_LOCALIZADOS|*": "MEDIO", "SAT_69_FIRMES|*": "MEDIO",
  "SAT_69_SENTENCIAS|*": "ALTO", "OFAC_SDN|*": "ALTO", "UN|*": "ALTO",
};

export function severity(listId, status) {
  const s = (status || "").toUpperCase().trim();
  return SEVERITY[`${listId}|${s}`] ?? SEVERITY[`${listId}|*`] ?? "MEDIO";
}

export const GUIDANCE = {
  SAT_69B: "Art. 69-B CFF: el SAT presume que este contribuyente emitió comprobantes sin operaciones reales. Si está como definitivo, sus CFDI no producen efectos fiscales; si está como presunto, el plazo para desvirtuar sigue abierto. Revise si le ha facturado y consulte a su contador sobre el art. 69-B, párrafo octavo.",
  SAT_69B_BIS: "Art. 69-B Bis CFF: transmisión indebida de pérdidas fiscales. Revise operaciones de reestructura o fusión con esta parte.",
  SAT_69_NO_LOCALIZADOS: "Art. 69 CFF: el SAT no localizó al contribuyente en su domicilio fiscal. Verifique domicilio y existencia operativa antes de contratar.",
  SAT_69_FIRMES: "Art. 69 CFF: tiene créditos fiscales firmes. Es una señal de riesgo financiero, no una prohibición para operar.",
  SAT_69_SENTENCIAS: "Art. 69 CFF: sentencia condenatoria ejecutoria por delito fiscal.",
  OFAC_SDN: "Lista SDN de OFAC (EE. UU.): bienes bloqueados y operaciones prohibidas para personas de EE. UU. Una coincidencia confirmada se escala a cumplimiento antes de operar.",
  UN: "Lista consolidada del Consejo de Seguridad de la ONU: sanciones de aplicación obligatoria en México (congelamiento de activos). Escale a su oficial de cumplimiento.",
};

export const LIGHT_TEXT = {
  ROJO: "No operar sin revisión de cumplimiento",
  AMARILLO: "Revisar antes de operar",
  VERDE: "Sin coincidencias relevantes en las listas consultadas",
};

const LEVEL_ORDER = ["confirmada", "posible", "informativa", "descartada"];
const SEV_ORDER = ["ALTO", "MEDIO", "INFO"];

// ---------------------------------------------------------------- the engine

export class Engine {
  /**
   * :param load: async (path) => parsed JSON, relative to the data folder.
   */
  constructor(load) {
    this.load = load;
    this.cache = new Map();
  }

  async init() {
    if (this.meta) return this;
    this.meta = await this.load("meta.json");
    this.norm = new Normalizer(await this.load("normalize.json"));
    this.shardSet = new Set(this.meta.shards);
    this.n = this.meta.n_records;
    return this;
  }

  async _get(path) {
    if (!this.cache.has(path)) {
      this.cache.set(path, this.load(path).catch((e) => {
        this.cache.delete(path);
        throw e;
      }));
    }
    return this.cache.get(path);
  }

  async entity(num) {
    const chunk = this.meta.chunk || CHUNK_FALLBACK;
    const rows = await this._get(`ents/${Math.floor(num / chunk)}.json`);
    const r = rows[num % chunk];
    const [id, list_id, name, rfc, curp, kind, status, country, program, date, remarks, aliases] = r;
    return { id, list_id, name, rfc, curp, kind, status, country, program, date, remarks, aliases,
             severity: severity(list_id, status) };
  }

  idfFromDf(tok, df) {
    const w = Math.log((this.n + 1) / ((df ?? 0) + 1)) + 1;
    return w * (this.norm.isGeneric(tok) ? 0.35 : 1);
  }

  static keys(toks) {
    const keys = new Set();
    for (const t of toks) {
      keys.add("t:" + t);
      keys.add("p:" + phonetic(t));
      if (t.length >= 5) keys.add("x:" + t.slice(0, 4));
    }
    return keys;
  }

  async _shards(toks) {
    const out = [];
    for (const key of new Set(toks.map(shardKey))) {
      if (this.shardSet.has(key)) out.push(await this._get(`names/${key}.json`));
    }
    return out;
  }

  _nearTokens(tok, vocab, limit = 5) {
    if (tok.length < 5) return [];
    const found = [];
    for (const v of vocab) {
      const s = jaroWinkler(tok, v);
      if (s >= JW_MIN) found.push([v, s]);
    }
    found.sort((a, b) => b[1] - a[1] || (a[0] < b[0] ? -1 : 1));
    return found.slice(0, limit).map((x) => x[0]);
  }

  _score(q, qp, qIdf, rec) {
    const ctoks = rec.toks;
    const cphon = rec.phon;
    const used = new Set();
    let matchedW = 0;
    let simSum = 0;
    let qW = 0;
    for (let i = 0; i < q.length; i++) {
      const qt = q[i];
      const qph = qp[i];
      let best = 0;
      let bestJ = -1;
      for (let j = 0; j < ctoks.length; j++) {
        if (used.has(j)) continue;
        const ct = ctoks[j];
        let s;
        if (qt === ct) s = 1;
        else if (qph === cphon[j]) s = 0.95;
        else if (qt.length >= 4 && ct.length >= 4) {
          s = jaroWinkler(qt, ct);
          if (s < JW_MIN) s = 0;
        } else if (qt.length === 1 || ct.length === 1) s = qt[0] === ct[0] ? 0.85 : 0;
        else s = 0;
        if (s > best) {
          best = s;
          bestJ = j;
        }
      }
      if (bestJ >= 0) {
        used.add(bestJ);
        const w = rec.w[bestJ];
        matchedW += w;
        simSum += best * w;
        qW += w;
      } else {
        qW += qIdf[i];
      }
    }
    const cW = rec.w.reduce((a, b) => a + b, 0);
    if (!qW || !cW) return [0, 0];
    return [(2 * simSum) / (qW + cW), matchedW];
  }

  async searchName(name, { top = 10, minScore = 0.5 } = {}) {
    await this.init();
    const best = new Map();
    await this._searchTokens(this.norm.tokens(name), 1, "name", minScore, best);
    const core = this.norm.nameCore(name);
    if (core) await this._searchTokens(this.norm.tokens(core), CORE_FACTOR, "name_core", minScore, best);
    const hits = [...best.values()].sort((a, b) => b.score - a.score).slice(0, top);
    for (const h of hits) h.entity = await this.entity(h.ent);
    return hits;
  }

  async _searchTokens(q, factor, via, minScore, best) {
    if (!q.length) return;
    const qp = q.map(phonetic);
    const shards = await this._shards(q);
    const df = {};
    for (const sh of shards) Object.assign(df, sh.df);
    const qIdf = q.map((t) => this.idfFromDf(t, df[t]));

    // records by number, each with its key set
    const recs = new Map();
    for (const sh of shards) {
      for (const r of sh.records) {
        if (!recs.has(r[0])) {
          const toks = r[3].split(" ");
          recs.set(r[0], { rid: r[0], ent: r[1], name: r[2], toks, phon: toks.map(phonetic), alias: r[4] === 1, w: r[5] });
        }
      }
    }
    let qKeys = Engine.keys(q);
    const vocab = Object.keys(df);
    for (const t of q) {
      if (!(t in df)) for (const k of Engine.keys(this._nearTokens(t, vocab))) qKeys.add(k);
    }
    const need = q.length <= 2 ? 1 : 2;
    const counted = [];
    for (const rec of recs.values()) {
      let c = 0;
      for (const k of Engine.keys(rec.toks)) if (qKeys.has(k)) c++;
      if (c >= need) counted.push([rec, c]);
    }
    counted.sort((a, b) => b[1] - a[1] || a[0].rid - b[0].rid);
    for (const [rec] of counted.slice(0, CANDIDATE_LIMIT)) {
      let [s, info] = this._score(q, qp, qIdf, rec);
      s *= factor;
      if (s < minScore) continue;
      const h = best.get(rec.ent);
      if (!h || s > h.score) best.set(rec.ent, { ent: rec.ent, matched_name: rec.name, score: s, info, is_alias: rec.alias, via });
    }
  }

  async searchRfc(rfc) {
    await this.init();
    rfc = (rfc || "").trim().toUpperCase();
    if (rfc.length < 3) return [];
    const safe = rfc.slice(0, 3).replaceAll("&", "_AMP_").replaceAll("Ñ", "_N_");
    let m;
    try {
      m = await this._get(`rfc/${safe}.json`);
    } catch {
      return [];
    }
    const nums = m[rfc] || [];
    const out = [];
    for (const n of nums) {
      const e = await this.entity(n);
      out.push({ ent: n, entity: e, matched_name: e.name, score: 1, info: 99, via: "rfc", is_alias: false });
    }
    return out;
  }

  async searchCurp(curp) {
    await this.init();
    const m = await this._get("curp.json");
    const nums = m[(curp || "").trim().toUpperCase()] || [];
    const out = [];
    for (const n of nums) {
      const e = await this.entity(n);
      out.push({ ent: n, entity: e, matched_name: e.name, score: 1, info: 99, via: "curp", is_alias: false });
    }
    return out;
  }

  // ------------------------------------------------------------ verdicts (screen.py)

  async screen({ name = "", rfc = "", curp = "", kind = "" } = {}) {
    await this.init();
    const T = this.meta.thresholds;
    name = (name || "").trim();
    rfc = (rfc || "").trim().toUpperCase().replace(/\s+/g, "");
    curp = (curp || "").trim().toUpperCase().replace(/\s+/g, "");
    const notes = [];
    const findings = [];
    if (rfc) {
      if (GENERIC_RFCS.has(rfc)) {
        notes.push(`${rfc} es un RFC genérico (público en general o extranjero): no identifica a nadie.`);
        rfc = "";
      } else if (!rfcHasValidFormat(rfc)) {
        notes.push(`El RFC ${rfc} no tiene un formato válido.`);
      } else if (!rfcHasValidCheckDigit(rfc)) {
        notes.push(`El dígito verificador del RFC ${rfc} no cuadra: puede estar mal capturado o ser falso.`);
      }
    }
    kind = kind || ({ 12: "moral", 13: "fisica" }[rfc.length] ?? "");
    const seen = new Set();
    for (const h of rfc ? await this.searchRfc(rfc) : []) {
      findings.push(Engine._identified(h, "El RFC coincide exactamente."));
      seen.add(h.entity.id);
    }
    for (const h of curp ? await this.searchCurp(curp) : []) {
      if (!seen.has(h.entity.id)) {
        findings.push(Engine._identified(h, "La CURP coincide exactamente."));
        seen.add(h.entity.id);
      }
    }
    if (name) {
      const hits = (await this.searchName(name, { top: 25, minScore: T.review })).filter((h) => !seen.has(h.entity.id));
      const strong = hits.filter((h) => h.score >= T.match);
      const ambiguous = new Set(strong.map((h) => h.entity.id)).size > T.ambiguous_at;
      if (ambiguous) {
        notes.push(`El nombre coincide con ${strong.length} registros distintos: es un nombre común y por sí solo no identifica a nadie. Agregue RFC, CURP o fecha de nacimiento.`);
      }
      for (const h of hits) findings.push(Engine._nameFinding(h, rfc, kind, ambiguous, T.match));
    }
    findings.sort((a, b) => LEVEL_ORDER.indexOf(a.level) - LEVEL_ORDER.indexOf(b.level)
      || SEV_ORDER.indexOf(a.severity) - SEV_ORDER.indexOf(b.severity) || b.score - a.score);
    const light = Engine.light(findings, T.match);
    return { query: { name, rfc, curp, kind }, light, summary: LIGHT_TEXT[light], findings: findings.slice(0, 15), notes };
  }

  static _finding(h, level, reason) {
    const e = h.entity;
    return {
      id: e.id, list_id: e.list_id, name: e.name, rfc: e.rfc, curp: e.curp, kind: e.kind, status: e.status,
      country: e.country, program: e.program, date: e.date, remarks: e.remarks, severity: e.severity,
      matched_name: h.matched_name, score: Math.round(h.score * 1e4) / 1e4, via: h.via, is_alias: h.is_alias,
      level, reason, guidance: GUIDANCE[e.list_id] || "",
    };
  }

  static _identified(h, reason) {
    if (h.entity.severity === "INFO") {
      return Engine._finding(h, "informativa", reason + " El registro está desvirtuado o con sentencia favorable.");
    }
    return Engine._finding(h, "confirmada", reason);
  }

  static _compatible(kind, e) {
    if (!kind) return true;
    const person = e.kind === "fisica" || e.kind === "individual";
    const company = e.kind === "moral" || e.kind === "entity";
    if (kind === "fisica") return !company;
    if (kind === "moral") return !person;
    return true;
  }

  static _nameFinding(h, rfc, kind, ambiguous, match) {
    const e = h.entity;
    const sc = h.score.toFixed(2);
    if (rfc && e.rfc && e.rfc !== rfc) {
      return Engine._finding(h, "descartada", `Nombre parecido, pero el RFC del listado es ${e.rfc}: es otro contribuyente.`);
    }
    if (e.severity === "INFO") {
      return Engine._finding(h, "informativa", "Nombre parecido a un registro desvirtuado o con sentencia favorable.");
    }
    if (!Engine._compatible(kind, e)) {
      return Engine._finding(h, "descartada", `Nombre parecido, pero el listado es de tipo '${e.kind}' y la consulta de tipo '${kind}'.`);
    }
    let how = h.is_alias ? "alias" : "nombre";
    if (h.via === "name_core") how += " (sin las notas escritas junto a él)";
    if (h.score >= match && !ambiguous) {
      if (e.rfc && !rfc) {
        return Engine._finding(h, "posible", `El ${how} coincide (${sc}). El listado trae RFC ${e.rfc}: confírmelo con su contraparte.`);
      }
      return Engine._finding(h, "posible", `El ${how} coincide (${sc}). Confirme con un identificador (RFC, CURP, fecha de nacimiento).`);
    }
    return Engine._finding(h, "posible", `El ${how} se parece (${sc}).`);
  }

  static light(findings, match) {
    if (findings.some((f) => f.level === "confirmada" && f.severity === "ALTO")) return "ROJO";
    if (findings.some((f) => f.level === "confirmada")) return "AMARILLO";
    if (findings.some((f) => f.level === "posible" && (f.severity === "ALTO" || f.severity === "MEDIO") && f.score >= match)) return "AMARILLO";
    if (findings.some((f) => f.level === "posible" && f.severity === "ALTO")) return "AMARILLO";
    return "VERDE";
  }
}

// ---------------------------------------------------------------- CFDI

export function parseCfdi(xmlText, DOMParserImpl = globalThis.DOMParser) {
  if (/<!DOCTYPE|<!ENTITY/i.test(xmlText.slice(0, 2000))) throw new Error("CFDI con DTD o entidades: no se procesa");
  if (!DOMParserImpl) throw new Error("DOMParser no disponible");
  const doc = new DOMParserImpl().parseFromString(xmlText, "application/xml");
  const root = doc.documentElement;
  if (!root || root.localName !== "Comprobante") throw new Error("No es un CFDI: el elemento raíz no es Comprobante");
  const find = (local) => {
    const all = root.getElementsByTagName("*");
    for (let i = 0; i < all.length; i++) if (all[i].localName === local) return all[i];
    return null;
  };
  const g = (el, k) => (el ? (el.getAttribute(k) || "").trim() : "");
  const emisor = find("Emisor");
  const receptor = find("Receptor");
  const timbre = find("TimbreFiscalDigital");
  return {
    emisor_rfc: g(emisor, "Rfc").toUpperCase(), emisor_nombre: g(emisor, "Nombre"),
    receptor_rfc: g(receptor, "Rfc").toUpperCase(), receptor_nombre: g(receptor, "Nombre"),
    uuid: g(timbre, "UUID").toUpperCase(), fecha: root.getAttribute("Fecha") || "",
    total: root.getAttribute("Total") || "", version: root.getAttribute("Version") || root.getAttribute("version") || "",
  };
}
