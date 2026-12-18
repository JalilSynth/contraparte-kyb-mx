"""Read the parties of a CFDI (3.3 or 4.0) XML invoice.

Only the fields screening needs: issuer and receiver RFC and name, fiscal folio (UUID),
date and total. The XML is parsed with the standard library and no network access;
external entities are not resolved.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from dataclasses import dataclass, asdict


@dataclass
class CfdiParties:
    emisor_rfc: str
    emisor_nombre: str
    receptor_rfc: str
    receptor_nombre: str
    uuid: str
    fecha: str
    total: str
    version: str

    def to_dict(self) -> dict:
        return asdict(self)


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def parse_cfdi(xml: bytes | str) -> CfdiParties:
    if isinstance(xml, str):
        xml = xml.encode("utf-8")
    if b"<!DOCTYPE" in xml[:2000] or b"<!ENTITY" in xml[:2000]:
        raise ValueError("CFDI con DTD o entidades: no se procesa")
    root = ET.fromstring(xml)
    if _local(root.tag) != "Comprobante":
        raise ValueError("No es un CFDI: el elemento raíz no es Comprobante")
    emisor = receptor = timbre = None
    for el in root.iter():
        name = _local(el.tag)
        if name == "Emisor" and emisor is None:
            emisor = el
        elif name == "Receptor" and receptor is None:
            receptor = el
        elif name == "TimbreFiscalDigital":
            timbre = el
    g = lambda el, k: (el.get(k, "") if el is not None else "").strip()  # noqa: E731
    return CfdiParties(
        emisor_rfc=g(emisor, "Rfc").upper(), emisor_nombre=g(emisor, "Nombre"),
        receptor_rfc=g(receptor, "Rfc").upper(), receptor_nombre=g(receptor, "Nombre"),
        uuid=g(timbre, "UUID").upper(), fecha=root.get("Fecha", ""), total=root.get("Total", ""),
        version=root.get("Version", root.get("version", "")),
    )
