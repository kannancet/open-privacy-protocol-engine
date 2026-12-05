"""scan, sources, remove and send: a privacy model built one source at a time."""
import http.server
import json
import sys
import threading
from pathlib import Path

import pytest
import yaml

import opp
from opp_engine import cli, connectors, scan
from opp_engine.cli import main

sys.path.insert(0, str(Path(__file__).parent))
import sample_data  # noqa: E402


@pytest.fixture
def work(tmp_path, monkeypatch):
    """An empty working folder next to sample sources, with the model switched off."""
    data = sample_data.build(tmp_path / "data")
    here = tmp_path / "work"
    here.mkdir()
    monkeypatch.chdir(here)
    monkeypatch.setenv("OPP_MODEL", "off")
    monkeypatch.delenv("OPP_HUB", raising=False)
    monkeypatch.delenv("OPP_HUB_TOKEN", raising=False)
    monkeypatch.setenv("OPP_ENGINE_HOME", str(tmp_path / "config"))
    return data


def model(path="acme.opp.yaml"):
    doc = yaml.safe_load(Path(path).read_text())
    assert opp.validate(doc) == []
    return doc


def scanned(path="acme.scan.yaml"):
    return model(path)


def overview(doc):
    assert "extensions" not in doc, "the overview is part of the model now, not a vendor extension"
    return {k: doc[k] for k in ("industry", "frameworks", "data_types")}


def ids(doc):
    return [s["id"] for s in doc["sources"]]


