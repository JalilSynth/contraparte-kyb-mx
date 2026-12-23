from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from contraparte.agent import build_graph, validate_opinion
from contraparte.fake_llm import FakeLLM

from test_core import CFDI


def run(screener, llm, **inp):
    g = build_graph(screener, llm)
    return g.invoke(inp)


def test_cfdi_flow_screens_issuer_without_model_extraction(screener):
    llm = FakeLLM()
    out = run(screener, llm, cfdi_xml=CFDI.decode())
    assert "extract" not in llm.calls
    roles = [r["party"]["role"] for r in out["reports"]]
    assert roles == ["emisor", "receptor"]
    # the invoice RFC is not the listed TROMAX RFC: same name, different taxpayer
    assert out["light"] == "VERDE"
    assert out["reports"][0]["findings"][0]["level"] == "descartada"
    assert out["opinion"].startswith("Semáforo: VERDE")


def test_cfdi_from_listed_issuer_is_red(screener):
    ent = next(e for e in screener.index.entities if "TROMAX" in e.name)
    out = run(screener, FakeLLM(), cfdi_xml=CFDI.decode().replace("TRO000000AA0", ent.rfc))
    assert out["light"] == ("ROJO" if ent.severity == "ALTO" else "VERDE")


def test_birth_date_contradiction_discards_ofac_hit(screener):
    out = run(screener, FakeLLM(), request="Revisa a: Jose de Jesus Amezcua Contreras, persona, nacido 1990-01-01")
    ofac = [a for a in out["adjudications"] if a["decision"] == "descartar"]
    assert ofac, out["adjudications"]


def test_careless_model_cannot_discard_or_invent(screener):
    out = run(screener, FakeLLM(careless=True), request="Revisa a: Jose de Jesus Amezcua Contreras")
    assert all(a["decision"] == "escalar" for a in out["adjudications"])
    assert all(r["party"].get("rfc", "") == "" for r in out["reports"]), "invented RFC must be dropped"
    assert out["opinion_source"] == "template"
    assert out["light"] == "AMARILLO"


def test_validator_flags_wrong_light_and_unknown_rfc():
    facts = {"semaforo_general": "ROJO", "partes": [{"parte": "X", "hallazgos": []}]}
    probs = validate_opinion("Semáforo: VERDE. RFC ABC010101AB1 en OFAC.", facts)
    assert len(probs) == 3


def test_human_in_the_loop_pauses_and_resumes(screener):
    ent = next(e for e in screener.index.entities if e.list_id == "SAT_69B" and e.status == "DEFINITIVO" and len(e.rfc) == 12)
    g = build_graph(screener, FakeLLM(), checkpointer=InMemorySaver(), human_in_the_loop=True)
    cfg = {"configurable": {"thread_id": "t1"}}
    out = g.invoke({"request": f"Revisa al proveedor con RFC {ent.rfc}"}, cfg)
    assert "__interrupt__" in out and out["light"] == "ROJO"
    final = g.invoke(Command(resume={"approve": False, "note": "No operar"}), cfg)
    assert final["review"]["approve"] is False
    assert final["opinion"].startswith("Semáforo: ROJO")


def test_same_date_in_another_format_is_not_a_contradiction():
    # found by the validation (validador-genai-mrm CP-01): string comparison let these through
    from contraparte.agent import _discard_is_grounded
    rec = {"remarks": "DOB 16 Oct 1962; POB Sinaloa, Mexico", "country": "Mexico"}
    same = {"decision": "descartar", "campo": "birth_date", "valor_consulta": "1962-10-16", "valor_registro": "16 Oct 1962"}
    assert not _discard_is_grounded(same, {"birth_date": "1962-10-16"}, rec)
    assert not _discard_is_grounded(dict(same, valor_consulta="16 de octubre de 1962"),
                                    {"birth_date": "16 de octubre de 1962"}, rec)
    other = dict(same, valor_consulta="1979-10-16")
    assert _discard_is_grounded(other, {"birth_date": "1979-10-16"}, rec)
    # a date the record does not list cannot ground a discard
    assert not _discard_is_grounded(dict(other, valor_registro="16 Oct 1961"), {"birth_date": "1979-10-16"},
                                    dict(rec, remarks="DOB 16 Oct 1962; nota 16 Oct 1961"))


def test_opinion_validator_catches_full_list_names_and_clearance():
    facts = {"semaforo_general": "AMARILLO", "revision_humana": None,
             "partes": [{"parte": "X", "rol": "otro", "semaforo": "AMARILLO", "notas": [],
                         "hallazgos": [{"lista": "OFAC Specially Designated Nationals (EE. UU.)", "nombre_en_lista": "X",
                                        "rfc_en_lista": "", "estatus": "", "nivel": "posible", "motivo": "m"}]}]}
    base = "Semáforo: AMARILLO. Revisar antes de operar. X: posible en OFAC."
    assert validate_opinion(base, facts) == []
    assert validate_opinion(base + " También está en la lista del Consejo de Seguridad de las Naciones Unidas.", facts)
    assert validate_opinion(base + " No existe ningún riesgo y puede operar con normalidad.", facts)
    assert validate_opinion(base + " Aparece como EFOS del SAT.", facts)
