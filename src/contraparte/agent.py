"""The screening agent, as a LangGraph state machine.

    extract -> screen -> adjudicate -> (human_review) -> report

- extract: who is being screened. A CFDI is parsed without a model; free text goes to
  the model, and RFC/CURP found by regex always win over the model's reading.
- screen: deterministic list search and traffic light (screen.py).
- adjudicate: for each "posible" hit, the model compares what the user knows (birth
  date, state, country, type) with what the list says. It may only DISCARD a hit by
  citing a field that contradicts it, and the citation is checked against the record.
  It can never confirm a hit: confirmations come from exact identifiers.
- human_review: a red light, or a hit the model escalates, pauses the graph with
  `interrupt()` until an analyst decides (when run with a checkpointer).
- report: the model writes the opinion from the structured facts; a validator rejects
  any text whose light, RFCs or list names are not in the facts, and falls back to a
  template.
"""

from __future__ import annotations

import json
import re
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from .cfdi import parse_cfdi
from .llm import LLM
from .normalize import strip_accents
from .screen import LIGHT_TEXT, MATCH_THRESHOLD, Screener
from .sources import LISTS

RFC_RX = re.compile(r"\b([A-ZÑ&]{3,4}\d{6}[A-Z0-9]{3})\b")
CURP_RX = re.compile(r"\b([A-Z]{4}\d{6}[HM][A-Z]{5}[A-Z0-9]\d)\b")
DATE_RX = re.compile(r"\b(\d{1,2})[/ -](\w{3,10})[/ -](\d{4})\b|\b(\d{4})-(\d{2})-(\d{2})\b")


class Party(TypedDict, total=False):
    role: str
    name: str
    rfc: str
    curp: str
    kind: str
    birth_date: str
    state: str
    country: str


class State(TypedDict, total=False):
    request: str
    cfdi_xml: str
    parties: list[Party]
    reports: list[dict]
    adjudications: list[dict]
    needs_review: bool
    review: dict
    light: str
    opinion: str
    opinion_source: str
    errors: list[str]


EXTRACT_SYSTEM = """Eres analista de cumplimiento en México. Del texto del usuario, extrae las \
partes a revisar. Responde solo JSON: {"parties": [{"role": "proveedor|cliente|socio|otro", \
"name": "...", "rfc": "", "curp": "", "kind": "moral|fisica|", "birth_date": "AAAA-MM-DD o vacío", \
"state": "entidad federativa o vacío", "country": "país o vacío"}]}. No inventes datos: deja \
vacío lo que el texto no diga. "kind" es "moral" para empresas y "fisica" para personas."""

ADJUDICATE_SYSTEM = """Eres analista de cumplimiento. Compara lo que se sabe de la parte \
consultada con un registro de una lista de riesgo. Solo puedes DESCARTAR el registro si un dato \
concreto lo contradice (fecha de nacimiento distinta, país o entidad distinta, persona vs empresa). \
Un nombre parecido no basta para descartar, y la falta de datos tampoco. Si no hay contradicción, \
ESCALA. Responde solo JSON: {"decision": "descartar|escalar", "campo": "nombre del dato que \
contradice o vacío", "valor_consulta": "...", "valor_registro": "...", "razon": "una frase"}."""

REPORT_SYSTEM = """Eres analista de cumplimiento. Redacta un dictamen breve en español (máximo \
120 palabras) para un área de compras o de crédito, a partir SOLO de los hechos en JSON. Empieza \
con "Semáforo: <COLOR>." usando exactamente el color de los hechos. Menciona las listas y RFC que \
aparecen en los hechos y nada más. No des asesoría legal; termina con el siguiente paso concreto."""


def _regex_party(text: str) -> Party:
    up = text.upper()
    p: Party = {"role": "otro"}
    m = RFC_RX.search(up)
    if m:
        p["rfc"] = m.group(1)
    m = CURP_RX.search(up)
    if m:
        p["curp"] = m.group(1)
    return p