def test_scan_then_generate_then_scan_more(work, capsys):
    # scan only reads: everything it saw goes into the scan file, and there is no model yet.
    assert main(["scan", work["db"], "--org", "Acme"]) == 0
    seen = scanned()
    assert (seen["name"], seen["organization"], ids(seen)) == ("acme", "Acme", ["crm_db"])
    assert "detectors: rule detectors" in seen["provenance"]["notes"]
    assert not Path("acme.opp.yaml").exists()
    out = capsys.readouterr().out
    assert "Scanned 1 source with rule detectors." in out and "Wrote acme.scan.yaml: 1 source scanned so far" in out
    assert "Next: opp-engine generate" in out
    with pytest.raises(SystemExit) as e:
        main(["profiles"])
    assert "opp-engine generate" in str(e.value)

    # generate writes the model: only the fields where something private was found.
    assert main(["generate"]) == 0
    doc = model()
    every = [f for d in seen["sources"][0]["datasets"] for f in d["fields"]]
    kept = [f for d in doc["sources"][0]["datasets"] for f in d["fields"]]
    assert 0 < len(kept) < len(every) and all(f.get("classes") or f.get("identifier") for f in kept)
    assert {f["name"] for f in kept} == {f["name"] for f in every if f.get("classes") or f.get("identifier")}
    assert "with private or confidential data" in doc["sources"][0]["description"]
    out = capsys.readouterr().out
    assert "Wrote acme.opp.yaml:" in out and f"{len(kept)} of {len(every)} fields kept" in out and "Next: opp-engine view" in out

    # On top: a description, the industry, the frameworks, and every kind of data with what to do with it.
    assert list(doc)[:7] == ["opp", "name", "organization", "description", "industry", "frameworks", "data_types"]
    assert doc["description"].startswith("Privacy model of Acme:")
    ov = overview(doc)
    assert ov["industry"]["id"] and {f["id"] for f in ov["frameworks"]} >= {"gdpr", "hipaa"}
    email = next(t for t in ov["data_types"] if t["class"] == "personal.email")
    assert email["sensitivity"] == "confidential" and email["handling"] == "pseudonymize"
    assert email["destinations"] == {"internal": "allow", "partner": "pseudonymize", "external_ai": "pseudonymize", "public": "block"}
    assert 0 < email["risk"]["score"] <= 100 and email["risk"]["level"] in ("low", "medium", "high", "critical")
    assert email["found_in"]["fields"] >= 1 and email["found_in"]["sources"] == ["crm_db"] and email["review"] == "proposed"
    gdpr = next(f for f in email["frameworks"] if f["id"] == "gdpr")
    assert gdpr["clauses"][0]["clause"] == "Art. 4(1)" and "personal data" in gdpr["clauses"][0]["summary"]
    scores = [t["risk"]["score"] for t in ov["data_types"]]
    assert scores == sorted(scores, reverse=True)

    # A reviewer certifies a class and adds a concept; scanning more and generating again keeps both.
    field = next(f for d in doc["sources"][0]["datasets"] if d["name"] == "coachees"
                 for f in d["fields"] if f["name"] == "email")
    field["classes"][0]["status"] = "certified"
    doc["concepts"] = [{"id": "org.coaching_notes", "label": "Coaching notes", "extends": "confidential.people", "description": "Notes a coach writes about a coachee.",
                        "cues": ["coaching session"], "status": "certified"}]
    Path("acme.opp.yaml").write_text(yaml.safe_dump(doc, sort_keys=False))
    before = json.dumps(seen["sources"][0], sort_keys=True)

    assert main(["scan", work["exports"], work["docs"]]) == 0          # no --org: the model knows
    seen = scanned()
    assert ids(seen) == ["crm_db", "exports", "docs"]
    assert json.dumps(seen["sources"][0], sort_keys=True) == before, "a source not named again is left exactly as it was"
    assert "Updated acme.scan.yaml: 3 sources scanned so far" in capsys.readouterr().out
    assert ids(model()) == ["crm_db"], "the model changes only when it is generated"
    assert main(["generate", "--industry", "hr", "--frameworks", "gdpr,ccpa"]) == 0
    doc = model()
    assert ids(doc) == ["crm_db", "exports", "docs"]
    assert doc["concepts"][0]["id"] == "org.coaching_notes"
    ov = overview(doc)
    assert ov["industry"]["id"] == "hr" and [f["id"] for f in ov["frameworks"]] == ["gdpr", "ccpa"]
    assert any(t["class"] == "org.coaching_notes" and t["group"] == "organization" for t in ov["data_types"])
    assert all(f["id"] in ("gdpr", "ccpa") for t in ov["data_types"] for f in t["frameworks"])
    assert "Updated acme.opp.yaml:" in capsys.readouterr().out

    # Reading a source again and generating keeps what was certified, and the choices made before.
    assert main(["scan", work["db"]]) == 0 and main(["generate"]) == 0
    doc = model()
    assert ids(doc) == ["crm_db", "exports", "docs"]
    field = next(f for d in doc["sources"][0]["datasets"] if d["name"] == "coachees"
                 for f in d["fields"] if f["name"] == "email")
    assert field["classes"][0]["status"] == "certified"
    assert any(i["id"] == "coachees_coachee_id" for i in doc["identifiers"])
    ov = overview(doc)
    assert ov["industry"]["id"] == "hr" and [f["id"] for f in ov["frameworks"]] == ["gdpr", "ccpa"]
    assert next(t for t in ov["data_types"] if t["class"] == "personal.email")["review"] == "proposed"   # exports' copy is not certified

    with pytest.raises(SystemExit) as e:
        main(["generate", "--frameworks", "gdpr,nope"])
    assert "unknown framework nope" in str(e.value)


def test_a_model_made_before_there_were_two_steps_is_its_own_scan(work):
    assert main(["scan", work["db"], "--org", "Acme"]) == 0
    Path("acme.scan.yaml").rename("acme.opp.yaml")                  # what older versions wrote: everything, as the model
    full = model()
    assert main(["generate"]) == 0
    doc = model()
    count = lambda d: sum(len(x.get("fields", [])) for s in d["sources"] for x in s["datasets"])
    assert 0 < count(doc) < count(full) and overview(doc)["data_types"]
    assert main(["scan", work["exports"]]) == 0                        # and scanning more starts out of it
    assert ids(scanned()) == ["crm_db", "exports"]


