"""Name normalization for Mexican and international counterparty names.

Screening lists write the same party in many ways: "ASESORES EN AVALÚOS Y ACTIVOS,
S.A. DE C.V.", "Asesores en Avaluos y Activos SA de CV", "AMEZCUA CONTRERAS, Jose de
Jesus". Matching works on a canonical form: no accents, upper case, no punctuation,
no legal form, no filler words. A Spanish phonetic key is kept next to it so that
spelling variants that sound the same (Vázquez / Basquez, Jiménez / Gimenez) still meet.
"""

from __future__ import annotations

import re
import unicodedata

# Legal forms, longest first so "S DE RL DE CV" is removed before "SA".
_LEGAL_FORMS = [
    "SOCIEDAD ANONIMA PROMOTORA DE INVERSION DE CAPITAL VARIABLE",
    "SOCIEDAD ANONIMA BURSATIL DE CAPITAL VARIABLE",
    "SOCIEDAD DE RESPONSABILIDAD LIMITADA DE CAPITAL VARIABLE",
    "SOCIEDAD ANONIMA DE CAPITAL VARIABLE",
    "SOCIEDAD DE RESPONSABILIDAD LIMITADA",
    "SOCIEDAD COOPERATIVA DE RESPONSABILIDAD LIMITADA",
    "SOCIEDAD CIVIL",
    "ASOCIACION CIVIL",
    "SOCIEDAD ANONIMA",
    "S DE P R DE R L DE C V", "S DE P R DE R L", "S P R DE R L", "SPR DE RL DE CV", "SPR DE RL",
    "S DE R L DE C V", "S DE RL DE CV", "S DE R L", "S DE RL", "SRL DE CV",
    "S A P I DE C V", "SAPI DE CV", "S A P I", "SAPI",
    "S A B DE C V", "SAB DE CV",
    "S A S DE C V", "SAS DE CV", "S A S", "S C P", "SCP", "S DE S S", "SPR", "S C S",
    "S A DE C V", "SA DE CV", "S A DE CV", "SA DE C V",
    "SOFOM E N R", "SOFOM ENR", "SOFOM E R", "SOFOM ER", "SOFOM", "SOFIPO",
    "S C DE R L DE C V", "S C DE R L", "SC DE RL", "SCL",
    "S A", "S C", "A C", "I A P", "IAP", "A B P", "ABP",
    "SA", "SC", "AC",
    "LIMITED LIABILITY COMPANY", "LIMITED", "LLC", "L L C", "LTD", "INC", "CORP",
    "CORPORATION", "CO", "COMPANY", "GMBH", "PLC", "LLP", "BV", "NV", "SRL", "SPA", "SAS",
]
_LEGAL_RE = re.compile(r"(?:\s|^)(?:" + "|".join(re.escape(f) for f in _LEGAL_FORMS) + r")(?=\s|$)")

STOPWORDS = frozenset(
    "DE DEL LA LAS LOS EL Y E EN THE OF AND FOR AL A".split()
)

# Words that make an entity name generic. They count less when ranking tokens.
GENERIC_TOKENS = frozenset(
    """GRUPO SERVICIOS SERVICIO COMERCIALIZADORA CONSTRUCTORA CONSULTORES CONSULTORIA
    CORPORATIVO CORPORACION INTERNACIONAL NACIONAL MEXICO MEXICANA MEXICANO
    INDUSTRIAL INDUSTRIAS EMPRESA EMPRESARIAL SOLUCIONES SISTEMAS DESARROLLOS
    DESARROLLO PROYECTOS ASESORES ASESORIA DISTRIBUIDORA OPERADORA INMOBILIARIA
    TRANSPORTES COMERCIAL INTEGRALES INTEGRAL GLOBAL TRADING HOLDING HOLDINGS
    INVESTMENTS INVESTMENT GROUP ENTERPRISES INTERNATIONAL GENERAL ESPECIALIZADOS""".split()
)

_ABBREVIATIONS = {
    "CIA": "COMPANIA",
    "COMPAÑIA": "COMPANIA",
    "CORP": "CORPORACION",
    "INTL": "INTERNACIONAL",
    "INT": "INTERNACIONAL",
    "MEX": "MEXICO",
    "SERV": "SERVICIOS",
    "SERVS": "SERVICIOS",
    "COM": "COMERCIALIZADORA",
    "DIST": "DISTRIBUIDORA",
    "ADMON": "ADMINISTRACION",
    "HNOS": "HERMANOS",
    "MA": "MARIA",
    "MARIA": "MARIA",
    "JOSE": "JOSE",
    "FCO": "FRANCISCO",
    "GPE": "GUADALUPE",
    "JNO": "JUAN",
}


def strip_accents(text: str) -> str:
    """Remove diacritics but keep Ñ as N (lists are inconsistent about it)."""
    nfkd = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in nfkd if not unicodedata.combining(ch))