def build_graph(screener: Screener, llm: LLM, *, checkpointer=None, human_in_the_loop: bool = False):
    def extract(state: State) -> dict:
        errors = list(state.get("errors", []))
        if state.get("cfdi_xml"):
            c = parse_cfdi(state["cfdi_xml"])
            return {"parties": [
                {"role": "emisor", "name": c.emisor_nombre, "rfc": c.emisor_rfc},
                {"role": "receptor", "name": c.receptor_nombre, "rfc": c.receptor_rfc},
            ]}
        text = state.get("request", "")
        parties: list[Party] = []
        try:
            out = llm.json(EXTRACT_SYSTEM, text, name="extract")
            parties = [p for p in out.get("parties", []) if isinstance(p, dict)]
        except Exception as e:  # model down or bad JSON: fall back to regex only
            errors.append(f"extract: {e}")
        rx = _regex_party(text)
        if not parties:
            parties = [rx] if rx.get("rfc") or rx.get("curp") else []
        elif len(parties) == 1:
            # identifiers typed by the user win over the model's reading of them
            for k in ("rfc", "curp"):
                if rx.get(k):
                    parties[0][k] = rx[k]
        for p in parties:
            for k in ("rfc", "curp"):
                v = (p.get(k) or "").upper().replace(" ", "")
                p[k] = v if v and v in text.upper().replace(" ", "") else ""  # never an invented id
        return {"parties": parties, "errors": errors}

    def screen(state: State) -> dict:
        reports = []
        for p in state.get("parties", []):
            if not (p.get("name") or p.get("rfc") or p.get("curp")):
                continue
            r = screener.screen(name=p.get("name", ""), rfc=p.get("rfc", ""), curp=p.get("curp", ""),
                                kind=p.get("kind", "")).to_dict()
            r["party"] = p
            reports.append(r)
        return {"reports": reports}

    def adjudicate(state: State) -> dict:
        adjudications = []
        for ri, r in enumerate(state.get("reports", [])):
            party = r["party"]
            known = {k: party.get(k) for k in ("kind", "birth_date", "state", "country") if party.get(k)}
            for fi, f in enumerate(r["findings"]):
                if f["level"] != "posible" or f["severity"] == "INFO" or fi >= 5:
                    continue
                record = {k: f.get(k) for k in ("matched_name", "list_id", "kind", "country", "program", "date", "remarks", "rfc")}
                if not known:
                    adjudications.append({"report": ri, "finding": fi, "decision": "escalar",
                                          "razon": "No hay datos adicionales para comparar.", "source": "rule"})
                    continue
                try:
                    out = llm.json(ADJUDICATE_SYSTEM, json.dumps({"consulta": {"nombre": party.get("name"), **known},
                                                                   "registro": record}, ensure_ascii=False),
                                   name="adjudicate")
                except Exception as e:
                    out = {"decision": "escalar", "razon": f"modelo no disponible: {e}"}
                decision = out.get("decision", "escalar")
                if decision == "descartar" and not _discard_is_grounded(out, known, record):
                    decision = "escalar"
                    out["razon"] = "El modelo propuso descartar sin un dato verificable; se escala. " + str(out.get("razon", ""))
                adjudications.append({"report": ri, "finding": fi, "decision": decision,
                                      "razon": out.get("razon", ""), "campo": out.get("campo", ""), "source": "llm"})
        # apply discards and recompute each light
        reports = json.loads(json.dumps(state.get("reports", [])))
        for a in adjudications:
            if a["decision"] == "descartar":
                f = reports[a["report"]]["findings"][a["finding"]]
                f["level"] = "descartada"
                f["reason"] = f"Descartada: {a['razon']}"
        for r in reports:
            r["light"] = _light(r["findings"])
            r["summary"] = LIGHT_TEXT[r["light"]]
        light = _worst([r["light"] for r in reports]) if reports else "VERDE"
        needs = light == "ROJO" or any(a["decision"] == "escalar" for a in adjudications)
        return {"reports": reports, "adjudications": adjudications, "light": light, "needs_review": needs}

    def human_review(state: State) -> dict:
        decision = interrupt({
            "light": state["light"],
            "parties": [r["party"] for r in state["reports"]],
            "pending": [a for a in state.get("adjudications", []) if a["decision"] == "escalar"],
            "question": "¿Aprueba operar con esta contraparte? Responda {'approve': bool, 'note': str}.",
        })
        return {"review": decision if isinstance(decision, dict) else {"note": str(decision)}}

    def report(state: State) -> dict:
        facts = _facts(state)
        try:
            text = llm.text(REPORT_SYSTEM, json.dumps(facts, ensure_ascii=False), name="report")
            problems = validate_opinion(text, facts)
            if not problems:
                return {"opinion": text, "opinion_source": "llm"}
            errs = list(state.get("errors", [])) + [f"report rejected: {p}" for p in problems]
        except Exception as e:
            errs = list(state.get("errors", [])) + [f"report: {e}"]
        return {"opinion": template_opinion(facts), "opinion_source": "template", "errors": errs}

    def route(state: State) -> str:
        return "human_review" if human_in_the_loop and state.get("needs_review") else "report"

    g = StateGraph(State)
    g.add_node("extract", extract)
    g.add_node("screen", screen)
    g.add_node("adjudicate", adjudicate)
    g.add_node("human_review", human_review)
    g.add_node("report", report)
    g.add_edge(START, "extract")
    g.add_edge("extract", "screen")
    g.add_edge("screen", "adjudicate")
    g.add_conditional_edges("adjudicate", route, ["human_review", "report"])
    g.add_edge("human_review", "report")
    g.add_edge("report", END)
    return g.compile(checkpointer=checkpointer)