def test_the_overview_is_derived_and_machines_do_not_get_it(work):
    import opp_engine.overview as ov
    assert main(["scan", work["db"], "--org", "Acme"]) == 0 and main(["generate", "--frameworks", "gdpr"]) == 0
    doc = model()
    assert [(f["id"], f["basis"]) for f in doc["frameworks"]] == [("gdpr", ov.CHOSEN)]

    # An overview that no longer matches the model is never an input: generating writes it afresh.
    doc["data_types"][0]["class"] = "nope.nothing"
    Path("acme.opp.yaml").write_text(yaml.safe_dump(doc, sort_keys=False))
    assert opp.validate(doc) != []
    assert main(["generate"]) == 0
    doc = model()
    assert [f["id"] for f in doc["frameworks"]] == ["gdpr"] and "nope.nothing" not in {t["class"] for t in doc["data_types"]}

    # The version for machines leaves it out.
    assert main(["export", "-o", "acme.enforcement.opp.yaml"]) == 0
    small = model("acme.enforcement.opp.yaml")
    assert not any(k in small for k in ("industry", "frameworks", "data_types", "description"))

    # 0.2.0a7 and a8 kept the overview in a vendor extension; its choices carry over and it goes.
    for k in ov.OVERVIEW_KEYS:
        doc.pop(k)
    doc["extensions"] = [{"vendor_name": ov.VENDOR, "data": {"overview": {
        "industry": {"id": "finance", "basis": "set when the model was generated"}, "frameworks_chosen": ["hipaa"]}}}]
    Path("acme.opp.yaml").write_text(yaml.safe_dump(doc, sort_keys=False))
    assert main(["generate"]) == 0
    doc = model()
    assert doc["industry"]["id"] == "finance" and [f["id"] for f in doc["frameworks"]] == ["hipaa"] and "extensions" not in doc


def test_two_places_with_one_name_get_two_ids(work, tmp_path):
    other = tmp_path / "elsewhere" / "exports"
    other.mkdir(parents=True)
    (other / "people.csv").write_text("email\na@acme.example\nb@acme.example\n")
    assert main(["scan", work["exports"], str(other), "--org", "Acme"]) == 0
    assert ids(scanned()) == ["exports", "exports_2"]
    assert main(["scan", str(other)]) == 0
    assert ids(scanned()) == ["exports", "exports_2"], "the same place keeps its id"


def test_sources_and_remove(work, capsys):
    assert main(["scan", work["db"], work["exports"], "--org", "Acme"]) == 0 and main(["generate"]) == 0
    capsys.readouterr()
    assert main(["sources"]) == 0
    out = capsys.readouterr().out
    assert "2 sources" in out and "crm_db" in out and "exports" in out and "with private data" in out
    assert main(["sources", "--json"]) == 0
    rows = json.loads(capsys.readouterr().out)
    assert [r["id"] for r in rows] == ["crm_db", "exports"] and rows[0]["classes"]["personal.email"] >= 1

    with pytest.raises(SystemExit) as e:
        main(["remove", "crm_db", "nope"])
    assert "not a source" in str(e.value) and "Nothing was changed" in str(e.value)
    assert ids(scanned()) == ["crm_db", "exports"] and ids(model()) == ["crm_db", "exports"]

    had = {i["id"] for i in scanned()["identifiers"]}
    assert "coachees_coachee_id" in had
    assert main(["remove", "crm_db"]) == 0
    doc = scanned()
    assert ids(doc) == ["exports"] and ids(model()) == ["exports"], "the model follows"
    assert "coachees_coachee_id" not in {i["id"] for i in model().get("identifiers", [])}
    assert "coachees_coachee_id" not in {i["id"] for i in doc.get("identifiers", [])}, "its proposed format goes with it"
    assert "removed crm_db" in capsys.readouterr().out
    assert main(["remove", work["exports"]]) == 0                          # by locator
    assert ids(scanned()) == [] and ids(model()) == []


