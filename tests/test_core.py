from contraparte import normalize, rfc
from contraparte.cfdi import parse_cfdi
from contraparte.sources import load_all

from conftest import FIXTURES


def test_normalize_removes_legal_form_accents_and_fillers():
    assert normalize.canonical("ASESORES EN AVALÚOS Y ACTIVOS, S.A. DE C.V.") == "ASESORES AVALUOS ACTIVOS"
    assert normalize.canonical("Noida Mart S.A.S. de C.V.") == "NOIDA MART"
    assert normalize.sorted_key("AMEZCUA CONTRERAS, Jose de Jesus") == normalize.sorted_key("José de Jesús Amezcua Contreras")


def test_phonetic_folds_spanish_spellings():
    assert normalize.phonetic("VAZQUEZ") == normalize.phonetic("BASQUES")
    assert normalize.phonetic("JIMENEZ") == normalize.phonetic("GIMENEZ")
    assert normalize.phonetic("CHAVEZ") != normalize.phonetic("JAVES")


def test_rfc_check_digit():
    base = "LOGJ800101AB"
    assert rfc.is_valid(base + rfc.check_digit(base))
    assert not rfc.has_valid_check_digit(base + ("0" if rfc.check_digit(base) != "0" else "1"))


def test_parsers_read_every_list():
    ents = load_all(FIXTURES)
    lists = {e.list_id for e in ents}
    assert {"SAT_69B", "SAT_69_FIRMES", "SAT_69_NO_LOCALIZADOS", "SAT_69_SENTENCIAS", "OFAC_SDN", "UN"} <= lists
    ofac = [e for e in ents if e.list_id == "OFAC_SDN" and e.rfc]
    assert ofac, "OFAC remarks carry Mexican RFCs"
    assert all(e.name for e in ents if e.list_id == "SAT_69B")


def test_rfc_hit_is_red_for_69b_definitivo(screener):
    ent = next(e for e in screener.index.entities if e.list_id == "SAT_69B" and e.status == "DEFINITIVO" and len(e.rfc) == 12)
    rep = screener.screen(rfc=ent.rfc)
    assert rep.light == "ROJO"
    assert rep.findings[0].level == "confirmada"


def test_cleared_taxpayer_is_informative_not_red(screener):
    rep = screener.screen(name="Asesores en Avaluos y Activos", rfc="AAA080808HL8")
    assert rep.light == "VERDE"
    assert rep.findings[0].level == "informativa"


def test_name_with_typo_and_no_rfc_asks_for_review(screener):
    rep = screener.screen(name="Troamx SA de CV")
    assert rep.light == "AMARILLO"
    assert "TROMAX" in rep.findings[0].hit.matched_name


def test_ofac_name_in_spanish_order_with_misspelling(screener):
    rep = screener.screen(name="José de Jesús Amescua Contreras")
    top = rep.findings[0]
    assert top.hit.entity.list_id == "OFAC_SDN" and top.level == "posible"
    assert rep.light == "AMARILLO"


def test_different_rfc_discards_homonym(screener):
    rep = screener.screen(name="Juan Lopez Garcia", rfc="LOGJ991231ZZ9")
    assert rep.light == "VERDE"
    assert all(f.level == "descartada" for f in rep.findings)


def test_generic_rfc_is_not_an_identifier(screener):
    rep = screener.screen(rfc="XAXX010101000")
    assert rep.light == "VERDE"
    assert "genérico" in rep.notes[0]


CFDI = b"""<?xml version="1.0" encoding="UTF-8"?>
<cfdi:Comprobante xmlns:cfdi="http://www.sat.gob.mx/cfd/4" xmlns:tfd="http://www.sat.gob.mx/TimbreFiscalDigital"
 Version="4.0" Fecha="2026-11-03T10:00:00" Total="11600.00">
  <cfdi:Emisor Rfc="TRO000000AA0" Nombre="TROMAX" RegimenFiscal="601"/>
  <cfdi:Receptor Rfc="XAXX010101000" Nombre="PUBLICO EN GENERAL" UsoCFDI="S01"/>
  <cfdi:Complemento><tfd:TimbreFiscalDigital UUID="6f1c2c1e-0000-4000-8000-000000000001"/></cfdi:Complemento>
</cfdi:Comprobante>"""


def test_parse_cfdi():
    p = parse_cfdi(CFDI)
    assert p.emisor_nombre == "TROMAX" and p.version == "4.0"
    assert p.uuid.startswith("6F1C2C1E")


def test_cfdi_with_entities_is_refused():
    import pytest

    with pytest.raises(ValueError):
        parse_cfdi(b'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "b">]><Comprobante/>')


def test_name_core_drops_notes_but_keeps_surname_given_order():
    assert normalize.name_core("Vicente Carrillo Fuentes (proveedor nuevo)") == "VICENTE CARRILLO FUENTES"
    assert normalize.name_core("Vicente Carrillo Fuentes, socio") == "VICENTE CARRILLO FUENTES"
    assert normalize.name_core("Vicente Carrillo Fuentes - cliente desde 2019") == "VICENTE CARRILLO FUENTES"
    assert normalize.name_core("Vicente Carrillo Fuentes proveedor nuevo") == "VICENTE CARRILLO FUENTES"
    assert normalize.name_core("CARRILLO FUENTES, Vicente") == ""
    assert normalize.name_core("Tromax SA de CV") == ""


def test_notes_around_a_listed_name_do_not_hide_it(screener):
    # found by the validation (validador-genai-mrm CP-05): two extra words used to give VERDE
    for q in ("Jose de Jesus Amezcua Contreras (proveedor nuevo)", "Jose de Jesus Amezcua Contreras, socio"):
        r = screener.screen(q)
        assert r.light == "AMARILLO", q
        assert r.findings[0].hit.via == "name_core"
        assert "notas" in r.findings[0].reason