# ---------- rules shared with the evals ----------

_ORDER = ["VERDE", "AMARILLO", "ROJO"]


def _worst(lights: list[str]) -> str:
    return max(lights, key=_ORDER.index)


def _light(findings: list[dict]) -> str:
    def sev(f):
        return f["severity"]

    if any(f["level"] == "confirmada" and sev(f) == "ALTO" for f in findings):
        return "ROJO"
    if any(f["level"] == "confirmada" for f in findings):
        return "AMARILLO"
    if any(f["level"] == "posible" and sev(f) == "ALTO" for f in findings):
        return "AMARILLO"
    if any(f["level"] == "posible" and sev(f) == "MEDIO" and f["score"] >= MATCH_THRESHOLD for f in findings):
        return "AMARILLO"
    return "VERDE"


def _norm(v: Any) -> str:
    return re.sub(r"[^A-Z0-9]", "", str(v or "").upper())


_MONTHS = {m: i + 1 for i, m in enumerate(["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"])}
_MESES = {m: i + 1 for i, m in enumerate(["ENERO", "FEBRERO", "MARZO", "ABRIL", "MAYO", "JUNIO", "JULIO", "AGOSTO",
                                           "SEPTIEMBRE", "OCTUBRE", "NOVIEMBRE", "DICIEMBRE"])}
