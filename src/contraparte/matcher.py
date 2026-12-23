"""Candidate search and name scoring.

Search has two steps, like any production screening engine:

1. Blocking: an inverted index over exact tokens, Spanish phonetic keys and 4 letter
   prefixes returns the few hundred records that share something with the query.
2. Scoring: an IDF weighted soft Dice between the query tokens and each candidate's
   tokens. Tokens pair up when they are equal, sound alike, or are within a small
   Jaro-Winkler distance (typos). Missing tokens cost their IDF, so dropping a rare
   surname costs more than dropping "GRUPO".

The score is order free (OFAC writes "SURNAME, Given"), tolerant to accents, legal
forms and abbreviations, and it says how informative the name is: an exact match on
"JUAN GARCIA" is still a weak identification, and the verdict layer uses that.
"""

from __future__ import annotations

import math
import pickle
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path

from rapidfuzz import process
from rapidfuzz.distance import JaroWinkler

from .normalize import is_generic, name_core, phonetic, tokens
from .sources import Entity

JW_MIN = 0.90  # token pairs below this similarity do not pair up
CORE_FACTOR = 0.98  # score of the name once the notes typed around it are removed
MAX_POSTING = 60_000  # a token in more records than this is not used for blocking


@dataclass
class Record:
    entity: int  # index into entities
    name: str
    toks: tuple[str, ...]
    phon: tuple[str, ...]
    is_alias: bool


@dataclass
class Hit:
    entity: Entity
    matched_name: str
    score: float
    info: float  # sum of IDF of the query tokens that matched: how identifying the match is
    via: str  # "rfc", "curp", "name" or "name_core" (after removing notes around the name)
    is_alias: bool = False

    def to_dict(self) -> dict:
        d = self.entity.to_dict()
        d.update(matched_name=self.matched_name, score=round(self.score, 4), info=round(self.info, 2),
                 via=self.via, is_alias=self.is_alias)
        return d