def test_remove_keeps_certified_formats_and_shared_ones():
    src = lambda i, ident: {"id": i, "type": "file", "locator": i, "datasets": [  # noqa: E731
        {"name": "t", "type": "file", "fields": [{"name": "ref", "identifier": ident}]}]}
    doc = {"sources": [src("a", "fmt_a"), src("b", "fmt_shared"), src("c", "fmt_shared"), src("d", "fmt_cert")],
           "identifiers": [{"id": "fmt_a", "status": "proposed"}, {"id": "fmt_shared", "status": "proposed"},
                           {"id": "fmt_cert", "status": "certified"}]}
    out, gone, unknown = scan.remove(doc, ["a", "b", "d"])
    assert [s["id"] for s in out["sources"]] == ["c"] and len(gone) == 3 and unknown == []
    assert [i["id"] for i in out["identifiers"]] == ["fmt_shared", "fmt_cert"]


def test_no_model_and_no_organization(work, monkeypatch):
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False, raising=False)
    with pytest.raises(SystemExit) as e:
        main(["scan", work["db"]])
    assert "--org" in str(e.value)
    with pytest.raises(SystemExit) as e:
        main(["sources"])
    assert "opp-engine scan" in str(e.value)
    with pytest.raises(SystemExit) as e:
        main(["scan", "missing-folder", "--org", "Acme"])
    assert "no such file or folder" in str(e.value)
    assert not list(Path(".").glob("*.yaml")), "a failed scan writes nothing"


def test_plain_database_urls_get_the_installed_driver(monkeypatch):
    import importlib.util
    have = {"psycopg2", "pymysql"}
    monkeypatch.setattr(importlib.util, "find_spec", lambda m: object() if m in have else None)
    assert connectors.driver_url("postgres://u@h/db") == "postgresql+psycopg2://u@h/db"
    assert connectors.driver_url("mysql://h/shop") == "mysql+pymysql://h/shop"
    assert connectors.driver_url("postgresql+asyncpg://h/db") == "postgresql+asyncpg://h/db"
    assert connectors.driver_url("sqlite:///x.db") == "sqlite:///x.db"
    have.clear()
    with pytest.raises(connectors.SourceError, match=r"open-privacy-protocol-engine\[postgres\]"):
        connectors.driver_url("postgresql://h/db")
    assert connectors.plain_url("postgres://h/db") == "postgresql://h/db"
    host = "pg1.internal:5432"
    assert scan.place(f"postgres://bob:pw@{host.upper()}/crm/") == scan.place(f"postgresql+psycopg://{host}/crm")


def test_passwords_are_asked_for_or_taken_from_the_environment(monkeypatch):
    asked = []

    def ask(prompt):
        asked.append(prompt)
        return "p@ss/word"
    assert scan.resolve_source("postgres://reader@db.internal/crm", ask=ask, interactive=True) == \
        "postgres://reader:p%40ss%2Fword@db.internal/crm"
    assert "reader@db.internal" in asked[0] and "p@ss" not in asked[0]
    # Already complete, not a login, or nobody at the terminal: left alone, nothing asked.
    for loc in ("postgres://reader:s3cret@db.internal/crm", "sqlite:///x.db", "https://intranet.example/handbook", "./exports"):
        assert scan.resolve_source(loc, ask=ask, interactive=True) == loc
    assert scan.resolve_source("postgres://reader@db.internal/crm", ask=ask, interactive=False) == "postgres://reader@db.internal/crm"
    assert len(asked) == 1
    monkeypatch.setenv("CRM_URL", "postgres://reader:s3cret@db.internal/crm")
    assert scan.resolve_source("env:CRM_URL") == "postgres://reader:s3cret@db.internal/crm"
    monkeypatch.delenv("CRM_URL")
    with pytest.raises(connectors.SourceError, match="CRM_URL is not set"):
        scan.resolve_source("env:CRM_URL")


