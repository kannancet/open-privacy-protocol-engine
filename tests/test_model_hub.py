"""OPP Model from the Hub: download, verify, cache, and fall back to rules when it cannot."""
import hashlib
import http.server
import threading
from functools import partial

import pytest

from opp_engine import model_hub

FILES = {
    "model.onnx": b"onnx-bytes",
    "tokenizer.json": b"{}",
    "labels.json": b'{"id2label": {"0": "O"}}',
    "metrics.json": b'{"acceptance": {"size_le_60MB": {"pass": true}}}',
}


@pytest.fixture
def hub(tmp_path, monkeypatch):
    root = tmp_path / "hub" / "acme" / "opp-model" / "resolve" / "v9"
    root.mkdir(parents=True)
    for name, body in FILES.items():
        (root / name).write_bytes(body)
    sums = "".join(f"{hashlib.sha256(b).hexdigest()}  {n}\n" for n, b in FILES.items())
    (root / "SHA256SUMS").write_text(sums)
    handler = partial(http.server.SimpleHTTPRequestHandler, directory=str(tmp_path / "hub"))
    handler.log_message = lambda *a: None
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setenv("HF_ENDPOINT", f"http://127.0.0.1:{srv.server_address[1]}")
    monkeypatch.setenv("OPP_MODEL_HOME", str(tmp_path / "cache"))
    monkeypatch.delenv("OPP_MODEL", raising=False)
    monkeypatch.delenv("OPP_MODEL_REVISION", raising=False)
    yield root
    srv.shutdown()


def test_pull_verifies_and_caches(hub):
    d = model_hub.pull("v9", repo="acme/opp-model", log=None)
    assert (d / "model.onnx").read_bytes() == b"onnx-bytes"
    assert model_hub.installed("v9", repo="acme/opp-model") == d
    # Cached: a second pull does not download again (the Hub copy can go away).
    (hub / "model.onnx").unlink()
    assert model_hub.pull("v9", repo="acme/opp-model", log=None) == d


def test_a_changed_file_is_refused(hub):
    (hub / "model.onnx").write_bytes(b"tampered")
    with pytest.raises(RuntimeError, match="checksum"):
        model_hub.pull("v9", repo="acme/opp-model", log=None)
    assert model_hub.installed("v9", repo="acme/opp-model") is None


def test_the_pinned_release_uses_digests_shipped_with_the_engine(hub, monkeypatch):
    monkeypatch.setattr(model_hub, "REPO", "acme/opp-model")
    monkeypatch.setitem(model_hub.DIGESTS, "v9", {n: "0" * 64 for n in FILES})
    # The Hub's own SHA256SUMS match, but the engine's pinned digests do not.
    with pytest.raises(RuntimeError, match="checksum"):
        model_hub.pull("v9", repo="acme/opp-model", log=None)


def test_resolve_choices(hub, tmp_path, monkeypatch, capsys):
    assert model_hub.resolve("off") is None
    assert model_hub.resolve(str(tmp_path / "mine")) == tmp_path / "mine"
    assert model_hub.resolve(None, auto=False) is None
    # Auto, but the pinned release cannot be fetched: rules only, with a message.
    monkeypatch.setenv("HF_ENDPOINT", "http://127.0.0.1:9")
    assert model_hub.resolve(None, auto=True) is None
    assert "continuing with the rule detectors" in capsys.readouterr().err
    monkeypatch.setenv("OPP_MODEL", "off")
    assert model_hub.resolve(None, auto=True) is None
