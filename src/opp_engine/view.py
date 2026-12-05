"""opp-engine view: open the privacy model in the browser, as a tree, and edit it there.

  opp-engine view                      # the model in this folder
  opp-engine view -m acme.opp.yaml     # a named one
  opp-engine view --read-only          # look, do not change

A small web server on this machine only (127.0.0.1) serves one page. The page shows the model as a
tree, in the versions that can be served (full, and the enforcement one machines get) and as YAML.
Edits are checked against the OPP schema and saved back to the file. Nothing is sent anywhere else:
the page loads nothing from the network.

The address printed carries a key after the `#`. Without it the server answers nothing about the
model, so another page open in the same browser cannot read or change it.
"""
import hmac
import json
import os
import secrets
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import yaml

import opp

from . import __version__
from . import overview as ov
from . import profiles as pf

MAX_BODY = 64 * 1024 * 1024
PAGE = Path(__file__).parent / "data" / "view.html"


def statuses():
    """The review states the schema allows, e.g. proposed and certified."""
    try:
        schema = json.loads((Path(opp.__file__).parent / "_data" / "schema" / "model.schema.json").read_text("utf-8"))
        return list(schema["$defs"]["Status"]["enum"])
    except Exception:
        return ["proposed", "certified"]


def to_yaml(doc):
    return yaml.safe_dump(doc, sort_keys=False, allow_unicode=True, width=120)


def write_model(doc, path):
    """Write the model next to itself first, then swap it in: a failed write leaves the file as it was."""
    path = Path(path)
    text = (json.dumps(doc, indent=2, ensure_ascii=False) + "\n") if path.name.endswith(".json") else to_yaml(doc)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        if path.exists():
            os.chmod(tmp, path.stat().st_mode & 0o777)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


class Problem(Exception):
    def __init__(self, status, message, **more):
        super().__init__(message)
        self.status, self.body = status, {"error": message, **more}


class Viewer:
    """The model file, and what the page may do with it."""

    def __init__(self, path, read_only=False):
        self.path = Path(path)
        self.read_only = read_only
        self.lock = threading.Lock()

    def version(self):
        st = self.path.stat()
        return f"{st.st_mtime_ns}-{st.st_size}"

    def checked(self, doc):
        """A document as the page needs it: both versions, the YAML, and what the schema says."""
        if not isinstance(doc, dict):
            raise Problem(422, "a privacy model is a mapping of keys, not a list or a single value")
        errors = [str(e) for e in opp.validate(ov.strip(doc))]   # the overview in the file is rewritten on save
        try:
            enforcement = pf.enforcement_model(doc)
        except Exception:                   # too broken to reduce; the errors above say why
            enforcement = None
        try:
            overview = ov.build(doc) if not errors else None
        except Exception:
            overview = None
        return {"doc": doc, "yaml": to_yaml(doc), "enforcement": enforcement, "overview": overview, "errors": errors}

    def read(self):
        try:
            out = self.checked(opp.read(self.path))
        except FileNotFoundError:
            raise Problem(404, f"{self.path} is gone")
        out.update(file=self.path.name, folder=str(self.path.parent.resolve()), version=self.version(),
                   read_only=self.read_only, statuses=statuses(), profiles=pf.PROFILES, engine=__version__)
        return out

    def parse(self, body):
        """The document a request carries: as JSON (`doc`) or as YAML text (`yaml`)."""
        if "yaml" in body:
            try:
                return yaml.safe_load(body["yaml"])
            except yaml.YAMLError as e:
                raise Problem(422, "this is not valid YAML", errors=[str(e)])
        if "doc" in body:
            return body["doc"]
        raise Problem(400, "send the model as doc or as yaml")

    def check(self, body):
        return self.checked(self.parse(body))

    def save(self, body):
        if self.read_only:
            raise Problem(403, "opened with --read-only; nothing was saved")
        out = self.checked(self.parse(body))
        if out["errors"]:
            raise Problem(422, "not a valid privacy model; nothing was saved", errors=out["errors"])
        with self.lock:
            if self.path.exists() and body.get("version") != self.version():
                raise Problem(409, f"{self.path.name} changed on disk since this page loaded it; reload the page, "
                                   "or save again to replace what is there", version=self.version())
            doc = out["doc"]
            if ov.has_overview(doc):        # the overview in the file follows the edit
                doc = ov.apply(doc)
            write_model(doc, self.path)
        return self.read()


