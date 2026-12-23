// The Contraparte page: one page object (App.page) that both the page's own forms and
// the assistant's site actions call, so both follow the same rules.
import { Engine, LIGHT_TEXT, parseCfdi } from "./engine.mjs";

const DATA = new URL("../data/", import.meta.url);
const MAX_BATCH = 200;
const LIST_SHORT = {
  SAT_69B: "SAT 69-B",
  SAT_69B_BIS: "SAT 69-B Bis",
  SAT_69_NO_LOCALIZADOS: "SAT 69 no localizados",
  SAT_69_FIRMES: "SAT 69 créditos firmes",
  SAT_69_SENTENCIAS: "SAT 69 sentencias",
  OFAC_SDN: "OFAC SDN",
  UN: "ONU",
};
const CANNOT = [
  "Consultar la opinión de cumplimiento (32-D) o el estado de un CFDI en el SAT: eso se hace en el portal del SAT.",
  "Revisar listas de personas políticamente expuestas (PEP), la Lista de Personas Bloqueadas de la UIF (no es pública) u otras listas privadas.",
  "Dar asesoría legal o fiscal.",
  "Guardar consultas: nada se guarda ni se envía a un servidor.",
];

async function loadJson(path) {
  const r = await fetch(new URL(path, DATA));
  if (!r.ok) throw new Error(`No se pudo leer ${path} (${r.status})`);
  return r.json();
}

function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "class") node.className = v;
    else if (k === "text") node.textContent = v;
    else node.setAttribute(k, v);
  }
  for (const c of children) if (c != null) node.append(c);
  return node;
}

function compactFinding(f) {
  const out = {
    list: LIST_SHORT[f.list_id] || f.list_id, level: f.level, severity: f.severity, matched_name: f.matched_name,
    score: f.score, via: f.via, reason: f.reason, guidance: f.guidance,
  };
  for (const k of ["rfc", "status", "kind", "country", "program", "date"]) if (f[k]) out[k] = f[k];
  if (f.remarks && (f.list_id === "OFAC_SDN" || f.list_id === "UN")) out.remarks = f.remarks;
  return out;
}

function parseCsv(text) {
  const rows = [];
  let row = [];
  let cell = "";
  let quoted = false;
  for (let i = 0; i < text.length; i++) {
    const ch = text[i];
    if (quoted) {
      if (ch === '"' && text[i + 1] === '"') { cell += '"'; i++; } else if (ch === '"') quoted = false; else cell += ch;
    } else if (ch === '"') quoted = true;
    else if (ch === "," || ch === ";") { row.push(cell); cell = ""; } else if (ch === "\n" || ch === "\r") {
      if (ch === "\r" && text[i + 1] === "\n") i++;
      row.push(cell); rows.push(row); row = []; cell = "";
    } else cell += ch;
  }
  if (cell || row.length) { row.push(cell); rows.push(row); }
  return rows.filter((r) => r.some((c) => c.trim()));
}

export class Page {
  constructor(engine) {
    this.engine = engine;
    this.cfdi = null;
    this.cfdiName = "";
    this.batch = null;
    this.batchName = "";
    this.lastResult = null;
  }

  // ---------------------------------------------------------------- operations

  /** Lists, dates, counts, thresholds, benchmark and what the site cannot do. */
  async getSources() {
    await this.engine.init();
    const m = this.engine.meta;
    let benchmark = null;
    try {
      const b = await loadJson("benchmark.json");
      const c = b.matchers.contraparte.test_at_match;
      benchmark = {
        queries: b.n_test, recall: c.recall, false_alert_rate: c.false_alert_rate,
        exact_match_recall: b.matchers.exact.test_at_match.recall,
        fuzzy_wratio_recall: b.matchers.wratio.test_at_match.recall,
      };
    } catch { /* the page works without it */ }
    return {
      lists: Object.entries(m.lists).map(([id, v]) => ({ id, short: LIST_SHORT[id], name: v.name, authority: v.authority, url: v.url, records: v.count })),
      dates: m.dates, index_built: m.built_at,
      name_search_excludes: m.name_excluded.map((id) => LIST_SHORT[id]),
      rules: "ROJO solo con RFC o CURP exacto en una lista grave (69-B definitivo o presunto, sentencias, OFAC, ONU). AMARILLO cuando un nombre se parece o el registro es de riesgo medio. VERDE sin coincidencias relevantes.",
      thresholds: m.thresholds, benchmark, cannot_do: CANNOT,
      sat_portal: "https://www.sat.gob.mx/minisitio/DatosAbiertos/contribuyentes_publicados.html",
    };
  }

