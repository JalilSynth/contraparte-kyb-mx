"""Name variant benchmark.

Real screening queries never look like the list: people type without accents, drop the
second surname, write "Cía." or the OFAC order "SURNAME, Given", or make a typo. This
module builds labelled queries from the real lists:

- positives: a listed name passed through one or two realistic transformations, with the
  listed entity as the expected answer;
- hard negatives: names built from list vocabulary that belong to no listed party
  (recombined given names and surnames, an entity name with its distinctive word swapped).

A dev split chooses thresholds and a separate test split reports the numbers.
"""

from __future__ import annotations

import random
import re
from dataclasses import dataclass

from .normalize import GENERIC_TOKENS, basic, sorted_key, strip_accents, tokens
from .sources import Entity

PERSON_KINDS = {"fisica", "individual"}

_SPELLING_SWAPS = [("V", "B"), ("B", "V"), ("Z", "S"), ("S", "Z"), ("LL", "Y"), ("Y", "LL"),
                   ("CE", "SE"), ("CI", "SI"), ("GE", "JE"), ("GI", "JI"), ("J", "G"), ("H", "")]
_LEGAL_SWAPS = ["S.A. de C.V.", "SA DE CV", "S.A.P.I. de C.V.", "S. de R.L. de C.V.", "SC", ""]
_ABBREV = {"COMPANIA": "CIA", "HERMANOS": "HNOS", "MARIA": "MA", "INTERNACIONAL": "INTL",
           "SERVICIOS": "SERVS", "CORPORACION": "CORP", "FRANCISCO": "FCO", "GUADALUPE": "GPE"}


@dataclass
class Query:
    text: str
    expected: str | None  # entity id, None for a negative
    variant: str
    list_id: str
    kind: str


def _is_person(e: Entity) -> bool:
    return e.kind in PERSON_KINDS


def v_case_accents(name: str, e: Entity, rng: random.Random) -> str:
    return re.sub(r"[.,]", "", strip_accents(name)).lower()


def v_legal_form(name: str, e: Entity, rng: random.Random) -> str:
    core = " ".join(tokens(name))
    return f"{core} {rng.choice(_LEGAL_SWAPS)}".strip()


def v_typo(name: str, e: Entity, rng: random.Random) -> str:
    toks = basic(name).split()
    idx = [i for i, t in enumerate(toks) if len(t) >= 5]
    if not idx:
        return name
    i = rng.choice(idx)
    t = toks[i]
    p = rng.randrange(1, len(t) - 1)
    op = rng.choice(["sub", "del", "swap", "ins"])
    if op == "sub":
        t = t[:p] + rng.choice("AEIOURSTLNC") + t[p + 1:]
    elif op == "del":
        t = t[:p] + t[p + 1:]
    elif op == "ins":
        t = t[:p] + t[p] + t[p:]
    else:
        t = t[:p] + t[p + 1] + t[p] + t[p + 2:]
    toks[i] = t
    return " ".join(toks)


def v_spelling(name: str, e: Entity, rng: random.Random) -> str:
    toks = basic(name).split()
    order = list(range(len(toks)))
    rng.shuffle(order)
    for i in order:
        for a, b in rng.sample(_SPELLING_SWAPS, len(_SPELLING_SWAPS)):
            if a in toks[i][1:] and len(toks[i]) >= 4:
                toks[i] = toks[i][0] + toks[i][1:].replace(a, b, 1)
                return " ".join(toks)
    return " ".join(toks)


def v_reorder(name: str, e: Entity, rng: random.Random) -> str:
    toks = tokens(name)
    if len(toks) < 2:
        return name
    if _is_person(e) and len(toks) >= 3 and "," not in name:
        # SAT order "GIVEN SURNAME1 SURNAME2" -> OFAC style "SURNAME1 SURNAME2, Given"
        return f"{' '.join(toks[-2:])}, {' '.join(toks[:-2]).title()}"
    if "," in name:
        last, first = name.split(",", 1)
        return f"{first.strip()} {last.strip()}"
    rng.shuffle(toks)
    return " ".join(toks)


