import asyncio
import json
import sys
from pathlib import Path

import pytest
import yaml

import opp
from opp_engine.cli import main
from opp_engine.connectors import connect, safe_locator
from opp_engine.detect import detect, iban_ok, luhn_ok, value_shape
from opp_engine.engine import Engine
from opp_engine.generate import generate

sys.path.insert(0, str(Path(__file__).parent))
import sample_data  # noqa: E402


@pytest.fixture(scope="module")
def data(tmp_path_factory):
    return sample_data.build(tmp_path_factory.mktemp("data"))


@pytest.fixture(scope="module")
def model_doc(data):
    sources = [connect(data["db"]), connect(data["exports"]), connect(data["docs"])]
    doc = generate(sources, "northwind", "Northwind (fictional)")
    assert opp.validate(doc) == []
    return doc


def classes_of(doc, dataset, field):
    for s in doc["sources"]:
        for d in s["datasets"]:
            if d["name"] == dataset:
                for f in d.get("fields", []):
                    if f["name"] == field:
                        return {c["class"] for c in f.get("classes", [])}
                return {c["class"] for c in d.get("topics", [])}
    raise KeyError(dataset)


def test_detectors():
    t = "mail a.b@ex.example, card 4111 1111 1111 1111, bad card 4111 1111 1111 1112, ip 10.2.3.4, key sk-abcdefghijklmnopqrstuvwx"
    types = [s.type for s in detect(t)]
    assert types == ["EMAIL", "CARD", "IP", "API_KEY"]
    assert luhn_ok("4111111111111111") and not luhn_ok("4111111111111112")
    assert iban_ok("GB82 WEST 1234 5698 7654 32") and not iban_ok("GB82 WEST 1234 5698 7654 33")
    assert [s.type for s in detect("password: hunter2!")] == ["SECRET"]
    assert detect("released 2026-01-15, pi is 3.14159") == []
    assert value_shape("CE-123456") == "CE-[0-9]{6}" and value_shape("ab12") == "[a-z]{2}[0-9]{2}"


def test_locators_never_keep_credentials():
    assert safe_locator("postgresql://bob:s3cret@db.internal:5432/crm?sslmode=require") == "postgresql://db.internal:5432/crm"


def test_generated_classes(model_doc):
    assert classes_of(model_doc, "coachees", "email") == {"personal.email"}
    assert classes_of(model_doc, "coachees", "iban") == {"personal.account_number"}
    assert classes_of(model_doc, "coachees", "full_name") == {"personal.name"}
    assert "personal.record_identifier" in classes_of(model_doc, "coachees", "coachee_id")
    assert classes_of(model_doc, "products", "product_name") == set()          # not a person
    assert classes_of(model_doc, "app_users", "api_token") == {"credential.secret"}
    assert {"special.health", "confidential.people"} <= classes_of(model_doc, "session_notes", "note")
    assert classes_of(model_doc, "payments.csv", "card_number") == {"personal.payment_card"}
    assert classes_of(model_doc, "payments.csv", "cardholder") == {"personal.name"}
    assert classes_of(model_doc, "events.jsonl", "user.email") == {"personal.email"}
    assert {"confidential.revenue", "confidential.marking", "confidential.customers"} <= classes_of(model_doc, "board-update.md", None)
    ids = {i["pattern"] for i in model_doc["identifiers"]}
    assert ids == {"CE-[0-9]{6}"}
    assert all(c["status"] == "proposed" for s in model_doc["sources"] for d in s["datasets"]
               for f in d.get("fields", []) for c in f.get("classes", []))


def test_no_values_are_written(model_doc, data):
    text = yaml.safe_dump(model_doc)
    for leaked in ("@mail-", "CE-1", "sk-", "Okafor", "Globex", "4111", "cfo@northwind"):
        assert leaked not in text, leaked