class Index:
    def __init__(self, entities: list[Entity]):
        self.entities = entities
        self.records: list[Record] = []
        self.by_rfc: dict[str, list[int]] = defaultdict(list)
        self.by_curp: dict[str, list[int]] = defaultdict(list)
        post: dict[str, list[int]] = defaultdict(list)
        for ei, e in enumerate(entities):
            if e.rfc:
                self.by_rfc[e.rfc].append(ei)
            if e.curp:
                self.by_curp[e.curp].append(ei)
            for k, n in enumerate([e.name] + list(e.aliases)):
                toks = tuple(tokens(n))
                if not toks:
                    continue
                rid = len(self.records)
                self.records.append(Record(ei, n, toks, tuple(phonetic(t) for t in toks), k > 0))
                for key in self._keys(toks):
                    post[key].append(rid)
        self.postings = dict(post)
        n = max(len(self.records), 1)
        df = Counter()
        for r in self.records:
            df.update(set(r.toks))
        self.n = n
        self.df = df
        self.vocab = sorted(df)

    @staticmethod
    def _keys(toks) -> set[str]:
        keys = set()
        for t in toks:
            keys.add("t:" + t)
            keys.add("p:" + phonetic(t))
            if len(t) >= 5:
                keys.add("x:" + t[:4])
        return keys

    def idf(self, tok: str) -> float:
        w = math.log((self.n + 1) / (self.df.get(tok, 0) + 1)) + 1.0
        return w * (0.35 if is_generic(tok) else 1.0)

    # ---------- persistence ----------
    def save(self, path: Path) -> None:
        with open(path, "wb") as f:
            pickle.dump(self, f, protocol=pickle.HIGHEST_PROTOCOL)

    @staticmethod
    def load(path: Path) -> "Index":
        with open(path, "rb") as f:
            return pickle.load(f)

    # ---------- search ----------
    def near_tokens(self, tok: str, limit: int = 5) -> list[str]:
        """Listed tokens within a small edit distance of a token the lists never use:
        the usual cause is a typo ("TROAMX" for "TROMAX")."""
        if len(tok) < 5:
            return []
        found = process.extract(tok, self.vocab, scorer=JaroWinkler.normalized_similarity,
                                limit=limit, score_cutoff=JW_MIN)
        return [t for t, _, _ in found]

    def candidates(self, toks: tuple[str, ...], limit: int = 300) -> list[int]:
        counts: Counter = Counter()
        keys = self._keys(toks)
        for t in toks:
            if t not in self.df:
                keys |= self._keys(tuple(self.near_tokens(t)))
        for key in keys:
            p = self.postings.get(key)
            if p and len(p) <= MAX_POSTING:
                counts.update(set(p))
        if not counts:
            return []
        need = 1 if len(toks) <= 2 else 2
        # ties broken by record number, so the cut at `limit` is deterministic (and the
        # browser port gets the same candidates)
        cands = sorted((rid for rid, c in counts.items() if c >= need), key=lambda rid: (-counts[rid], rid))
        return cands[:limit]

    def score(self, q_toks, q_phon, r: Record) -> tuple[float, float]:
        """IDF weighted soft Dice in [0, 1], and the IDF mass of matched query tokens.

        A query token that pairs with a listed token is weighted by the listed token's
        IDF: a typo makes a token unseen, and it must not look rarer than the word it
        misspells."""
        used = set()
        matched_w = 0.0
        sim_sum = 0.0
        q_w = 0.0
        for qt, qp in zip(q_toks, q_phon):
            best, best_j = 0.0, -1
            for j, (ct, cp) in enumerate(zip(r.toks, r.phon)):
                if j in used:
                    continue
                if qt == ct:
                    s = 1.0
                elif qp == cp:
                    s = 0.95
                elif len(qt) >= 4 and len(ct) >= 4:
                    s = JaroWinkler.similarity(qt, ct)
                    if s < JW_MIN:
                        s = 0.0
                elif len(qt) == 1 or len(ct) == 1:  # initials: "J." vs "JOSE"
                    s = 0.85 if qt[0] == ct[0] else 0.0
                else:
                    s = 0.0
                if s > best:
                    best, best_j = s, j
            if best_j >= 0:
                used.add(best_j)
                w = self.idf(r.toks[best_j])
                matched_w += w
                sim_sum += best * w
                q_w += w
            else:
                q_w += self.idf(qt)
        c_w = sum(self.idf(t) for t in r.toks)
        if not q_w or not c_w:
            return 0.0, 0.0
        return 2 * sim_sum / (q_w + c_w), matched_w

    def search_name(self, name: str, top: int = 10, min_score: float = 0.5) -> list[Hit]:
        best_per_entity: dict[int, Hit] = {}
        self._search(tuple(tokens(name)), 1.0, "name", min_score, best_per_entity)
        core = name_core(name)
        if core:  # notes typed around the name would dilute its score
            self._search(tuple(tokens(core)), CORE_FACTOR, "name_core", min_score, best_per_entity)
        return sorted(best_per_entity.values(), key=lambda h: -h.score)[:top]

    def _search(self, q: tuple[str, ...], factor: float, via: str, min_score: float,
                best_per_entity: dict[int, Hit]) -> None:
        if not q:
            return
        qp = tuple(phonetic(t) for t in q)
        for rid in self.candidates(q):
            r = self.records[rid]
            s, info = self.score(q, qp, r)
            s *= factor
            if s < min_score:
                continue
            h = best_per_entity.get(r.entity)
            if h is None or s > h.score:
                best_per_entity[r.entity] = Hit(self.entities[r.entity], r.name, s, info, via, r.is_alias)

    def search_rfc(self, rfc: str) -> list[Hit]:
        rfc = (rfc or "").strip().upper()
        return [Hit(self.entities[i], self.entities[i].name, 1.0, 99.0, "rfc") for i in self.by_rfc.get(rfc, [])]

    def search_curp(self, curp: str) -> list[Hit]:
        curp = (curp or "").strip().upper()
        return [Hit(self.entities[i], self.entities[i].name, 1.0, 99.0, "curp") for i in self.by_curp.get(curp, [])]
