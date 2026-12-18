"""Command line.

    python -m contraparte fetch                      # download the lists to data/raw
    python -m contraparte screen "Tromax SA de CV" [--rfc ...] [--curp ...]
    python -m contraparte cfdi factura.xml
    python -m contraparte batch proveedores.csv      # columns: nombre, rfc (curp optional)
    python -m contraparte agent "Revisa al proveedor Tromax, RFC TRO130325B48"
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path

from .store import DEFAULT_DATA, load_screener


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(prog="contraparte")
    ap.add_argument("--data", default=str(DEFAULT_DATA))
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("fetch")
    s = sub.add_parser("screen")
    s.add_argument("name", nargs="?", default="")
    s.add_argument("--rfc", default="")
    s.add_argument("--curp", default="")
    s.add_argument("--kind", default="")
    c = sub.add_parser("cfdi")
    c.add_argument("xml")
    b = sub.add_parser("batch")
    b.add_argument("csv")
    a = sub.add_parser("agent")
    a.add_argument("request")
    a.add_argument("--review", action="store_true", help="pause for a human decision on red or escalated cases")
    args = ap.parse_args(argv)

    if args.cmd == "fetch":
        from .sources import fetch

        print(json.dumps(fetch(Path(args.data)), indent=2))
        return
    sc = load_screener(args.data)
    if args.cmd == "screen":
        print(json.dumps(sc.screen(args.name, args.rfc, args.curp, args.kind).to_dict(), indent=2, ensure_ascii=False))
    elif args.cmd == "cfdi":
        from .cfdi import parse_cfdi

        p = parse_cfdi(Path(args.xml).read_bytes())
        out = {"cfdi": p.to_dict(), "emisor": sc.screen(p.emisor_nombre, p.emisor_rfc).to_dict()}
        print(json.dumps(out, indent=2, ensure_ascii=False))
    elif args.cmd == "batch":
        w = csv.writer(sys.stdout)
        w.writerow(["nombre", "rfc", "semaforo", "hallazgo_principal", "lista", "nivel"])
        with open(args.csv, encoding="utf-8-sig") as f:
            for row in csv.DictReader(f):
                row = {k.strip().lower(): (v or "") for k, v in row.items()}
                r = sc.screen(row.get("nombre", ""), row.get("rfc", ""), row.get("curp", ""))
                top = r.findings[0] if r.findings else None
                w.writerow([row.get("nombre", ""), row.get("rfc", ""), r.light,
                            top.hit.matched_name if top else "", top.hit.entity.list_id if top else "",
                            top.level if top else ""])
    elif args.cmd == "agent":
        from langgraph.checkpoint.memory import InMemorySaver
        from langgraph.types import Command

        from .agent import build_graph
        from .llm import OpenAICompatible

        g = build_graph(sc, OpenAICompatible(), checkpointer=InMemorySaver(), human_in_the_loop=args.review)
        cfg = {"configurable": {"thread_id": "cli"}}
        out = g.invoke({"request": args.request}, cfg)
        if "__interrupt__" in out:
            print(json.dumps(out["__interrupt__"][0].value, indent=2, ensure_ascii=False))
            ans = input("¿Aprobar? (s/n): ").strip().lower().startswith("s")
            note = input("Nota: ")
            out = g.invoke(Command(resume={"approve": ans, "note": note}), cfg)
        print(out["opinion"])
        print(f"\n[{out['opinion_source']}] semáforo {out['light']}", file=sys.stderr)


if __name__ == "__main__":
    main()
