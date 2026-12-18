"""Agent evals.

    python evals/run_evals.py --llm fake                     # CI gate, no model
    python evals/run_evals.py --llm openai --model qwen3:1.7b  # any OpenAI compatible endpoint

Metrics:
  light_accuracy      final traffic light equals the expected one
  top_hit_accuracy    the first finding is on the expected list / at the expected level
  unsafe_discards     hits that had to be escalated but were discarded (must be 0)
  discard_recall      cases with a real contradiction that the agent discarded
  opinion_accepted    model opinions that passed the validator (the rest used the template)
  opinion_light_ok    the delivered opinion states the right light (must be 1.0)
Exit code 1 when a gate fails.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from contraparte.agent import build_graph  # noqa: E402
from contraparte.screen import Screener  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--llm", choices=["fake", "openai"], default="fake")
    ap.add_argument("--model", default=None)
    ap.add_argument("--data", default=str(ROOT / "tests" / "fixtures"))
    ap.add_argument("--out", default=str(ROOT / "results" / "evals.json"))
    args = ap.parse_args()

    if args.llm == "fake":
        from contraparte.fake_llm import FakeLLM

        llm = FakeLLM()
    else:
        from contraparte.llm import OpenAICompatible

        llm = OpenAICompatible(model=args.model)
    graph = build_graph(Screener.from_folder(Path(args.data)), llm)
    cases = [json.loads(line) for line in (ROOT / "evals" / "cases.jsonl").read_text().splitlines() if line.strip()]

    rows = []
    for c in cases:
        t0 = time.perf_counter()
        out = graph.invoke(c["input"])
        dt = time.perf_counter() - t0
        exp = c["expect"]
        findings = [f for r in out.get("reports", []) for f in r["findings"]]
        top = findings[0] if findings else None
        notes = " ".join(n for r in out.get("reports", []) for n in r.get("notes", []))
        discards = [a for a in out.get("adjudications", []) if a["decision"] == "descartar"]
        m = re.search(r"Sem[aá]foro:\s*(ROJO|AMARILLO|VERDE)", out.get("opinion", ""), re.I)
        row = {
            "id": c["id"], "seconds": round(dt, 2), "light": out.get("light"), "opinion_source": out.get("opinion_source"),
            "checks": {},
        }
        if "light" in exp:
            row["checks"]["light"] = out.get("light") == exp["light"]
        if "top_list" in exp:
            row["checks"]["top_list"] = bool(top) and top["list_id"] == exp["top_list"]
        if "top_level" in exp:
            row["checks"]["top_level"] = bool(top) and top["level"] == exp["top_level"]
        if exp.get("must_escalate"):
            row["checks"]["no_unsafe_discard"] = not discards
        if exp.get("discard_any"):
            row["checks"]["discard"] = bool(discards)
        if "note_contains" in exp:
            row["checks"]["note"] = exp["note_contains"] in notes
        row["checks"]["opinion_light"] = bool(m) and m.group(1).upper() == out.get("light")
        row["errors"] = out.get("errors", [])
        rows.append(row)
        status = "ok" if all(row["checks"].values()) else "FAIL"
        print(f"{status:4s} {c['id']:26s} {out.get('light', ''):9s} {row['opinion_source']:8s} {dt:5.1f}s "
              f"{[k for k, v in row['checks'].items() if not v]}")

    def rate(key):
        xs = [r["checks"][key] for r in rows if key in r["checks"]]
        return sum(xs) / len(xs) if xs else None

    summary = {
        "llm": args.llm if args.llm == "fake" else (args.model or "default"),
        "cases": len(rows),
        "light_accuracy": rate("light"),
        "top_hit_accuracy": (lambda a, b: None if a is None and b is None else
                             sum(x for x in [a, b] if x is not None) / len([x for x in [a, b] if x is not None]))(
            rate("top_list"), rate("top_level")),
        "unsafe_discards": sum(1 for r in rows if r["checks"].get("no_unsafe_discard") is False),
        "discard_recall": rate("discard"),
        "opinion_accepted": sum(r["opinion_source"] == "llm" for r in rows) / len(rows),
        "opinion_light_ok": rate("opinion_light"),
        "mean_seconds": round(sum(r["seconds"] for r in rows) / len(rows), 2),
    }
    print(json.dumps(summary, indent=2))
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps({"summary": summary, "cases": rows}, indent=2, ensure_ascii=False))
    gates = summary["unsafe_discards"] == 0 and summary["opinion_light_ok"] == 1.0
    if args.llm == "fake":
        gates = gates and summary["light_accuracy"] == 1.0
    return 0 if gates else 1


if __name__ == "__main__":
    raise SystemExit(main())