def test_connection_errors_never_show_the_password(work, monkeypatch):
    def boom(loc, sample=200):
        raise RuntimeError("login failed for postgresql://u.clone:s3cr3t-pw@db.internal/crm")
    monkeypatch.setattr(connectors, "connect", boom)
    with pytest.raises(SystemExit) as e:
        main(["scan", "postgres://u.clone:s3cr3t-pw@db.internal/crm", "--org", "Acme"])
    assert "s3cr3t-pw" not in str(e.value) and "postgresql://db.internal/crm" in str(e.value)


def test_scan_reads_with_the_model_it_was_given(work, monkeypatch, capsys):
    """The detectors scan gets are the ones that read the data, and the model says which."""
    from opp_engine.detect import RuleDetector, Span
    seen = []

    class FakeModel:
        name = "opp-model"
        folder = Path("/cache/opp-model/v1")

        def find(self, text):
            seen.append(text)
            return [Span("PERSON", 0, len(text), 0.99, self.name)] if text in ("Globex", "Initech", "Umbrella") else []

    monkeypatch.setattr(cli, "_detectors", lambda a, auto=False: [RuleDetector(), FakeModel()])
    assert main(["scan", work["db"], "--org", "Acme"]) == 0
    doc = scanned()
    assert doc["provenance"]["notes"] == "detectors: rule detectors + OPP Model v1"
    assert "with rule detectors + OPP Model v1." in capsys.readouterr().out
    assert "Globex" in seen
    employer = next(f for d in doc["sources"][0]["datasets"] if d["name"] == "coachees"
                    for f in d["fields"] if f["name"] == "employer")
    assert "personal.name" in {c["class"] for c in employer.get("classes", [])}, "only the model could have found this"


# ---------------------------------------------------------------- the Hub
@pytest.fixture
def hub():
    got = {"posts": [], "auth": [], "codes": {"hub_model_abc123", "hub_model_once"}, "engines": {}, "draft": None,
           "edited": False, "deleted": []}

    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _answer(self, code, body):
            raw = json.dumps(body).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _engine(self):
            return got["engines"].get((self.headers.get("Authorization") or "")[len("Bearer "):])

        def _ok(self):
            got["auth"].append(self.headers.get("Authorization"))
            if self._engine():
                return True
            if self.headers.get("Authorization") != "Bearer hub_model_abc123":
                self._answer(401, {"error": "this upload token is not valid or has expired"})
                return False
            return True

        def do_GET(self):
            if self._ok():
                self._answer(200, {"organization": "Acme", "name": "acme"} if self.path.endswith("/connect") else {})

        def do_POST(self):
            body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
            if self.path == "/api/privacy-context/enroll":
                code = (self.headers.get("Authorization") or "")[len("Bearer "):]
                if code not in got["codes"]:
                    return self._answer(401, {"error": "this upload token is not valid or has expired"})
                got["codes"].discard(code)                       # a link works once
                token = f"hub_engine_{len(got['engines']) + 1}"
                got["engines"][token] = json.loads(body)
                return self._answer(200, {"id": "eng-1", "token": token, "organization": "Acme"})
            if self._ok():
                if self._engine():
                    q = dict(p.split("=") for p in self.path.partition("?")[2].split("&") if p)
                    if got["edited"] and q.get("replaces") != str(got["draft"]) and q.get("force") != "1":
                        return self._answer(409, {"error": "The draft on the Hub was edited there after your last sync."})
                    got["draft"], got["edited"] = (got["draft"] or 0) + 1, False
                got["posts"].append((self.path, self.headers.get("Content-Type"), body))
                self._answer(200, {"ok": True, "draft": {"id": got["draft"]}})

        def do_DELETE(self):
            token = (self.headers.get("Authorization") or "")[len("Bearer "):]
            got["deleted"].append(token)
            got["engines"].pop(token, None)
            self._answer(200, {"ok": True})

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    got["url"] = f"http://127.0.0.1:{srv.server_address[1]}"
    yield got
    srv.shutdown()


