"""MCP server: list screening as tools for any MCP client (Claude Desktop, IDEs, agents).

    python -m contraparte.mcp_server            # stdio
    python -m contraparte.mcp_server --http     # streamable HTTP on :8765

The tools are read only and deterministic: no model runs inside them.
"""

from __future__ import annotations

import sys

try:  # mcp >= 2
    from mcp.server import MCPServer as _Server
except ImportError:  # mcp 1.x
    from mcp.server.fastmcp import FastMCP as _Server

from .cfdi import parse_cfdi
from .sources import LISTS
from .store import load_screener

server = _Server(
    "contraparte",
    instructions="Revisa contrapartes mexicanas contra las listas del SAT (art. 69 y 69-B CFF), "
                 "OFAC SDN y la lista consolidada de la ONU. Un semáforo ROJO solo sale de un RFC o CURP "
                 "exacto; una coincidencia de nombre siempre pide confirmar con un identificador.",
)
_screener = None


def _s():
    global _screener
    if _screener is None:
        _screener = load_screener()
    return _screener


@server.tool()
def screen_counterparty(name: str = "", rfc: str = "", curp: str = "", kind: str = "") -> dict:
    """Revisa una persona o empresa. kind: 'moral' (empresa), 'fisica' (persona) o vacío.
    Devuelve semáforo (ROJO/AMARILLO/VERDE), hallazgos con evidencia y notas."""
    return _s().screen(name=name, rfc=rfc, curp=curp, kind=kind).to_dict()


@server.tool()
def screen_cfdi(xml: str) -> dict:
    """Lee un CFDI 3.3/4.0 (XML) y revisa al emisor y al receptor."""
    p = parse_cfdi(xml)
    return {
        "cfdi": p.to_dict(),
        "emisor": _s().screen(name=p.emisor_nombre, rfc=p.emisor_rfc).to_dict(),
        "receptor": _s().screen(name=p.receptor_nombre, rfc=p.receptor_rfc).to_dict(),
    }


@server.tool()
def list_sources() -> dict:
    """Listas consultadas, su autoridad, liga oficial y fecha de actualización conocida."""
    return {"lists": LISTS, "dates": _s().list_dates, "records": len(_s().index.entities)}


def main() -> None:
    if "--http" in sys.argv:
        server.run("streamable-http")
    else:
        server.run()


if __name__ == "__main__":
    main()