  /** Screen one party; shows the result on the page and returns it. */
  async screenParty({ name = "", rfc = "", curp = "", kind = "" } = {}) {
    if (!String(name).trim() && !String(rfc).trim() && !String(curp).trim()) {
      return { ok: false, reason: "Falta el nombre, el RFC o la CURP.", field: "name" };
    }
    if (kind && !["moral", "fisica"].includes(kind)) {
      return { ok: false, reason: "El tipo debe ser 'moral' (empresa) o 'fisica' (persona).", field: "kind" };
    }
    const r = await this.engine.screen({ name, rfc, curp, kind });
    this.lastResult = r;
    this.renderResult(r);
    return {
      ok: true, light: r.light, summary: r.summary, query: r.query, notes: r.notes,
      findings: r.findings.slice(0, 8).map(compactFinding),
      lists_checked: Object.keys(LIST_SHORT).length,
    };
  }

  /** The parties of the CFDI the visitor loaded on the page. */
  readUploadedCfdi() {
    if (!this.cfdi) {
      return { ok: false, reason: "No hay un CFDI cargado. Pida al visitante que arrastre el XML a la sección «Revisar un CFDI» de la página." };
    }
    return { ok: true, file: this.cfdiName, ...this.cfdi };
  }

  /** Screen every row of the CSV the visitor loaded; shows the table and returns a summary. */
  async screenUploadedBatch() {
    if (!this.batch) {
      return { ok: false, reason: "No hay una lista cargada. Pida al visitante que cargue un CSV con columnas nombre y rfc en la sección «Revisar una lista»." };
    }
    const results = [];
    for (const row of this.batch.slice(0, MAX_BATCH)) {
      const r = await this.engine.screen(row);
      results.push({ ...row, light: r.light, top: r.findings[0] ? compactFinding(r.findings[0]) : null });
    }
    this.renderBatch(results);
    const counts = { ROJO: 0, AMARILLO: 0, VERDE: 0 };
    for (const r of results) counts[r.light]++;
    return {
      ok: true, file: this.batchName, screened: results.length, skipped: Math.max(0, this.batch.length - MAX_BATCH), counts,
      flagged: results.filter((r) => r.light !== "VERDE").slice(0, 30).map((r) => ({ name: r.name, rfc: r.rfc, light: r.light, top: r.top && { list: r.top.list, matched_name: r.top.matched_name, level: r.top.level } })),
    };
  }

  // ---------------------------------------------------------------- page inputs

  loadCfdiText(text, fileName = "factura.xml") {
    const p = parseCfdi(text);
    this.cfdi = p;
    this.cfdiName = fileName;
    return p;
  }

  loadBatchText(text, fileName = "lista.csv") {
    const rows = parseCsv(text);
    if (!rows.length) return { ok: false, reason: "El archivo está vacío." };
    const head = rows[0].map((h) => h.trim().toLowerCase());
    const iName = head.findIndex((h) => ["nombre", "razon social", "razón social", "name"].includes(h));
    const iRfc = head.indexOf("rfc");
    const iCurp = head.indexOf("curp");
    if (iName < 0 && iRfc < 0) return { ok: false, reason: "El CSV necesita una columna «nombre» o «rfc»." };
    this.batch = rows.slice(1).map((r) => ({
      name: iName >= 0 ? (r[iName] || "").trim() : "", rfc: iRfc >= 0 ? (r[iRfc] || "").trim() : "",
      curp: iCurp >= 0 ? (r[iCurp] || "").trim() : "",
    })).filter((r) => r.name || r.rfc || r.curp);
    this.batchName = fileName;
    return { ok: true, rows: this.batch.length };
  }