def test_certified_entries_survive_regeneration(data, model_doc):
    prev = json.loads(json.dumps(model_doc))
    f = next(f for s in prev["sources"] for d in s["datasets"] if d["name"] == "coachees" for f in d["fields"] if f["name"] == "employer")
    f["classes"] = [{"class": "personal.name", "confidence": 1.0, "status": "certified",
                     "evidence": [{"kind": "person", "detail": "reviewed"}]}]
    prev["concepts"] = [{"id": "org.coachee_notes", "label": "Coachee notes", "description": "Notes about a coachee.",
                         "extends": "confidential.people", "cues": ["coachee struggles"], "status": "certified"}]
    again = generate([connect(data["db"])], "northwind", "Northwind (fictional)", previous=prev)
    assert opp.validate(again) == []
    emp = next(f for s in again["sources"] for d in s["datasets"] if d["name"] == "coachees" for f in d["fields"] if f["name"] == "employer")
    assert emp["classes"][0]["status"] == "certified" and emp["classes"][0]["class"] == "personal.name"
    assert again["concepts"][0]["id"] == "org.coachee_notes"


def test_engine_text_and_records(model_doc):
    eng = Engine(opp.Model(model_doc))
    r = eng.check("Write to jane@acme.example about CE-123456 and CE-123456 again.", "external_ai")
    assert r["verdict"] == "pseudonymize"
    assert r["safe_content"] == "Write to <EMAIL_1> about <RECORD_IDENTIFIER_1> and <RECORD_IDENTIFIER_1> again."
    assert all("value" not in f for f in r["findings"])
    assert eng.check("Card 4111 1111 1111 1111", "external_ai")["verdict"] == "block"
    assert eng.check("Card 4111 1111 1111 1111", "external_ai")["safe_content"] is None
    assert eng.check("How do I sort a list in Python?", "public")["verdict"] == "allow"
    rows = eng.check([{"email": "x@y.example", "plan_tier": "pro"}], "partner", dataset="coachees")
    assert rows["verdict"] == "pseudonymize" and rows["safe_content"] == [{"email": "<EMAIL_1>", "plan_tier": "pro"}]
    assert eng.check("password=hunter2xyz", "internal")["safe_content"] == "password=[REDACTED SECRET]"
    ex = eng.explain("CE-777777")["matches"]
    assert ex and ex[0]["kind"] == "identifier"
    with pytest.raises(ValueError):
        eng.check("x", "the moon")


def test_http_api(model_doc):
    from fastapi.testclient import TestClient
    from opp_engine.server import create_app
    c = TestClient(create_app(Engine(opp.Model(model_doc)), token="t0k"))
    assert c.get("/healthz").status_code == 401
    h = {"Authorization": "Bearer t0k"}
    r = c.post("/v1/check", json={"content": "mail me at a@b.example", "destination": "external_ai"}, headers=h).json()
    assert r["verdict"] == "pseudonymize" and r["safe_content"] == "mail me at <EMAIL_1>"
    assert c.post("/v1/check", json={"content": "x", "destination": "mars"}, headers=h).status_code == 422
    assert any(x["class"] == "special.health" for x in c.get("/v1/classes?group=special", headers=h).json())


def test_mcp_tools(model_doc):
    from opp_engine.mcp_server import build
    mcp = build(Engine(opp.Model(model_doc)))
    names = {t.name for t in asyncio.run(mcp.list_tools())}
    assert names == {"check", "explain", "list_classes", "list_destinations", "overview"}
    out = asyncio.run(mcp.call_tool("check", {"content": "card 4111 1111 1111 1111", "destination": "external_ai"}))
    content = out.content if hasattr(out, "content") else out[0]
    res = json.loads(content[0].text)
    assert res["verdict"] == "block" and res["findings"][0]["class"] == "personal.payment_card"


def test_cli_generate_and_check(data, tmp_path, capsys):
    out = tmp_path / "m.opp.yaml"
    assert main(["generate", data["db"], "--name", "t", "--org", "T", "-o", str(out), "--report", str(tmp_path / "r.md")]) == 0
    assert opp.validate(out) == [] and "Privacy model review" in (tmp_path / "r.md").read_text()
    capsys.readouterr()
    assert main(["check", str(out), "--dest", "public", "token sk-abcdefghijklmnopqrstuvwxyz123"]) == 2
    assert json.loads(capsys.readouterr().out)["verdict"] == "block"
