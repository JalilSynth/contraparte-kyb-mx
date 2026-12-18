"""Official public lists: where they are and how to read them.

Every parser returns `Entity` records with the same fields, so the matcher never needs
to know which list a hit came from. Files are read from a local folder; `fetch` downloads
them from the publisher. Nothing here sends a screened name anywhere.
"""

from __future__ import annotations

import csv
import io
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field, asdict
from pathlib import Path

from . import rfc as rfc_mod

SAT_BASE = "https://wu1agsprosta001.blob.core.windows.net/agsc-publicaciones/Datos_abiertos"

# file name -> (url, list id)
SOURCES: dict[str, tuple[str, str]] = {
    "Listado_completo_69-B.csv": (f"{SAT_BASE}/Documents_AGAFF/Listado_completo_69-B.csv", "SAT_69B"),
    "Listado_69_B_Bis_Completo.csv": (f"{SAT_BASE}/Documents_AGGC/Listado_69_B_Bis_Completo.csv", "SAT_69B_BIS"),
    "No_localizados.csv": (f"{SAT_BASE}/Documents_AGR/No_localizados.csv", "SAT_69_NO_LOCALIZADOS"),
    "Firmes.csv": (f"{SAT_BASE}/Documents_AGR/Firmes.csv", "SAT_69_FIRMES"),
    "Sentencias.csv": (f"{SAT_BASE}/Documents_AGR/Sentencias.csv", "SAT_69_SENTENCIAS"),
    "sdn.csv": ("https://www.treasury.gov/ofac/downloads/sdn.csv", "OFAC_SDN"),
    "alt.csv": ("https://www.treasury.gov/ofac/downloads/alt.csv", "OFAC_SDN"),
    "un.xml": ("https://scsanctions.un.org/resources/xml/en/consolidated.xml", "UN"),
}

# What each list means, and how serious a hit is. Severity drives the traffic light.
LISTS: dict[str, dict] = {
    "SAT_69B": {
        "name": "SAT Art. 69-B CFF (EFOS: operaciones presuntamente inexistentes)",
        "authority": "SAT",
        "url": "https://www.sat.gob.mx/minisitio/DatosAbiertos/contribuyentes_publicados.html",
    },
    "SAT_69B_BIS": {
        "name": "SAT Art. 69-B Bis CFF (transmisión indebida de pérdidas fiscales)",
        "authority": "SAT",
        "url": "https://www.sat.gob.mx/minisitio/DatosAbiertos/contribuyentes_publicados.html",
    },
    "SAT_69_NO_LOCALIZADOS": {
        "name": "SAT Art. 69 CFF: contribuyentes no localizados",
        "authority": "SAT",
        "url": "https://www.sat.gob.mx/minisitio/DatosAbiertos/contribuyentes_publicados.html",
    },
    "SAT_69_FIRMES": {
        "name": "SAT Art. 69 CFF: créditos fiscales firmes",
        "authority": "SAT",
        "url": "https://www.sat.gob.mx/minisitio/DatosAbiertos/contribuyentes_publicados.html",
    },
    "SAT_69_SENTENCIAS": {
        "name": "SAT Art. 69 CFF: sentencia condenatoria por delito fiscal",
        "authority": "SAT",
        "url": "https://www.sat.gob.mx/minisitio/DatosAbiertos/contribuyentes_publicados.html",
    },
    "OFAC_SDN": {
        "name": "OFAC Specially Designated Nationals (EE. UU.)",
        "authority": "OFAC",
        "url": "https://sanctionslist.ofac.treas.gov/Home/SdnList",
    },
    "UN": {
        "name": "Lista Consolidada del Consejo de Seguridad de la ONU",
        "authority": "ONU",
        "url": "https://main.un.org/securitycouncil/es/content/un-sc-consolidated-list",
    },
}

# severity by (list, status). ALTO = do not operate / CFDI without fiscal effect,
# MEDIO = review before operating, INFO = was listed and cleared.
SEVERITY = {
    ("SAT_69B", "DEFINITIVO"): "ALTO",
    ("SAT_69B", "PRESUNTO"): "ALTO",
    ("SAT_69B", "DESVIRTUADO"): "INFO",
    ("SAT_69B", "SENTENCIA FAVORABLE"): "INFO",
    ("SAT_69B_BIS", "DEFINITIVO"): "ALTO",
    ("SAT_69B_BIS", "PRESUNTO"): "ALTO",
    ("SAT_69B_BIS", "SENTENCIA FAVORABLE"): "INFO",
    ("SAT_69_NO_LOCALIZADOS", "*"): "MEDIO",
    ("SAT_69_FIRMES", "*"): "MEDIO",
    ("SAT_69_SENTENCIAS", "*"): "ALTO",
    ("OFAC_SDN", "*"): "ALTO",
    ("UN", "*"): "ALTO",
}


def severity(list_id: str, status: str) -> str:
    s = (status or "").upper().strip()
    return SEVERITY.get((list_id, s)) or SEVERITY.get((list_id, "*")) or "MEDIO"


