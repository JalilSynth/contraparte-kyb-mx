"""Run the name variant benchmark against three matchers and write results/benchmark.json.

    python scripts/run_benchmark.py --data data/raw

Matchers:
  exact     normalized string equality (what a Ctrl+F over the SAT list does)
  wratio    rapidfuzz WRatio over the same blocked candidates (a common fuzzy baseline)
  contraparte  IDF weighted soft Dice with Spanish phonetics (this project)

Thresholds are chosen on the dev split (seed 1) and reported on the test split (seed 2).
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from collections import defaultdict
from pathlib import Path

from rapidfuzz import fuzz

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from contraparte import bench  # noqa: E402
from contraparte.matcher import Index  # noqa: E402
from contraparte.normalize import basic, tokens  # noqa: E402
from contraparte.sources import load_all  # noqa: E402

GRID = [round(0.50 + 0.01 * i, 2) for i in range(51)]


def make_matchers(ix: Index):
    exact: dict[str, set[str]] = defaultdict(set)
    for r in ix.records:
        exact[basic(r.name)].add(ix.entities[r.entity].id)

    def m_exact(q: str) -> dict[str, float]:
        return {eid: 1.0 for eid in exact.get(basic(q), ())}

    def m_wratio(q: str) -> dict[str, float]:
        toks = tuple(tokens(q))
        out: dict[str, float] = {}
        bq = basic(q)
        for rid in ix.candidates(toks):
            r = ix.records[rid]
            s = fuzz.WRatio(bq, basic(r.name)) / 100
            eid = ix.entities[r.entity].id
            if s > out.get(eid, 0):
                out[eid] = s
        return out

    def m_contraparte(q: str) -> dict[str, float]:
        return {h.entity.id: h.score for h in ix.search_name(q, top=50, min_score=0.3)}

    return {"exact": m_exact, "wratio": m_wratio, "contraparte": m_contraparte}


def run(queries, matcher):
    rows = []
    t0 = time.perf_counter()
    for q in queries:
        scores = matcher(q.text)
        rows.append((q, scores))
    ms = (time.perf_counter() - t0) * 1000 / max(len(queries), 1)
    return rows, ms


def metrics_at(rows, t: float) -> dict:
    pos = [(q, s) for q, s in rows if q.expected]
    neg = [(q, s) for q, s in rows if not q.expected]
    tp = sum(1 for q, s in pos if s.get(q.expected, 0) >= t)
    fa_neg = sum(1 for q, s in neg if s and max(s.values()) >= t)
    # alerts on a positive query that point only at the wrong party
    wrong = sum(1 for q, s in pos if s.get(q.expected, 0) < t and s and max(s.values()) >= t)
    recall = tp / len(pos) if pos else 0.0
    far = fa_neg / len(neg) if neg else 0.0
    prec = tp / (tp + fa_neg + wrong) if tp + fa_neg + wrong else 1.0
    f1 = 2 * prec * recall / (prec + recall) if prec + recall else 0.0
    return {"threshold": t, "recall": recall, "false_alert_rate": far, "precision": prec, "f1": f1, "tp": tp,
            "false_alerts": fa_neg, "wrong_party": wrong, "n_pos": len(pos), "n_neg": len(neg)}


def by_variant(rows, t: float) -> dict:
    out = defaultdict(lambda: [0, 0])
    for q, s in rows:
        key = q.variant.split("+")[0] if q.expected else q.variant
        ok = (s.get(q.expected, 0) >= t) if q.expected else not (s and max(s.values()) >= t)
        out[key][0] += ok
        out[key][1] += 1
    return {k: {"accuracy": a / n, "n": n} for k, (a, n) in sorted(out.items())}


def by_list(rows, t: float) -> dict:
    out = defaultdict(lambda: [0, 0])
    for q, s in rows:
        if q.expected:
            out[q.list_id][0] += s.get(q.expected, 0) >= t
            out[q.list_id][1] += 1
    return {k: {"recall": a / n, "n": n} for k, (a, n) in sorted(out.items())}


def choose(dev_rows, max_far: float) -> float:
    """Lowest threshold whose dev false alert rate is at most max_far."""
    for t in GRID:
        if metrics_at(dev_rows, t)["false_alert_rate"] <= max_far:
            return t
    return GRID[-1]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default=str(ROOT / "data" / "raw"))
    ap.add_argument("--out", default=str(ROOT / "results" / "benchmark.json"))
    ap.add_argument("--max-far", type=float, default=0.02, help="false alert budget for the 'match' threshold")
    ap.add_argument("--review-far", type=float, default=0.15, help="false alert budget for the 'review' threshold")
    args = ap.parse_args()

    ents = load_all(Path(args.data))
    ix = Index(ents)
    dev = bench.build(ents, seed=1)
    test = bench.build(ents, seed=2)
    dev_ids = {q.text for q in dev}
    test = [q for q in test if q.text not in dev_ids]

    result = {"n_entities": len(ents), "n_dev": len(dev), "n_test": len(test), "matchers": {}}
    for name, m in make_matchers(ix).items():
        dev_rows, _ = run(dev, m)
        test_rows, ms = run(test, m)
        t_match = 1.0 if name == "exact" else choose(dev_rows, args.max_far)
        t_review = 1.0 if name == "exact" else choose(dev_rows, args.review_far)
        result["matchers"][name] = {
            "ms_per_query": ms,
            "threshold_match": t_match,
            "threshold_review": t_review,
            "test_at_match": metrics_at(test_rows, t_match),
            "test_at_review": metrics_at(test_rows, t_review),
            "test_by_variant": by_variant(test_rows, t_match),
            "test_by_list": by_list(test_rows, t_match),
            "curve": [metrics_at(test_rows, t) for t in GRID] if name != "exact" else [],
        }
        r = result["matchers"][name]["test_at_match"]
        print(f"{name:12s} t={t_match:.2f} recall={r['recall']:.3f} far={r['false_alert_rate']:.3f} "
              f"prec={r['precision']:.3f} ms={ms:.1f}")
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