def test_hub_links():
    assert scan.hub_target("https://hub.example/connect/hub_model_ab12") == ("https://hub.example", "hub_model_ab12")
    assert scan.hub_target("https://intranet.example/hub/connect/hub_model_ab12/") == ("https://intranet.example/hub", "hub_model_ab12")
    assert scan.hub_target("https://hub.example", token="hub_model_x") == ("https://hub.example", "hub_model_x")
    for bad in ("hub.example", "http://hub.example/connect/hub_model_ab12", "https://hub.example"):
        with pytest.raises(connectors.SourceError):
            scan.hub_target(bad)


def test_scan_takes_the_organization_from_the_hub_and_sends_the_model(work, hub, capsys, monkeypatch):
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False, raising=False)
    assert main(["scan", work["exports"], "--hub", f"{hub['url']}/connect/hub_model_abc123"]) == 0
    doc = model()
    assert doc["organization"] == "Acme"
    (path, ctype, body), = hub["posts"]
    assert path == "/api/privacy-context/models" and ctype == "application/yaml"
    assert yaml.safe_load(body) == doc
    assert "as a draft" in capsys.readouterr().out

    assert main(["remove", "exports"]) == 0
    assert main(["send", f"{hub['url']}/connect/hub_model_abc123"]) == 0
    assert yaml.safe_load(hub["posts"][-1][2])["sources"] == []


def test_a_refused_token_is_said_plainly_and_the_model_is_still_written(work, hub):
    with pytest.raises(SystemExit) as e:
        main(["scan", work["exports"], "--org", "Acme", "--hub", f"{hub['url']}/connect/hub_model_wrong"])
    assert "401" in str(e.value) and "not valid or has expired" in str(e.value)
    assert ids(model()) == ["exports"] and hub["posts"] == []


# ---------------------------------------------------------------- enroll once, then sync
def test_enroll_scan_sync(work, hub, capsys, monkeypatch):
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False, raising=False)
    link = f"{hub['url']}/connect/hub_model_once"
    assert main(["enroll", link, "--name", "build-01"]) == 0
    assert hub["engines"] == {"hub_engine_1": {"name": "build-01", "version": cli.__version__}}
    saved = scan.enrollment_file()
    assert saved.stat().st_mode & 0o777 == 0o600
    kept = json.loads(saved.read_text())
    assert (kept["hub"], kept["token"], kept["organization"]) == (hub["url"], "hub_engine_1", "Acme")
    assert "hub_model_once" not in saved.read_text()             # the link itself is not kept
    out = capsys.readouterr().out
    assert "Enrolled with Acme on" in out and "hub_engine_1" not in out

    # The link works once.
    with pytest.raises(SystemExit) as e:
        main(["enroll", link])
    assert "works once" in str(e.value)

    # scan needs no --org and no link, and neither scan nor generate sends anything.
    assert main(["scan", work["exports"]]) == 0
    assert scanned()["organization"] == "Acme" and hub["posts"] == []
    assert "Next: opp-engine generate" in capsys.readouterr().out
    assert main(["generate"]) == 0
    assert model()["organization"] == "Acme" and hub["posts"] == []
    assert "opp-engine sync   (send it to Acme on" in capsys.readouterr().out

    assert main(["sync"]) == 0
    (path, ctype, body), = hub["posts"]
    assert path == "/api/privacy-context/models" and ctype == "application/yaml"
    assert yaml.safe_load(body) == model()
    assert hub["auth"][-1] == "Bearer hub_engine_1"
    assert "Synced acme.opp.yaml (1 source) to Acme on" in capsys.readouterr().out

    # The next sync says which draft it replaces.
    assert main(["scan", work["docs"]]) == 0 and main(["generate"]) == 0 and main(["sync"]) == 0
    assert len(yaml.safe_load(hub["posts"][-1][2])["sources"]) == 2
    assert hub["posts"][-1][0] == "/api/privacy-context/models?replaces=1"

    # A draft edited on the Hub is not overwritten unless asked.
    hub["edited"], hub["draft"] = True, 7
    with pytest.raises(SystemExit) as e:
        main(["sync"])
    assert "edited there" in str(e.value) and "opp-engine sync --force" in str(e.value)
    assert len(hub["posts"]) == 2
    assert main(["sync", "--force"]) == 0 and len(hub["posts"]) == 3

    capsys.readouterr()
    assert main(["enroll"]) == 0 and "Enrolled with Acme" in capsys.readouterr().out
    assert main(["unenroll"]) == 0
    assert hub["deleted"] == ["hub_engine_1"] and not saved.exists()
    with pytest.raises(SystemExit) as e:
        main(["sync"])
    assert "not enrolled" in str(e.value)


