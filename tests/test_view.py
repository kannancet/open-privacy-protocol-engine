"""view: the privacy model in the browser, served on this machine only."""
import json
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest
import yaml

import opp
from opp_engine import view
from opp_engine.cli import main

sys.path.insert(0, str(Path(__file__).parent))
import sample_data  # noqa: E402


@pytest.fixture
def model_file(tmp_path, monkeypatch):
    data = sample_data.build(tmp_path / "data")
    here = tmp_path / "work"
    here.mkdir()
    monkeypatch.chdir(here)
    monkeypatch.setenv("OPP_MODEL", "off")
    monkeypatch.setenv("OPP_ENGINE_HOME", str(tmp_path / "config"))
    assert main(["scan", data["db"], "--org", "Acme"]) == 0 and main(["generate"]) == 0
    return here / "acme.opp.yaml"


class Page:
    """What the browser does: requests to the server, with or without the key."""

    def __init__(self, path, **kw):
        self.server, url = view.start(path, **kw)
        self.base, self.key = url.split("/#")
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def call(self, method, path, body=None, key=True, host=None):
        req = urllib.request.Request(self.base + path, method=method,
                                     data=None if body is None else json.dumps(body).encode())
        if key:
            req.add_header("X-OPP-Key", self.key if key is True else key)
        if host:
            req.add_header("Host", host)
        try:
            with urllib.request.urlopen(req) as r:
                raw, status, ctype = r.read(), r.status, r.headers["Content-Type"]
        except urllib.error.HTTPError as e:
            raw, status, ctype = e.read(), e.code, e.headers["Content-Type"]
        return status, (json.loads(raw) if "json" in ctype else raw.decode())

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def page(model_file):
    p = Page(model_file)
    yield p
    p.close()


def test_the_page_and_the_model(page, model_file):
    status, html = page.call("GET", "/", key=False)
    assert status == 200 and "<title>Privacy model</title>" in html
    assert "http://" not in html and "https://" not in html          # the page loads nothing from the network
    assert page.base.startswith("http://127.0.0.1:")

    status, got = page.call("GET", "/api/model")
    assert status == 200 and got["errors"] == [] and got["file"] == "acme.opp.yaml" and not got["read_only"]
    assert got["doc"] == yaml.safe_load(model_file.read_text())
    assert [s["id"] for s in got["enforcement"]["sources"]] == ["summary"]
    assert "proposed" in got["statuses"] and "certified" in got["statuses"]
    assert set(got["profiles"]) == {"full", "enforcement"}
    assert got["overview"]["data_types"] and got["overview"]["industry"]["id"]


def test_only_the_page_with_the_key_is_answered(page):
    assert page.call("GET", "/api/model", key=False)[0] == 401
    assert page.call("GET", "/api/model", key="wrong")[0] == 401
    assert page.call("PUT", "/api/model", {"doc": {}}, key=False)[0] == 401
    # A page elsewhere that points its own name at 127.0.0.1 is not answered, key or not.
    assert page.call("GET", "/api/model", host="evil.example")[0] == 403
    assert page.call("GET", "/", key=False, host="evil.example")[0] == 403
    assert page.call("GET", "/acme.opp.yaml")[0] == 404


def test_edits_are_checked_and_saved(page, model_file):
    _, got = page.call("GET", "/api/model")
    doc, before = got["doc"], model_file.read_text()

    # An edit the schema refuses is reported and never reaches the file.
    bad = json.loads(json.dumps(doc))
    bad["sources"][0]["datasets"][0]["fields"][0]["classes"] = [{"class": "personal.email", "confidence": 7, "status": "proposed"}]
    status, checked = page.call("POST", "/api/check", {"doc": bad})
    assert status == 200 and any("confidence" in e for e in checked["errors"])
    status, said = page.call("PUT", "/api/model", {"doc": bad, "version": got["version"]})
    assert status == 422 and said["errors"] and model_file.read_text() == before

    # Certify everything and rename the organization: saved, still a valid model.
    def certify(v):
        if isinstance(v, dict):
            if v.get("status") == "proposed":
                v["status"] = "certified"
            for x in v.values():
                certify(x)
        elif isinstance(v, list):
            for x in v:
                certify(x)
    certify(doc)
    doc["organization"] = "Acme Coaching"
    status, saved = page.call("PUT", "/api/model", {"doc": doc, "version": got["version"]})
    assert status == 200 and saved["version"] != got["version"]
    on_disk = yaml.safe_load(model_file.read_text())
    assert opp.validate(on_disk) == [] and "proposed" not in model_file.read_text()
    assert on_disk["sources"] == doc["sources"] and on_disk["organization"] == "Acme Coaching"
    assert on_disk["description"].startswith("Privacy model of Acme Coaching:"), "the overview in the file follows the edit"
    assert not list(model_file.parent.glob(".*.tmp"))

    # The YAML box: text in, the same checks.
    status, checked = page.call("POST", "/api/check", {"yaml": model_file.read_text().replace("Acme Coaching", "Acme Ltd")})
    assert status == 200 and checked["doc"]["organization"] == "Acme Ltd" and checked["errors"] == []
    assert page.call("POST", "/api/check", {"yaml": "a: [1, 2"})[0] == 422
    assert page.call("POST", "/api/check", {"yaml": "- just\n- a list\n"})[0] == 422

    # The file changed under the page: say so; saving again with the new version replaces it.
    status, said = page.call("PUT", "/api/model", {"doc": checked["doc"], "version": got["version"]})
    assert status == 409 and said["version"] == saved["version"]
    assert yaml.safe_load(model_file.read_text())["organization"] == "Acme Coaching"
    status, _ = page.call("PUT", "/api/model", {"doc": checked["doc"], "version": said["version"]})
    assert status == 200 and yaml.safe_load(model_file.read_text())["organization"] == "Acme Ltd"


def test_read_only_saves_nothing(model_file):
    p = Page(model_file, read_only=True)
    try:
        _, got = p.call("GET", "/api/model")
        before = model_file.read_text()
        got["doc"]["organization"] = "Someone else"
        assert got["read_only"]
        assert p.call("PUT", "/api/model", {"doc": got["doc"], "version": got["version"]})[0] == 403
        assert model_file.read_text() == before
    finally:
        p.close()


def test_view_runs_until_stopped(model_file, monkeypatch, capsys):
    served = {}

    def stop_at_once(self):
        served["address"] = self.server_address
        raise KeyboardInterrupt

    monkeypatch.setattr(view.ThreadingHTTPServer, "serve_forever", stop_at_once)
    assert main(["view", "--no-browser"]) == 0
    out = capsys.readouterr().out
    assert served["address"][0] == "127.0.0.1"
    assert f"http://127.0.0.1:{served['address'][1]}/#" in out and "Viewing acme.opp.yaml" in out and "Stopped." in out


def test_view_needs_a_model(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    with pytest.raises(SystemExit) as e:
        main(["view", "--no-browser"])
    assert "no privacy model here" in str(e.value)