@dataclass
class Entity:
    id: str
    list_id: str
    name: str
    aliases: list[str] = field(default_factory=list)
    rfc: str = ""
    curp: str = ""
    kind: str = ""  # moral, fisica, individual, entity, vessel, aircraft
    status: str = ""
    country: str = ""
    program: str = ""
    date: str = ""
    remarks: str = ""

    @property
    def severity(self) -> str:
        return severity(self.list_id, self.status)

    def to_dict(self) -> dict:
        d = asdict(self)
        d["severity"] = self.severity
        return d


def _clean(v: str | None) -> str:
    v = (v or "").strip()
    return "" if v in {"-0-", "-0- "} else re.sub(r"\s+", " ", v)


def _list_name(raw: str) -> str:
    """SAT names sometimes carry a court note after '//' or are replaced by
    'Información suprimida...' by court order. Keep only a real name."""
    name = _clean(raw).split("//")[0].strip()
    if re.match(r"(?i)informaci[oó]n suprimida", name):
        return ""
    return name


def _rfc_kind(rfc: str) -> str:
    if len(rfc) == 12:
        return "moral"
    if len(rfc) == 13:
        return "fisica"
    return ""


def read_text(path: Path) -> str:
    raw = path.read_bytes()
    for enc in ("utf-8", "cp1252", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("latin-1", errors="replace")


def _header_index(rows: list[list[str]]) -> int:
    for i, r in enumerate(rows[:10]):
        if any(c.strip().upper() == "RFC" for c in r):
            return i
    raise ValueError("header row not found")


def parse_sat_69b(path: Path, list_id: str = "SAT_69B") -> list[Entity]:
    rows = list(csv.reader(io.StringIO(read_text(path))))
    h = _header_index(rows)
    header = [c.strip() for c in rows[h]]
    idx_rfc = header.index("RFC")
    idx_name = header.index("Nombre del Contribuyente")
    idx_status = header.index("Situación del contribuyente")
    # first column holding a publication date, used as the listing date
    date_cols = [i for i, c in enumerate(header) if c.lower().startswith("publicación")]
    out = []
    for r in rows[h + 1:]:
        if len(r) <= idx_status or not r[idx_rfc].strip():
            continue
        rfc = r[idx_rfc].strip().upper()
        date = next((r[i].strip() for i in date_cols if i < len(r) and r[i].strip()), "")
        out.append(Entity(
            id=f"{list_id}:{rfc}", list_id=list_id, name=_list_name(r[idx_name]), rfc=rfc,
            kind=_rfc_kind(rfc), status=_clean(r[idx_status]).upper(), country="MX", date=date,
        ))
    return out


def _key(k: str | None) -> str:
    from .normalize import strip_accents

    return strip_accents((k or "").strip()).upper()


def parse_sat_69(path: Path, list_id: str) -> list[Entity]:
    reader = csv.DictReader(io.StringIO(read_text(path)))
    out = []
    seen = set()
    for r in reader:
        r = {_key(k): (v or "") for k, v in r.items()}
        rfc = r.get("RFC", "").strip().upper()
        if not rfc or rfc in seen:
            continue
        seen.add(rfc)
        tipo = r.get("TIPO PERSONA", "").strip().upper()
        out.append(Entity(
            id=f"{list_id}:{rfc}", list_id=list_id, name=_list_name(r.get("RAZON SOCIAL")), rfc=rfc,
            kind={"F": "fisica", "M": "moral"}.get(tipo, _rfc_kind(rfc)),
            status=_clean(r.get("SUPUESTO")).upper(), country="MX",
            date=_clean(r.get("FECHA DE PRIMERA PUBLICACION") or r.get("FECHAS DE PRIMERA PUBLICACION")), remarks=_clean(r.get("ENTIDAD FEDERATIVA")),
        ))
    return out


_RFC_IN_REMARKS = re.compile(r"R\.?F\.?C\.?\s*([A-Z&Ñ]{3,4}\d{6}[A-Z0-9]{3})")
_CURP_IN_REMARKS = re.compile(r"C\.?U\.?R\.?P\.?\s*([A-Z]{4}\d{6}[HM][A-Z]{5}[A-Z0-9]\d)")
_AKA_IN_REMARKS = re.compile(r"[af]\.k\.a\.,?\s*'([^']+)'")
_COUNTRY_IN_REMARKS = re.compile(r"nationality ([A-Za-z ]+?)[;.]")


def parse_ofac(sdn_path: Path, alt_path: Path | None = None) -> list[Entity]:
    """OFAC SDN CSV (no header): ent_num, name, type, program, title, call sign, vessel
    fields..., remarks. Mexican RFC and CURP numbers appear inside the remarks, which
    lets a Mexican RFC hit an OFAC entry exactly."""
    alts: dict[str, list[str]] = {}
    if alt_path and alt_path.exists():
        for r in csv.reader(io.StringIO(read_text(alt_path))):
            if len(r) >= 4:
                alts.setdefault(r[0].strip(), []).append(_clean(r[3]))
    out = []
    for r in csv.reader(io.StringIO(read_text(sdn_path))):
        if len(r) < 12 or not r[0].strip().isdigit():
            continue
        ent, name, typ, program, remarks = r[0].strip(), _clean(r[1]), _clean(r[2]), _clean(r[3]), _clean(r[11])
        rfcs = _RFC_IN_REMARKS.findall(remarks)
        curps = _CURP_IN_REMARKS.findall(remarks)
        aliases = list(dict.fromkeys(alts.get(ent, []) + _AKA_IN_REMARKS.findall(remarks)))
        m = _COUNTRY_IN_REMARKS.search(remarks)
        out.append(Entity(
            id=f"OFAC_SDN:{ent}", list_id="OFAC_SDN", name=name, aliases=[a for a in aliases if a],
            rfc=rfcs[0] if rfcs else "", curp=curps[0] if curps else "",
            kind=typ or "entity", program=program, country=(m.group(1).strip() if m else ""),
            remarks=remarks[:500],
        ))
    return out


def _txt(el, tag: str) -> str:
    x = el.find(tag)
    return _clean(x.text) if x is not None and x.text else ""


def parse_un(path: Path) -> list[Entity]:
    root = ET.fromstring(path.read_bytes())
    out = []
    for ind in root.iter("INDIVIDUAL"):
        parts = [_txt(ind, t) for t in ("FIRST_NAME", "SECOND_NAME", "THIRD_NAME", "FOURTH_NAME")]
        name = " ".join(p for p in parts if p)
        aliases = [_clean(a.findtext("ALIAS_NAME")) for a in ind.iter("INDIVIDUAL_ALIAS")]
        nat_el = ind.find("NATIONALITY")
        nat = [_clean(v.text) for v in nat_el.findall("VALUE") if v.text] if nat_el is not None else []
        out.append(Entity(
            id=f"UN:{_txt(ind, 'REFERENCE_NUMBER') or _txt(ind, 'DATAID')}", list_id="UN", name=name,
            aliases=[a for a in aliases if a], kind="individual", program=_txt(ind, "UN_LIST_TYPE"),
            date=_txt(ind, "LISTED_ON"), country=nat[0] if nat else "", remarks=_txt(ind, "COMMENTS1")[:500],
        ))
    for ent in root.iter("ENTITY"):
        aliases = [_clean(a.findtext("ALIAS_NAME")) for a in ent.iter("ENTITY_ALIAS")]
        out.append(Entity(
            id=f"UN:{_txt(ent, 'REFERENCE_NUMBER') or _txt(ent, 'DATAID')}", list_id="UN",
            name=_txt(ent, "FIRST_NAME"), aliases=[a for a in aliases if a], kind="entity",
            program=_txt(ent, "UN_LIST_TYPE"), date=_txt(ent, "LISTED_ON"), remarks=_txt(ent, "COMMENTS1")[:500],
        ))
    return out


def load_all(folder: Path) -> list[Entity]:
    """Parse every list present in `folder`. Missing files are skipped."""
    folder = Path(folder)
    ents: list[Entity] = []
    p = folder / "Listado_completo_69-B.csv"
    if p.exists():
        ents += parse_sat_69b(p, "SAT_69B")
    p = folder / "Listado_69_B_Bis_Completo.csv"
    if p.exists():
        ents += parse_sat_69b(p, "SAT_69B_BIS")
    for fname, list_id in (("No_localizados.csv", "SAT_69_NO_LOCALIZADOS"), ("Firmes.csv", "SAT_69_FIRMES"),
                           ("Sentencias.csv", "SAT_69_SENTENCIAS")):
        p = folder / fname
        if p.exists():
            ents += parse_sat_69(p, list_id)
    p = folder / "sdn.csv"
    if p.exists():
        ents += parse_ofac(p, folder / "alt.csv")
    p = folder / "un.xml"
    if p.exists():
        ents += parse_un(p)
    return ents


def fetch(folder: Path, timeout: float = 180.0) -> dict[str, int]:
    """Download every source into `folder`. Returns bytes per file."""
    import httpx

    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    sizes = {}
    with httpx.Client(follow_redirects=True, timeout=timeout, headers={"User-Agent": "contraparte-kyb-mx"}) as c:
        for fname, (url, _) in SOURCES.items():
            r = c.get(url)
            r.raise_for_status()
            (folder / fname).write_bytes(r.content)
            sizes[fname] = len(r.content)
    return sizes


def list_dates(folder: Path) -> dict[str, str]:
    """'Información actualizada al ...' line of the SAT files and the UN generation date."""
    out = {}
    for fname in ("Listado_completo_69-B.csv", "Listado_69_B_Bis_Completo.csv"):
        p = Path(folder) / fname
        if p.exists():
            m = re.search(r"actualizada al ([0-9]{1,2} de [a-z]+ de [0-9]{4})", read_text(p)[:600])
            if m:
                out[fname] = m.group(1)
    p = Path(folder) / "un.xml"
    if p.exists():
        m = re.search(rb'dateGenerated="([^"]+)"', p.read_bytes()[:500])
        if m:
            out["un.xml"] = m.group(1).decode()[:10]
    return out


def valid_rfc(value: str) -> bool:
    return rfc_mod.has_valid_format(value)