def v_drop(name: str, e: Entity, rng: random.Random) -> str:
    toks = tokens(name)
    if len(toks) < 3:
        return " ".join(toks)
    if _is_person(e):
        # drop the second surname (or a middle name for OFAC/UN order)
        return " ".join(toks[:-1])
    generic = [i for i, t in enumerate(toks) if t in GENERIC_TOKENS]
    i = rng.choice(generic) if generic else rng.randrange(len(toks))
    return " ".join(t for k, t in enumerate(toks) if k != i)


def v_abbrev(name: str, e: Entity, rng: random.Random) -> str:
    toks = tokens(name)
    out, changed = [], False
    for k, t in enumerate(toks):
        if t in _ABBREV and not changed:
            out.append(_ABBREV[t])
            changed = True
        elif _is_person(e) and 0 < k < len(toks) - 2 and not changed and len(toks) >= 4:
            out.append(t[0])  # middle name to an initial
            changed = True
        else:
            out.append(t)
    return " ".join(out)


VARIANTS = {
    "case_accents": v_case_accents,
    "legal_form": v_legal_form,
    "typo": v_typo,
    "spelling": v_spelling,
    "reorder": v_reorder,
    "drop_token": v_drop,
    "abbreviation": v_abbrev,
}


def _sample(entities: list[Entity], n_by_list: dict[str, int], rng: random.Random) -> list[Entity]:
    by: dict[str, list[Entity]] = {}
    for e in entities:
        if len(tokens(e.name)) >= 1 and e.severity != "INFO":
            by.setdefault(e.list_id, []).append(e)
    out = []
    for lid, n in n_by_list.items():
        pool = by.get(lid, [])
        out += rng.sample(pool, min(n, len(pool)))
    return out


DEFAULT_MIX = {"SAT_69B": 500, "SAT_69_FIRMES": 350, "SAT_69_NO_LOCALIZADOS": 200,
               "SAT_69_SENTENCIAS": 100, "OFAC_SDN": 400, "UN": 150}


def build(entities: list[Entity], seed: int, mix: dict[str, int] | None = None, combo_rate: float = 0.25) -> list[Query]:
    rng = random.Random(seed)
    mix = mix or DEFAULT_MIX
    names = list(VARIANTS)
    queries: list[Query] = []
    for e in _sample(entities, mix, rng):
        v = rng.choice(names)
        text = VARIANTS[v](e.name, e, rng)
        label = v
        if rng.random() < combo_rate:
            v2 = rng.choice([x for x in names if x != v])
            text = VARIANTS[v2](text, e, rng)
            label = f"{v}+{v2}"
        if tokens(text):
            queries.append(Query(text, e.id, label, e.list_id, e.kind))
    queries += hard_negatives(entities, len(queries), rng)
    return queries


def hard_negatives(entities: list[Entity], n: int, rng: random.Random) -> list[Query]:
    """Plausible names that are on no list, built from the lists' own vocabulary."""
    known = set()
    for e in entities:
        known.add(sorted_key(e.name))
        for a in e.aliases:
            known.add(sorted_key(a))
    sat_people = [tokens(e.name) for e in entities if e.kind == "fisica" and len(tokens(e.name)) >= 3]
    given = [t[0] for t in sat_people]
    surnames = [s for t in sat_people for s in t[-2:]]
    morals = [e for e in entities if e.kind in {"moral", "entity"} and len(tokens(e.name)) >= 2]
    distinct = [t for e in morals for t in tokens(e.name) if t not in GENERIC_TOKENS and len(t) >= 5]
    out: list[Query] = []
    tries = 0
    while len(out) < n and tries < n * 20:
        tries += 1
        if rng.random() < 0.5:
            name = f"{rng.choice(given)} {rng.choice(surnames)} {rng.choice(surnames)}"
            kind, variant = "fisica", "neg_person"
        else:
            e = rng.choice(morals)
            toks = tokens(e.name)
            cand = [i for i, t in enumerate(toks) if t not in GENERIC_TOKENS]
            if not cand:
                continue
            i = rng.choice(cand)
            toks[i] = rng.choice(distinct)
            name = " ".join(toks) + " SA DE CV"
            kind, variant = "moral", "neg_entity"
        if sorted_key(name) in known:
            continue
        out.append(Query(name, None, variant, "", kind))
    return out
