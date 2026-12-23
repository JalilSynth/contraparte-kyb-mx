"""Build the static index the browser uses (site/data/).

    python scripts/build_web_index.py --data data/raw --out site/data

Layout:
  meta.json            lists, dates, counts, thresholds, build time
  ents/<k>.json        entities in chunks of 2,000 (compact arrays)
  rfc/<abc>.json       RFC -> entity numbers, by the RFC's first 3 characters (all lists)
  curp.json            CURP -> entity numbers (OFAC remarks)
  names/<pp>.json      name records and token document frequencies, sharded by the first two
                       letters of each token's phonetic key

The browser searches names on every list except SAT art. 69 "créditos firmes" (261k
taxpayers, most of them individuals with a tax debt): those are found by exact RFC only.
That keeps the download small and avoids a public name search over individuals' tax debts.

It also writes site/tests/golden.json: Python's answers for benchmark queries on the same
subset, which the Node tests compare with the JavaScript port.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from contraparte import bench  # noqa: E402
from contraparte.matcher import Index  # noqa: E402
from contraparte import normalize  # noqa: E402
from contraparte.normalize import GENERIC_TOKENS, phonetic  # noqa: E402
from contraparte.screen import AMBIGUOUS_AT, MATCH_THRESHOLD, REVIEW_THRESHOLD  # noqa: E402
from contraparte.sources import LISTS, list_dates, load_all  # noqa: E402

NAME_EXCLUDED = {"SAT_69_FIRMES"}
CHUNK = 2000


def shard_key(tok: str) -> str:
    p = phonetic(tok)
    return (p[:2] or "_").ljust(2, "_")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default=str(ROOT / "data" / "raw"))
    ap.add_argument("--out", default=str(ROOT / "site" / "data"))
    ap.add_argument("--golden", default=str(ROOT / "site" / "tests" / "golden.json"))
    ap.add_argument("--golden-n", type=int, default=300)
    args = ap.parse_args()
    out = Path(args.out)
    for sub in ("ents", "rfc", "names"):
        (out / sub).mkdir(parents=True, exist_ok=True)
        for f in (out / sub).glob("*.json"):
            f.unlink()

    ents = load_all(Path(args.data))
    # entities: the name index excludes NAME_EXCLUDED, the RFC index has everything
    named = [e for e in ents if e.list_id not in NAME_EXCLUDED]
    rest = [e for e in ents if e.list_id in NAME_EXCLUDED]
    ordered = named + rest
    num = {e.id: i for i, e in enumerate(ordered)}

    def compact(e):
        remarks = e.remarks[:300] if e.list_id in {"OFAC_SDN", "UN"} else e.remarks[:40]
        return [e.id, e.list_id, e.name, e.rfc, e.curp, e.kind, e.status, e.country, e.program, e.date,
                remarks, e.aliases[:8]]

    for k in range(0, len(ordered), CHUNK):
        (out / "ents" / f"{k // CHUNK}.json").write_text(
            json.dumps([compact(e) for e in ordered[k:k + CHUNK]], ensure_ascii=False, separators=(",", ":")))

    rfc = defaultdict(lambda: defaultdict(list))
    curp = defaultdict(list)
    for e in ordered:
        if e.rfc:
            rfc[e.rfc[:3]][e.rfc].append(num[e.id])
        if e.curp:
            curp[e.curp].append(num[e.id])
    for pre, m in rfc.items():
        safe = pre.replace("&", "_AMP_").replace("Ñ", "_N_")
        (out / "rfc" / f"{safe}.json").write_text(json.dumps(m, separators=(",", ":")))
    (out / "curp.json").write_text(json.dumps(curp, separators=(",", ":")))

    ix = Index(named)
    shards: dict[str, dict] = defaultdict(lambda: {"records": [], "df": {}})
    for rid, r in enumerate(ix.records):
        keys = {shard_key(t) for t in r.toks}
        rec = [rid, num[ix.entities[r.entity].id], r.name, " ".join(r.toks), 1 if r.is_alias else 0,
               [round(ix.idf(t), 6) for t in r.toks]]
        for key in keys:
            shards[key]["records"].append(rec)
    for key, sh in shards.items():
        toks = {t for rec in sh["records"] for t in rec[3].split() if shard_key(t) == key}
        sh["df"] = {t: ix.df[t] for t in toks}
    for key, sh in shards.items():
        (out / "names" / f"{key}.json").write_text(json.dumps(sh, ensure_ascii=False, separators=(",", ":")))

    dates = list_dates(Path(args.data))
    counts = defaultdict(int)
    for e in ents:
        counts[e.list_id] += 1
    meta = {
        "built_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%MZ"),
        "n_records": ix.n,
        "record_order": "records keep the Python index order; record = [record number, entity number, name, tokens, is_alias, token IDFs]; the last is each token's IDF",
        "n_entities": len(ordered),
        "n_named": len(named),
        "chunk": CHUNK,
        "thresholds": {"match": MATCH_THRESHOLD, "review": REVIEW_THRESHOLD, "ambiguous_at": AMBIGUOUS_AT},
        "name_excluded": sorted(NAME_EXCLUDED),
        "generic_tokens": sorted(GENERIC_TOKENS),
        "lists": {k: {**v, "count": counts.get(k, 0)} for k, v in LISTS.items()},
        "dates": {
            "SAT_69B": dates.get("Listado_completo_69-B.csv", ""),
            "SAT_69B_BIS": dates.get("Listado_69_B_Bis_Completo.csv", ""),
            "UN": dates.get("un.xml", ""),
        },
        "shards": sorted(shards),
    }
    (out / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1))
    (out / "normalize.json").write_text(json.dumps({
        "legal_forms": normalize._LEGAL_FORMS, "stopwords": sorted(normalize.STOPWORDS),
        "abbreviations": normalize._ABBREVIATIONS, "generic": sorted(GENERIC_TOKENS),
        "role_words": sorted(normalize.ROLE_WORDS),
    }, ensure_ascii=False, indent=1))

    # golden answers for the JavaScript port
    qs = bench.build(ents, seed=3)
    qs = [q for q in qs if not q.expected or not q.expected.startswith("SAT_69_FIRMES")][: args.golden_n]
    golden = []
    for q in qs:
        hits = ix.search_name(q.text, top=5, min_score=0.5)
        golden.append({"q": q.text, "hits": [[h.entity.id, round(h.score, 6)] for h in hits]})
    Path(args.golden).parent.mkdir(parents=True, exist_ok=True)
    Path(args.golden).write_text(json.dumps(golden, ensure_ascii=False, indent=0))

    size = sum(f.stat().st_size for f in out.rglob("*.json"))
    print(f"entities {len(ordered)}, named {len(named)}, name records {ix.n}, shards {len(shards)}, "
          f"{size / 1e6:.1f} MB, golden {len(golden)}")


if __name__ == "__main__":
    main()