def _handler(viewer, token, page):
    class Handler(BaseHTTPRequestHandler):
        server_version = "opp-engine"
        protocol_version = "HTTP/1.1"

        def log_message(self, *a):          # nothing about the model goes to the terminal
            pass

        def _send(self, status, body, ctype="application/json; charset=utf-8"):
            data = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy",
                             "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; "
                             "connect-src 'self'; img-src data:; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
            self.end_headers()
            self.wfile.write(data)

        def _local(self):
            """Only a browser that addressed this machine by its loopback name is answered."""
            host = (self.headers.get("Host") or "").rsplit(":", 1)[0].strip("[]").lower()
            return host in ("127.0.0.1", "localhost", "::1")

        def _allowed(self):
            got = self.headers.get("X-OPP-Key") or ""
            return hmac.compare_digest(got.encode(), token.encode())

        def _body(self):
            n = int(self.headers.get("Content-Length") or 0)
            if n > MAX_BODY:
                raise Problem(413, "that is too large for a privacy model")
            try:
                body = json.loads(self.rfile.read(n) or b"{}")
            except ValueError:
                raise Problem(400, "the request is not JSON")
            if not isinstance(body, dict):
                raise Problem(400, "the request is not a JSON object")
            return body

        def _run(self, method):
            path = self.path.split("?", 1)[0]
            try:
                if not self._local():
                    raise Problem(403, "this page answers on 127.0.0.1 only")
                if method == "GET" and path == "/":
                    return self._send(200, page, "text/html; charset=utf-8")
                if not path.startswith("/api/"):
                    raise Problem(404, "nothing here")
                if not self._allowed():
                    raise Problem(401, "open the address `opp-engine view` printed; it carries the key")
                if (method, path) == ("GET", "/api/model"):
                    return self._send(200, viewer.read())
                if (method, path) == ("POST", "/api/check"):
                    return self._send(200, viewer.check(self._body()))
                if (method, path) == ("PUT", "/api/model"):
                    return self._send(200, viewer.save(self._body()))
                raise Problem(404, "nothing here")
            except Problem as p:
                self._send(p.status, p.body)
            except Exception as e:           # keep serving; say what went wrong
                self._send(500, {"error": f"{e.__class__.__name__}: {e}"})

        def do_GET(self):
            self._run("GET")

        def do_POST(self):
            self._run("POST")

        def do_PUT(self):
            self._run("PUT")

    return Handler


def start(path, port=0, read_only=False):
    """Start the server for one model file. Returns (server, address to open)."""
    token = secrets.token_urlsafe(24)
    viewer = Viewer(path, read_only=read_only)
    server = ThreadingHTTPServer(("127.0.0.1", port), _handler(viewer, token, PAGE.read_bytes()))
    server.daemon_threads = True
    return server, f"http://127.0.0.1:{server.server_address[1]}/#{token}"


def run(path, port=0, read_only=False, browser=True, out=print):
    try:
        server, url = start(path, port=port, read_only=read_only)
    except OSError as e:
        raise SystemExit(f"could not open port {port} on 127.0.0.1 ({e.strerror or e}); try another with --port")
    out(f"Viewing {path}{' (read-only)' if read_only else ''}")
    out(f"  {url}")
    out("Only this machine can open it. Press Ctrl+C to stop.")
    if browser:
        import webbrowser
        try:
            if not webbrowser.open(url):
                out("No browser opened by itself; open the address above.")
        except Exception:
            out("No browser opened by itself; open the address above.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        out("\nStopped.")
    finally:
        server.server_close()
    return 0
