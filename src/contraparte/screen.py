"""Screening verdicts: from hits to a traffic light with evidence.

The rules are deterministic and live here, not in a prompt. The agent explains and
adjudicates, but a red light comes only from an exact identifier or a strong name match.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from . import rfc as rfc_mod
from .matcher import Hit, Index
from .sources import LISTS, Entity, load_all

# Chosen on the dev split of the benchmark (results/benchmark.json), false alert budget
# 2% for MATCH and 15% for REVIEW. Re-run scripts/run_benchmark.py after changing the matcher.
MATCH_THRESHOLD = 0.92
REVIEW_THRESHOLD = 0.80
# More than this many different parties at MATCH level means the name alone does not
# identify anyone (a common name): every hit becomes "posible".
AMBIGUOUS_AT = 3

GUIDANCE = {
    "SAT_69B": "Art. 69-B CFF: el SAT presume que este contribuyente emitió comprobantes sin "
               "operaciones reales. Si está como definitivo, sus CFDI no producen efectos fiscales; "
               "si está como presunto, el plazo para desvirtuar sigue abierto. Revise si le ha "
               "facturado y consulte a su contador sobre el art. 69-B, párrafo octavo.",
    "SAT_69B_BIS": "Art. 69-B Bis CFF: transmisión indebida de pérdidas fiscales. Revise operaciones "
                   "de reestructura o fusión con esta parte.",
    "SAT_69_NO_LOCALIZADOS": "Art. 69 CFF: el SAT no localizó al contribuyente en su domicilio fiscal. "
                             "Verifique domicilio y existencia operativa antes de contratar.",
    "SAT_69_FIRMES": "Art. 69 CFF: tiene créditos fiscales firmes. Es una señal de riesgo financiero, "
                     "no una prohibición para operar.",
    "SAT_69_SENTENCIAS": "Art. 69 CFF: sentencia condenatoria ejecutoria por delito fiscal.",
    "OFAC_SDN": "Lista SDN de OFAC (EE. UU.): bienes bloqueados y operaciones prohibidas para personas "
                "de EE. UU. Una coincidencia confirmada se escala a cumplimiento antes de operar.",
    "UN": "Lista consolidada del Consejo de Seguridad de la ONU: sanciones de aplicación obligatoria "
          "en México (congelamiento de activos). Escale a su oficial de cumplimiento.",
}

LIGHT_TEXT = {
    "ROJO": "No operar sin revisión de cumplimiento",
    "AMARILLO": "Revisar antes de operar",
    "VERDE": "Sin coincidencias relevantes en las listas consultadas",
}


@dataclass
class Finding:
    hit: Hit
    level: str  # "confirmada", "posible", "descartada", "informativa"
    reason: str

    def to_dict(self) -> dict:
        d = self.hit.to_dict()
        d.update(level=self.level, reason=self.reason, list_name=LISTS[d["list_id"]]["name"],
                 list_url=LISTS[d["list_id"]]["url"], guidance=GUIDANCE.get(d["list_id"], ""))
        return d


@dataclass
class Report:
    query: dict
    light: str
    summary: str
    findings: list[Finding] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "query": self.query,
            "light": self.light,
            "summary": self.summary,
            "findings": [f.to_dict() for f in self.findings],
            "notes": self.notes,
        }


def _kind_of_rfc(value: str) -> str:
    return {12: "moral", 13: "fisica"}.get(len(value or ""), "")


def _compatible(query_kind: str, e: Entity) -> bool:
    if not query_kind:
        return True
    person = e.kind in {"fisica", "individual"}
    company = e.kind in {"moral", "entity"}
    if query_kind == "fisica":
        return not company
    if query_kind == "moral":
        return not person
    return True


class Screener:
    def __init__(self, index: Index, list_dates: dict[str, str] | None = None):
        self.index = index
        self.list_dates = list_dates or {}

    @classmethod
    def from_folder(cls, folder: Path) -> "Screener":
        from .sources import list_dates

        return cls(Index(load_all(Path(folder))), list_dates(Path(folder)))

    def screen(self, name: str = "", rfc: str = "", curp: str = "", kind: str = "") -> Report:
        name, rfc, curp = (name or "").strip(), (rfc or "").strip().upper(), (curp or "").strip().upper()
        notes: list[str] = []
        findings: list[Finding] = []
        if rfc:
            if rfc in rfc_mod.GENERIC_RFCS:
                notes.append(f"{rfc} es un RFC genérico (público en general o extranjero): no identifica a nadie.")
                rfc = ""
            elif not rfc_mod.has_valid_format(rfc):
                notes.append(f"El RFC {rfc} no tiene un formato válido.")
            elif not rfc_mod.has_valid_check_digit(rfc):
                notes.append(f"El dígito verificador del RFC {rfc} no cuadra: puede estar mal capturado o ser falso.")
        kind = kind or _kind_of_rfc(rfc)

        seen: set[str] = set()
        for h in self.index.search_rfc(rfc) if rfc else []:
            findings.append(self._identified(h, "El RFC coincide exactamente."))
            seen.add(h.entity.id)
        for h in self.index.search_curp(curp) if curp else []:
            if h.entity.id not in seen:
                findings.append(self._identified(h, "La CURP coincide exactamente."))
                seen.add(h.entity.id)

        if name:
            hits = [h for h in self.index.search_name(name, top=25, min_score=REVIEW_THRESHOLD) if h.entity.id not in seen]
            strong = [h for h in hits if h.score >= MATCH_THRESHOLD]
            ambiguous = len({h.entity.id for h in strong}) > AMBIGUOUS_AT
            if ambiguous:
                notes.append(f"El nombre coincide con {len(strong)} registros distintos: es un nombre común y "
                             "por sí solo no identifica a nadie. Agregue RFC, CURP o fecha de nacimiento.")
            for h in hits:
                findings.append(self._name_finding(h, rfc, kind, ambiguous))

        findings.sort(key=lambda f: (["confirmada", "posible", "informativa", "descartada"].index(f.level),
                                     ["ALTO", "MEDIO", "INFO"].index(f.hit.entity.severity), -f.hit.score))
        light = self._light(findings)
        q = {"name": name, "rfc": rfc, "curp": curp, "kind": kind}
        return Report(q, light, LIGHT_TEXT[light], findings[:15], notes)

    @staticmethod
    def _identified(h: Hit, reason: str) -> Finding:
        if h.entity.severity == "INFO":
            return Finding(h, "informativa", reason + " El registro está desvirtuado o con sentencia favorable.")
        return Finding(h, "confirmada", reason)

    @staticmethod
    def _name_finding(h: Hit, rfc: str, kind: str, ambiguous: bool) -> Finding:
        e = h.entity
        if rfc and e.rfc and e.rfc != rfc:
            return Finding(h, "descartada", f"Nombre parecido, pero el RFC del listado es {e.rfc}: es otro contribuyente.")
        if e.severity == "INFO":
            return Finding(h, "informativa", "Nombre parecido a un registro desvirtuado o con sentencia favorable.")
        if not _compatible(kind, e):
            return Finding(h, "descartada", f"Nombre parecido, pero el listado es de tipo '{e.kind}' y la consulta de tipo '{kind}'.")
        how = "alias" if h.is_alias else "nombre"
        if h.via == "name_core":
            how += " (sin las notas escritas junto a él)"
        if h.score >= MATCH_THRESHOLD and not ambiguous:
            if e.rfc and not rfc:
                return Finding(h, "posible", f"El {how} coincide ({h.score:.2f}). El listado trae RFC {e.rfc}: confírmelo con su contraparte.")
            return Finding(h, "posible", f"El {how} coincide ({h.score:.2f}). Confirme con un identificador (RFC, CURP, fecha de nacimiento).")
        return Finding(h, "posible", f"El {how} se parece ({h.score:.2f}).")

    @staticmethod
    def _light(findings: list[Finding]) -> str:
        sev = lambda f: f.hit.entity.severity  # noqa: E731
        if any(f.level == "confirmada" and sev(f) == "ALTO" for f in findings):
            return "ROJO"
        if any(f.level == "confirmada" for f in findings):
            return "AMARILLO"
        if any(f.level == "posible" and sev(f) in {"ALTO", "MEDIO"} and f.hit.score >= MATCH_THRESHOLD for f in findings):
            return "AMARILLO"
        if any(f.level == "posible" and sev(f) == "ALTO" for f in findings):
            return "AMARILLO"
        return "VERDE"