  // ---------------------------------------------------------------- rendering

  renderResult(r) {
    const box = document.querySelector("#result");
    if (!box) return;
    box.replaceChildren();
    const who = [r.query.name, r.query.rfc, r.query.curp].filter(Boolean).join(" · ");
    box.append(el("div", { class: `light light-${r.light.toLowerCase()}`, role: "status" },
      el("span", { class: "dot", "aria-hidden": "true" }),
      el("strong", { text: r.light }), el("span", { text: ` ${LIGHT_TEXT[r.light]}` })));
    box.append(el("p", { class: "who", text: who }));
    for (const n of r.notes) box.append(el("p", { class: "note", text: n }));
    if (!r.findings.length) {
      box.append(el("p", { class: "muted", text: "Ninguna coincidencia por encima del umbral de revisión." }));
      return;
    }
    const list = el("ol", { class: "findings" });
    for (const f of r.findings.slice(0, 8)) {
      const meta = [f.rfc && `RFC ${f.rfc}`, f.status, f.program, f.date].filter(Boolean).join(" · ");
      list.append(el("li", { class: `finding level-${f.level}` },
        el("div", { class: "f-head" },
          el("span", { class: `badge sev-${f.severity.toLowerCase()}`, text: LIST_SHORT[f.list_id] || f.list_id }),
          el("span", { class: "level", text: f.level }),
          el("span", { class: "score", text: f.via.startsWith("name") ? `similitud ${f.score.toFixed(2)}` : `por ${f.via.toUpperCase()}` })),
        el("div", { class: "f-name", text: f.matched_name }),
        meta ? el("div", { class: "f-meta", text: meta }) : null,
        el("p", { class: "f-reason", text: f.reason }),
        f.level !== "descartada" && f.guidance ? el("details", {}, el("summary", { text: "Qué significa" }), el("p", { text: f.guidance })) : null));
    }
    box.append(list);
  }

  renderBatch(rows) {
    const box = document.querySelector("#batch-result");
    if (!box) return;
    box.replaceChildren();
    const table = el("table", { class: "batch" });
    table.append(el("thead", {}, el("tr", {}, ...["Nombre", "RFC", "Semáforo", "Hallazgo principal"].map((h) => el("th", { text: h })))));
    const body = el("tbody");
    for (const r of rows) {
      body.append(el("tr", {},
        el("td", { text: r.name }), el("td", { text: r.rfc }),
        el("td", {}, el("span", { class: `pill light-${r.light.toLowerCase()}`, text: r.light })),
        el("td", { text: r.top ? `${r.top.list}: ${r.top.matched_name} (${r.top.level})` : "" })));
    }
    table.append(body);
    box.append(table);
  }

  async renderSources() {
    const box = document.querySelector("#sources");
    if (!box) return;
    const s = await this.getSources();
    const rows = s.lists.map((l) => el("tr", {},
      el("td", {}, el("a", { href: l.url, rel: "noopener", target: "_blank", text: l.short })),
      el("td", { text: l.name }), el("td", { class: "num", text: l.records.toLocaleString("es-MX") })));
    box.replaceChildren(el("table", { class: "sources" },
      el("thead", {}, el("tr", {}, el("th", { text: "Lista" }), el("th", { text: "Qué es" }), el("th", { text: "Registros" }))),
      el("tbody", {}, ...rows)));
    const d = document.querySelector("#dates");
    if (d) d.textContent = `SAT 69-B actualizada al ${s.dates.SAT_69B || "?"} · ONU generada el ${s.dates.UN || "?"} · índice construido ${s.index_built}`;
    const b = document.querySelector("#bench");
    if (b && s.benchmark) {
      const pct = (x) => `${(100 * x).toFixed(1)}%`;
      b.replaceChildren(
        el("div", { class: "kpi" }, el("strong", { text: pct(s.benchmark.recall) }), el("span", { text: "de nombres alterados encontrados" })),
        el("div", { class: "kpi" }, el("strong", { text: pct(s.benchmark.false_alert_rate) }), el("span", { text: "de falsas alertas en nombres que no están en ninguna lista" })),
        el("div", { class: "kpi dim" }, el("strong", { text: pct(s.benchmark.exact_match_recall) }), el("span", { text: "lo que encuentra una búsqueda exacta (Ctrl+F)" })),
        el("div", { class: "kpi dim" }, el("strong", { text: pct(s.benchmark.fuzzy_wratio_recall) }), el("span", { text: "lo que encuentra un fuzzy matching estándar con la misma tasa de falsas alertas" })),
      );
      const n = document.querySelector("#bench-n");
      if (n) n.textContent = `${s.benchmark.queries.toLocaleString("es-MX")} consultas de prueba sobre las listas de hoy.`;
    }
  }
}

