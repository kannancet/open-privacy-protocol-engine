"""A company's own classification settings and concept field names, at generation and at check time."""
import pathlib

import opp
from opp_engine.connectors import Column, Source, Table
from opp_engine.engine import Engine
from opp_engine.generate import generate

EX = pathlib.Path(__file__).parent / "fixtures" / "northwind-coaching.opp.yaml"


def company_model():
    d = opp.read(EX)
    d["classifications"] = [{"class": "confidential.revenue", "sensitivity": "restricted", "handling": "block",
                             "name_hints": ["net_sales"], "cues": ["bookings number"],
                             "reason": "Inside information until results day.", "status": "certified"}]
    d["concepts"][1]["name_hints"] = ["special_discount_pct"]
    return d


def test_generator_uses_company_field_names():
    src = Source("finance", "database", "postgresql://db/finance",
                 [Table("monthly", [Column("net_sales", "numeric", [1200, 1300]), Column("special_discount_pct", "numeric", [5])])])
    doc = generate([src], name="acme", organization="Acme", previous=company_model())
    assert opp.validate(doc) == []
    fields = {f["name"]: {c["class"] for c in f.get("classes", [])} for f in doc["sources"][0]["datasets"][0]["fields"]}
    assert "confidential.revenue" in fields["net_sales"]
    assert "org.pricing_exceptions" in fields["special_discount_pct"]
    assert doc["classifications"][0]["class"] == "confidential.revenue"


def test_check_uses_company_phrases_and_levels():
    r = Engine(company_model()).check("The bookings number for Q3 is ready.", "internal")
    hit = [f for f in r["findings"] if f["class"] == "confidential.revenue"]
    assert hit and hit[0]["sensitivity"] == "restricted" and r["verdict"] == "block"