def basic(text: str) -> str:
    """Upper case, no accents, '&' as 'Y', punctuation as spaces, single spaces."""
    if not text:
        return ""
    t = strip_accents(text).upper()
    t = t.replace("&", " Y ").replace("@", " ")
    t = re.sub(r"[^A-Z0-9 ]+", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def remove_legal_form(text: str) -> str:
    prev = None
    t = f" {text} "
    while prev != t:
        prev = t
        t = _LEGAL_RE.sub(" ", t)
    return re.sub(r"\s+", " ", t).strip()


def tokens(name: str) -> list[str]:
    """Canonical tokens: legal form removed, abbreviations expanded, no filler words."""
    t = remove_legal_form(basic(name))
    out = []
    for tok in t.split():
        tok = _ABBREVIATIONS.get(tok, tok)
        if tok in STOPWORDS or not tok:
            continue
        out.append(tok)
    return out


# Words people type around a name in a supplier or customer form ("JUAN PEREZ (PROVEEDOR
# NUEVO)", "JUAN PEREZ, SOCIO"). They are never matched on their own: they only mark a
# trailing or bracketed segment as a note, not part of the name.
ROLE_WORDS = frozenset(
    "PROVEEDOR PROVEEDORA NUEVO NUEVA CLIENTE SOCIO SOCIA ACCIONISTA REPRESENTANTE LEGAL "
    "APODERADO APODERADA ADMINISTRADOR ADMINISTRADORA UNICO UNICA DIRECTOR DIRECTORA GENERAL "
    "GERENTE CONTACTO PERSONA FISICA MORAL RFC PENDIENTE ALTA BAJA DESDE CONTRATISTA EMPLEADO "
    "EMPLEADA TITULAR BENEFICIARIO BENEFICIARIA CONTROLADOR FINAL PROPIETARIO PROPIETARIA DUENO "
    "DUENA AVAL OBLIGADO SOLIDARIO FIADOR PROSPECTO REFERENCIA NOTA VER REVISAR".split()
)
_BRACKETS = re.compile(r"[\(\[\{][^\)\]\}]*[\)\]\}]?")
_SEGMENT_SPLIT = re.compile(r"\s+[-–—/|]\s+|[;,]")


def _is_note(segment: str) -> bool:
    toks = basic(segment).split()
    return bool(toks) and all(t in ROLE_WORDS or t in STOPWORDS or t.isdigit() for t in toks)


def name_core(name: str) -> str:
    """The name without the notes typed around it, or "" when there are none.

    Removes bracketed text, trailing segments (after a comma, semicolon or dash) made only
    of role words, and role words at the very end. "SURNAME, GIVEN" keeps both parts."""
    if not name:
        return ""
    t = _BRACKETS.sub(" ", name)
    parts = _SEGMENT_SPLIT.split(t)
    keep = [parts[0]] + [p for p in parts[1:] if not _is_note(p)]
    toks = basic(" ".join(keep)).split()
    while toks and toks[-1] in ROLE_WORDS:
        toks.pop()
    core = " ".join(toks)
    return core if core and core != basic(name) else ""


def canonical(name: str) -> str:
    return " ".join(tokens(name))


def sorted_key(name: str) -> str:
    """Order free key: 'AMEZCUA CONTRERAS JOSE JESUS' == 'JOSE JESUS AMEZCUA CONTRERAS'."""
    return " ".join(sorted(tokens(name)))


_PHONETIC_RULES = [
    (re.compile(r"^X(?=[AEIOU])"), "J"),  # XAVIER -> JAVIER
    (re.compile(r"CH"), "0"),
    (re.compile(r"LL"), "Y"),
    (re.compile(r"QU"), "K"),
    (re.compile(r"C(?=[EI])"), "S"),
    (re.compile(r"G(?=[EI])"), "J"),
    (re.compile(r"GU(?=[EI])"), "G"),
    (re.compile(r"C"), "K"),
    (re.compile(r"Z"), "S"),
    (re.compile(r"V"), "B"),
    (re.compile(r"W"), "U"),
    (re.compile(r"PH"), "F"),
    (re.compile(r"TH"), "T"),
    (re.compile(r"SH"), "0"),
    (re.compile(r"(?<!^)H"), ""),
    (re.compile(r"^H"), ""),
    (re.compile(r"Y$"), "I"),
]


def phonetic(token: str) -> str:
    """A small Spanish phonetic key. It folds spellings that sound alike; it is not
    a general soundex: vowels stay, because they carry most of a Spanish name."""
    t = token
    for rx, rep in _PHONETIC_RULES:
        t = rx.sub(rep, t)
    t = re.sub(r"(.)\1+", r"\1", t)  # double letters
    return t


def phonetic_key(name: str) -> str:
    return " ".join(sorted(phonetic(t) for t in tokens(name)))


def is_generic(token: str) -> bool:
    return token in GENERIC_TOKENS or len(token) <= 2