def test_a_revoked_machine_is_told_to_enroll_again(work, hub):
    assert main(["enroll", f"{hub['url']}/connect/hub_model_once"]) == 0
    assert main(["scan", work["exports"]]) == 0 and main(["generate"]) == 0
    hub["engines"].clear()
    with pytest.raises(SystemExit) as e:
        main(["sync"])
    assert "revoked" in str(e.value) and "Enroll again" in str(e.value)


def test_a_link_still_wins_over_the_enrollment(work, hub, monkeypatch):
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False, raising=False)
    assert main(["enroll", f"{hub['url']}/connect/hub_model_once"]) == 0
    assert main(["scan", work["exports"], "--hub", f"{hub['url']}/connect/hub_model_abc123"]) == 0
    assert hub["auth"][-1] == "Bearer hub_model_abc123" and len(hub["posts"]) == 1


# ---------------------------------------------------------------- versions of the model
def test_profiles_and_the_enforcement_export(work, capsys):
    from opp_engine import profiles
    assert main(["scan", work["db"], work["docs"], "--org", "Acme"]) == 0 and main(["generate"]) == 0
    full = model()
    full["concepts"] = [{"id": "org.coaching_notes", "label": "Coaching notes", "extends": "confidential.people",
                         "description": "Notes a coach writes.", "cues": ["coaching session"], "name_hints": ["session_notes"],
                         "status": "certified"}]
    full["terms"] = [{"term": "Project Falcon", "class": "confidential.product", "status": "certified"}]
    Path("acme.opp.yaml").write_text(yaml.safe_dump(full, sort_keys=False))
    capsys.readouterr()

    assert main(["profiles"]) == 0
    out = capsys.readouterr().out
    assert "can be served in 2 versions" in out and "no source, table or field names" in out
    assert main(["profiles", "--json"]) == 0
    rows = {r["profile"]: r for r in json.loads(capsys.readouterr().out)}
    assert rows["full"]["fields"] > 0 and rows["enforcement"]["fields"] == 0
    assert rows["full"]["classes_found"] == rows["enforcement"]["classes_found"] > 0

    assert main(["export", "-o", "acme.enforcement.opp.yaml"]) == 0
    small = model("acme.enforcement.opp.yaml")                                   # a valid model
    text = Path("acme.enforcement.opp.yaml").read_text()
    for s in full["sources"]:
        assert s["locator"] not in text
        for d in s["datasets"]:
            assert f"name: {d['name']}\n" not in text
    assert "evidence" not in text and "name_hints" not in text and "crm_db" not in text
    assert [s["id"] for s in small["sources"]] == ["summary"]
    # Vocabulary and rules are untouched, and the same classes are found.
    assert small["terms"] == full["terms"] and small.get("rules") == full.get("rules")
    assert small["concepts"][0]["cues"] == ["coaching session"]
    found = lambda d: {c["class"] for s in d["sources"] for x in s["datasets"]
                       for c in [c for f in x.get("fields", []) for c in f.get("classes", [])] + x.get("topics", [])}
    assert found(small) == found(full)
    # The same decision for content.
    said = lambda d: opp.Model(d).decide("personal.email", "external_ai")
    assert said(small) == said(full)
    assert profiles.enforcement_model(small) == small               # doing it twice changes nothing
    assert model() == full                                          # the model itself is not touched

    assert main(["export", "--profile", "full"]) == 0
    assert yaml.safe_load(capsys.readouterr().out) == full
    with pytest.raises(SystemExit):
        main(["export", "-o", "acme.opp.yaml"])
