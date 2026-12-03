"""OPP 0.2 in the engine: destination registry, purposes, obligations and the decision record.

The scenarios follow the threat list of the 0.2 design: what must happen when protected compute is
available, advertised but unproven, expired, unavailable, or beside the point."""
import copy
import json
import pathlib

import jsonschema
import pytest
import yaml

import opp
import opp_engine.cli as cli
import opp_engine.engine as engine_mod
import opp_engine.server as server_mod

FIX = pathlib.Path(__file__).parent / "fixtures"
TODAY = "2026-12-03"
PURPOSE = "medical_analysis"
HEALTH = "Summarise the oncology file for the ward round."
OBLIGATIONS = ["enforce_mode", "no_plaintext_fallback", "check_output", "record_decision"]


def model_doc():
    doc = yaml.safe_load((FIX / "conformance.opp.yaml").read_text())
    doc["terms"] = [{"term": "oncology file", "class": "special.health", "status": "certified"},
                    {"term": "genome report", "class": "special.genetic", "status": "certified"}]
    return doc


def make(purposes=(PURPOSE,), **kw):
    return engine_mod.Engine(opp.Model(model_doc()), destinations=FIX / "conformance.destinations.yaml",
                             purposes=purposes, **kw)


def check(eng, content=HEALTH, destination="external_ai", **kw):
    kw.setdefault("today", TODAY)
    kw.setdefault("obligations_supported", True)
    return eng.check(content, destination, **kw)


def test_ordinary_api_receives_restricted_data():
    r = check(make())
    assert r["verdict"] == "block" and r["safe_content"] is None
    assert r["decision"]["destination"] == {"category": "external_ai", "mechanism": "plaintext", "assurance": "asserted"}
    assert r["decision"]["obligations"] == []


def test_approved_protected_route_is_allowed_with_obligations():
    for dest, mode, mech, level in (("vendor-x", "enclave", "tee", "verified"), ("vendor-y-fhe", None, "fhe", "approved")):
        r = check(make(), destination=dest, mode=mode, purpose=PURPOSE)
        d = r["decision"]
        assert r["verdict"] == "allow" and r["safe_content"] == HEALTH
        assert d["obligations"] == OBLIGATIONS and d["rules"] == ["health-private-compute"]
        assert d["destination"]["mechanism"] == mech and d["destination"]["assurance"] == level
        assert d["purpose"] == {"id": PURPOSE, "status": "authorised"} and d["evidence"]


def test_a_caller_that_does_not_handle_obligations_gets_review():
    r = check(make(), destination="vendor-y-fhe", purpose=PURPOSE, obligations_supported=False)
    assert r["verdict"] == "review" and r["safe_content"] is None and "obligations" in r["summary"]
    assert r["decision"]["obligations"] == OBLIGATIONS


def test_advertised_but_unverified_protection_is_blocked():
    r = check(make(), destination="vendor-z", purpose=PURPOSE)
    assert r["verdict"] == "block" and r["findings"][0]["unmet"] is True
    assert r["decision"]["destination"]["assurance"] == "asserted" and r["decision"]["obligations"] == []


def test_expired_evidence_fails_closed():
    assert check(make(), destination="vendor-x", mode="enclave", purpose=PURPOSE, today="2027-07-01")["verdict"] == "block"
    r = check(make(), destination="vendor-y-fhe", purpose=PURPOSE, today="2027-03-01")
    assert r["verdict"] == "block" and r["decision"]["evidence"] == []


def test_no_downgrade_to_plaintext():
    # The protected mode is unavailable, so the sender asks again for the plaintext mode of the same service.
    r = check(make(), destination="vendor-x", mode="api", purpose=PURPOSE)
    assert r["verdict"] == "block" and r["findings"][0]["unmet"] is True


def test_output_is_checked_against_where_it_goes_next():
    # The answer came back over an encrypted route; publishing it is a separate question.
    r = check(make(), content="Result: the oncology file shows remission.", destination="public", stage="output",
              purpose=PURPOSE)
    assert r["verdict"] == "block" and r["decision"]["stage"] == "output"


def test_a_stated_purpose_is_not_an_authorisation():
    r = check(make(purposes=()), destination="vendor-y-fhe", purpose=PURPOSE)
    assert r["verdict"] == "block" and r["decision"]["purpose"] == {"id": PURPOSE, "status": "asserted"}
    with pytest.raises(ValueError, match="unknown purpose"):
        check(make(), purpose="research")
    with pytest.raises(ValueError, match="not declared"):
        make(purposes=("research",))


def test_a_caller_cannot_describe_or_invent_a_destination():
    eng = make()
    for dest, mode in (("external_ai", "enclave"), ("vendor-x", None), ("vendor-x", "fhe"), ("vendor-q", None)):
        with pytest.raises(ValueError):
            check(eng, destination=dest, mode=mode, purpose=PURPOSE)
    with pytest.raises(ValueError, match="registry"):
        engine_mod.Engine(opp.Model(model_doc())).check("x", "vendor-x")


def test_explicit_prohibition_holds_even_with_fhe():
    r = check(make(), content="Attach the genome report.", destination="vendor-y-fhe", purpose=PURPOSE)
    assert r["verdict"] == "block" and r["decision"]["rules"] == ["genetic-never"]