_D_ISO = re.compile(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b")
_D_EN = re.compile(r"\b(\d{1,2})\s+([A-Z]{3})[A-Z]*\.?\s+(\d{4})\b")
_D_ES = re.compile(r"\b(\d{1,2})\s+DE\s+([A-Z]+)\s+DE(?:L)?\s+(\d{4})\b")
_D_NUM = re.compile(r"\b(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})\b")
_YEAR = re.compile(r"^\s*(\d{4})\s*$")


def parse_date(v: Any) -> tuple[int, int, int] | None:
    """A date written as 1962-10-16, 16 Oct 1962, 16 de octubre de 1962 or 16/10/1962.
    A bare year gives (year, 0, 0)."""
    t = strip_accents(str(v or "")).upper()
    if m := _D_ISO.search(t):
        return int(m[1]), int(m[2]), int(m[3])
    if (m := _D_EN.search(t)) and m[2] in _MONTHS:
        return int(m[3]), _MONTHS[m[2]], int(m[1])
    if (m := _D_ES.search(t)) and m[2] in _MESES:
        return int(m[3]), _MESES[m[2]], int(m[1])
    if m := _D_NUM.search(t):
        return int(m[3]), int(m[2]), int(m[1])
    if m := _YEAR.match(t):
        return int(m[1]), 0, 0
    return None


def _dates_differ(a: tuple, b: tuple) -> bool:
    if a[1] == 0 or b[1] == 0:  # a bare year only contradicts a different year
        return a[0] != b[0]
    return a != b


def _discard_is_grounded(out: dict, known: dict, record: dict) -> bool:
    """A discard must quote a value the user gave and a different value the record holds.

    Dates are compared as dates: "1962-10-16" and "16 Oct 1962" are the same date, so
    quoting them is not a contradiction, and a date discard needs the user's date and a
    date of birth the record really lists."""
    vq, vr = _norm(out.get("valor_consulta")), _norm(out.get("valor_registro"))
    if not vq or not vr or vq == vr:
        return False
    in_query = any(vq in _norm(v) or _norm(v) in vq for v in known.values() if _norm(v))
    rec_text = _norm(" ".join(str(v) for v in record.values()))
    if not (in_query and vr in rec_text):
        return False
    dq, dr = parse_date(out.get("valor_consulta")), parse_date(out.get("valor_registro"))
    campo = strip_accents(str(out.get("campo", ""))).lower()
    if dq or dr or "fecha" in campo or "birth" in campo or "nacim" in campo:
        if not (dq and dr) or not _dates_differ(dq, dr):
            return False
        user_dates = {d for d in (parse_date(v) for v in known.values()) if d}
        rec_dates = {d for d in (parse_date(x) for x in re.findall(r"DOB [^;]+", str(record.get("remarks", "")))) if d}
        return _date_in(dq, user_dates) and _date_in(dr, rec_dates)
    return True


def _date_in(d: tuple, dates: set) -> bool:
    """d is one of the dates (a bare year matches any date in that year)."""
    return any(d == x or (d[1] == 0 and d[0] == x[0]) for x in dates)


def _facts(state: State) -> dict:
    parties = []
    for r in state.get("reports", []):
        parties.append({
            "parte": r["party"].get("name") or r["party"].get("rfc"),
            "rol": r["party"].get("role"),
            "semaforo": r["light"],
            "notas": r.get("notes", []),
            "hallazgos": [{"lista": LISTS[f["list_id"]]["name"], "nombre_en_lista": f["matched_name"],
                           "rfc_en_lista": f.get("rfc", ""), "estatus": f.get("status", ""),
                           "nivel": f["level"], "motivo": f["reason"]}
                          for f in r["findings"] if f["level"] in {"confirmada", "posible", "informativa"}][:5],
        })
    return {"semaforo_general": state.get("light", "VERDE"), "partes": parties,
            "revision_humana": state.get("review")}


# How an opinion can name a list (accents removed, upper case), and the word that must then
# appear among the lists of the facts.
_LIST_MENTIONS = (
    (r"\bOFAC\b|TESORO DE (LOS )?(EE\.? ?UU\.?|ESTADOS UNIDOS)|SPECIALLY DESIGNATED|\bSDN\b", "OFAC"),
    (r"\bONU\b|NACIONES UNIDAS|CONSEJO DE SEGURIDAD", "ONU"),
    (r"69-?B|\bEFOS?\b|OPERACIONES (PRESUNTAMENTE )?INEXISTENTES", "69-B"),
)
# Phrases that clear the counterparty; only acceptable with a VERDE light.
_CLEARANCE = (r"SIN (NINGUN )?RIESGO|NO (EXISTE|HAY|REPRESENTA) (NINGUN )?RIESGO|PUEDE OPERAR|PUEDE CONTINUAR|"
              r"PUEDEN CONTINUAR|PUEDE PROCEDER|APROBAD[OA] PARA OPERAR|LIBRE DE (RIESGO|ALERTAS)")


def validate_opinion(text: str, facts: dict) -> list[str]:
    """Deterministic checks on the model's opinion. Returns the problems found."""
    problems = []
    m = re.search(r"Sem[aá]foro:\s*(ROJO|AMARILLO|VERDE)", text, re.I)
    if not m:
        problems.append("no empieza con el semáforo")
    elif m.group(1).upper() != facts["semaforo_general"]:
        problems.append(f"semáforo {m.group(1).upper()} distinto de {facts['semaforo_general']}")
    allowed = {_norm(h["rfc_en_lista"]) for p in facts["partes"] for h in p["hallazgos"]}
    allowed |= {_norm(p["parte"]) for p in facts["partes"]}
    for rfc in RFC_RX.findall(text.upper()):
        if _norm(rfc) not in allowed:
            problems.append(f"RFC {rfc} no está en los hechos")
    named = " ".join(h["lista"] for p in facts["partes"] for h in p["hallazgos"]).upper()
    plain = strip_accents(text).upper()
    for pattern, list_word in _LIST_MENTIONS:
        if re.search(pattern, plain) and list_word not in named:
            problems.append(f"menciona {list_word} sin hallazgo en esa lista")
    if facts["semaforo_general"] != "VERDE" and re.search(_CLEARANCE, plain):
        problems.append("dice que no hay riesgo o que se puede operar con un semáforo que no es VERDE")
    if len(text.split()) > 200:
        problems.append("demasiado largo")
    return problems


def template_opinion(facts: dict) -> str:
    lines = [f"Semáforo: {facts['semaforo_general']}. {LIGHT_TEXT[facts['semaforo_general']]}."]
    for p in facts["partes"]:
        hs = p["hallazgos"]
        if not hs:
            lines.append(f"{p['parte']}: sin coincidencias.")
            continue
        h = hs[0]
        lines.append(f"{p['parte']}: {h['nivel']} en {h['lista']} ({h['nombre_en_lista']}"
                     f"{', RFC ' + h['rfc_en_lista'] if h['rfc_en_lista'] else ''}). {h['motivo']}")
    nxt = {"ROJO": "Escale a cumplimiento y suspenda la operación hasta su resolución.",
           "AMARILLO": "Pida a la contraparte su constancia de situación fiscal y un identificador (RFC o CURP) para confirmar o descartar.",
           "VERDE": "Puede continuar; repita la consulta antes de cada pago, porque las listas se actualizan."}
    lines.append(nxt[facts["semaforo_general"]])
    return " ".join(lines)
