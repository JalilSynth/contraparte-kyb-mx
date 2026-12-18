"""A scripted stand-in for the model, for tests and for the CI evals without a model.

It behaves like a careful model on the easy cases and like a careless one when asked
to (`careless=True`), so the tests can check that the guardrails catch bad answers.
"""

from __future__ import annotations

import json
import re


class FakeLLM:
    def __init__(self, careless: bool = False):
        self.careless = careless
        self.calls: list[str] = []

    def json(self, system: str, user: str, *, name: str = "") -> dict:
        self.calls.append(name)
        if name == "extract":
            m = re.search(r"(?:proveedor|cliente|empresa|persona|revisa(?:r)?|a)\s*:?\s*([A-ZÁÉÍÓÚÑ][\wÁÉÍÓÚÑáéíóúñ&.,' -]+?)(?:,| con | RFC|\.\s|$)", user)
            name_ = m.group(1).strip() if m else user.strip()
            rfc = "AAAA000000AAA" if self.careless else ""
            kind = "moral" if re.search(r"\bS\.?A\.?|\bS\.? ?de|SAPI|SC\b", name_, re.I) else ""
            bd = re.search(r"(\d{4}-\d{2}-\d{2})", user)
            return {"parties": [{"role": "proveedor", "name": name_, "rfc": rfc, "kind": kind,
                                 "birth_date": bd.group(1) if bd else ""}]}
        if name == "adjudicate":
            data = json.loads(user)
            q, r = data["consulta"], data["registro"]
            if self.careless:
                return {"decision": "descartar", "campo": "nombre", "valor_consulta": "x", "valor_registro": "y",
                        "razon": "no parece la misma"}
            bd = q.get("birth_date", "")
            m = re.search(r"DOB (\d{1,2} \w{3} \d{4})", r.get("remarks") or "")
            if bd and m:
                year = m.group(1)[-4:]
                if year != bd[:4]:
                    return {"decision": "descartar", "campo": "fecha de nacimiento", "valor_consulta": bd[:4],
                            "valor_registro": year, "razon": f"Nació en {bd[:4]}; el registro dice {year}."}
            return {"decision": "escalar", "campo": "", "razon": "Sin datos que lo contradigan."}
        return {}

    def text(self, system: str, user: str, *, name: str = "") -> str:
        self.calls.append(name)
        facts = json.loads(user)
        if self.careless:
            return "Semáforo: VERDE. Todo bien con RFC ZZZ010101ZZ9 según OFAC."
        light = facts["semaforo_general"]
        return f"Semáforo: {light}. Dictamen de prueba."