export class App {
  static page = new Page(new Engine(loadJson));

  static wire() {
    const page = App.page;
    const form = document.querySelector("#screen-form");
    const status = document.querySelector("#screen-status");
    form?.addEventListener("submit", async (ev) => {
      ev.preventDefault();
      const fd = new FormData(form);
      status.textContent = "Buscando…";
      const r = await page.screenParty({ name: fd.get("name"), rfc: fd.get("rfc"), curp: fd.get("curp"), kind: fd.get("kind") });
      status.textContent = r.ok ? "" : r.reason;
    });
    for (const btn of document.querySelectorAll("[data-example]")) {
      btn.addEventListener("click", () => {
        const ex = JSON.parse(btn.dataset.example);
        for (const k of ["name", "rfc", "curp", "kind"]) form.elements[k].value = ex[k] || "";
        form.requestSubmit();
      });
    }
    const cfdiInput = document.querySelector("#cfdi-file");
    const cfdiStatus = document.querySelector("#cfdi-status");
    const onCfdi = async (file) => {
      try {
        const p = page.loadCfdiText(await file.text(), file.name);
        cfdiStatus.textContent = `Emisor ${p.emisor_nombre || ""} (${p.emisor_rfc}). Revisando…`;
        await page.screenParty({ name: p.emisor_nombre, rfc: p.emisor_rfc });
        cfdiStatus.textContent = `CFDI ${p.uuid || ""} de ${p.emisor_nombre || p.emisor_rfc}: resultado del emisor arriba.`;
        document.querySelector("#result")?.scrollIntoView({ behavior: "smooth", block: "start" });
      } catch (e) {
        cfdiStatus.textContent = e.message;
      }
    };
    cfdiInput?.addEventListener("change", () => cfdiInput.files[0] && onCfdi(cfdiInput.files[0]));
    const drop = document.querySelector("#cfdi-drop");
    drop?.addEventListener("dragover", (e) => { e.preventDefault(); drop.classList.add("over"); });
    drop?.addEventListener("dragleave", () => drop.classList.remove("over"));
    drop?.addEventListener("drop", (e) => {
      e.preventDefault();
      drop.classList.remove("over");
      if (e.dataTransfer.files[0]) onCfdi(e.dataTransfer.files[0]);
    });
    const batchInput = document.querySelector("#batch-file");
    const batchStatus = document.querySelector("#batch-status");
    batchInput?.addEventListener("change", async () => {
      const f = batchInput.files[0];
      if (!f) return;
      const r = page.loadBatchText(await f.text(), f.name);
      if (!r.ok) { batchStatus.textContent = r.reason; return; }
      batchStatus.textContent = `Revisando ${Math.min(r.rows, MAX_BATCH)} filas…`;
      const s = await page.screenUploadedBatch();
      batchStatus.textContent = `${s.screened} revisadas: ${s.counts.ROJO} rojo, ${s.counts.AMARILLO} amarillo, ${s.counts.VERDE} verde.`;
    });
    page.renderSources().catch((e) => console.error(e));
  }
}

if (typeof window !== "undefined" && typeof document !== "undefined" && document.querySelector) {
  App.wire();
}