def test_mixed_content_takes_the_strictest_action():
    text = HEALTH + " Also attach the genome report and write to jane@example.com."
    r = check(make(), content=text, destination="vendor-x", mode="enclave", purpose=PURPOSE)
    by_class = {f["class"]: f["action"] for f in r["findings"]}
    assert by_class == {"special.health": "allow", "special.genetic": "block", "personal.email": "allow"}
    assert r["verdict"] == "block" and r["safe_content"] is None


def test_a_0_1_model_behaves_as_before():
    eng = engine_mod.Engine(opp.Model(FIX / "northwind-coaching.opp.yaml"))
    r = eng.check("Write to jane@example.com", "external_ai")
    assert r["verdict"] == "pseudonymize" and r["safe_content"] == "Write to <EMAIL_1>"
    assert r["destination"] == "external_ai" and r["model"] == "northwind-coaching"
    assert r["decision"]["rules"] == ["default.confidential.external_ai"] and r["decision"]["obligations"] == []


def test_decision_conforms_and_is_bound_to_the_content():
    eng = make()
    a = check(eng, destination="vendor-y-fhe", purpose=PURPOSE)
    b = check(eng, content=HEALTH + " ", destination="vendor-y-fhe", purpose=PURPOSE)
    validator = jsonschema.Draft202012Validator(opp.schema("decision"))
    for r in (a, b, check(eng), check(eng, content=[{"note": HEALTH}], destination="partner")):
        assert [e.message for e in validator.iter_errors(r)] == []
    assert a["decision"]["id"] != b["decision"]["id"]
    assert a["decision"]["content_digest"] != b["decision"]["content_digest"]
    assert a["decision"]["model"]["digest"].startswith("sha256:") and a["decision"]["registry"]["name"]
    assert a["decision"]["expires"] > a["decision"]["at"]
    assert [d["id"] for d in a["decision"]["detectors"]] == ["rules"] and a["decision"]["detectors"][0]["covers"]


def test_decision_log_holds_no_content_or_values(tmp_path):
    log = tmp_path / "decisions.jsonl"
    eng = make(decision_log=str(log))
    check(eng, content="The oncology file of jane@example.com", destination="vendor-y-fhe", purpose=PURPOSE)
    check(eng)
    lines = [json.loads(x) for x in log.read_text().splitlines()]
    assert len(lines) == 2 and lines[0]["verdict"] == "pseudonymize" and lines[1]["verdict"] == "block"
    assert lines[0]["findings"] == {"personal.email:pseudonymize": 1, "special.health:allow": 1}
    raw = log.read_text()
    assert "nav-title" not in raw and "oncology" not in raw and "start" not in raw


def test_field_level_sensitivity_and_handling_are_applied():
    doc = yaml.safe_load((FIX / "northwind-coaching.opp.yaml").read_text())
    field = next(f for s in doc["sources"] for d in s["datasets"] for f in d.get("fields", []) if f["name"] == "full_name")
    before = engine_mod.Engine(opp.Model(copy.deepcopy(doc))).check({"full_name": "A B"}, "partner")["verdict"]
    field.update(sensitivity="restricted", handling="block")
    after = engine_mod.Engine(opp.Model(doc)).check({"full_name": "A B"}, "partner")
    assert before != "block" and after["verdict"] == "block"
    assert after["findings"][0]["sensitivity"] == "restricted"


def test_http_api_carries_mode_purpose_and_decision():
    testclient = pytest.importorskip("fastapi.testclient")
    c = testclient.TestClient(server_mod.create_app(make(), token="t0k"))
    h = {"Authorization": "Bearer t0k"}
    assert c.post("/v1/check", json={"content": "x"}).status_code == 401
    assert c.post("/v1/check", json={"content": "x"}, headers={"Authorization": "Bearer t0"}).status_code == 401
    body = {"content": HEALTH, "destination": "vendor-x", "mode": "enclave", "purpose": PURPOSE}
    r = c.post("/v1/check", json=body, headers=h).json()
    assert r["verdict"] == "review" and r["decision"]["obligations"]          # obligations not declared as handled
    r = c.post("/v1/check", json={**body, "obligations_supported": True}, headers=h).json()
    assert r["verdict"] == "allow" and r["decision"]["destination"]["id"] == "vendor-x"
    assert c.post("/v1/check", json={**body, "mode": "nope"}, headers=h).status_code == 422
    assert c.post("/v1/check", json={**body, "purpose": "research"}, headers=h).status_code == 422
    assert c.post("/v1/explain", json={"query": "special.health"}, headers=h).json()["matches"]
    assert [d["id"] for d in c.get("/v1/destinations", headers=h).json()["destinations"]][0] == "vendor-x"


def test_cli_refuses_to_serve_on_a_network_without_authentication(monkeypatch):
    model = str(FIX / "northwind-coaching.opp.yaml")
    monkeypatch.delenv("OPP_TOKEN", raising=False)
    with pytest.raises(SystemExit, match="without a bearer token"):
        cli.main(["serve", model, "--http", "0.0.0.0:8765"])
    with pytest.raises(SystemExit, match="no caller authentication"):
        cli.main(["serve", model, "--mcp", "sse"])


def test_cli_check_with_a_registry(capsys):
    args = ["check", str(FIX / "northwind-coaching.opp.yaml"), "--destinations", str(FIX / "northwind.destinations.yaml"),
            "--dest", "hosted-llm", "--mode", "confidential", "Write to jane@example.com"]
    assert cli.main(args) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["decision"]["destination"]["mechanism"] == "tee" and out["verdict"] == "pseudonymize"
    with pytest.raises(SystemExit, match="several modes"):
        cli.main([a for a in args if a not in ("--mode", "confidential")])
