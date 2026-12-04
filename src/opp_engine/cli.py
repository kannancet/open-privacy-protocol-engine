"""opp-engine: generate a privacy model from sources, review it, and serve it to agents.

  opp-engine generate postgresql://reader@db/crm exports/ https://intranet/handbook \\
      --name acme --org "Acme Ltd" -o acme.opp.yaml --report acme-review.md
  opp-engine check acme.opp.yaml --dest external_ai "Email jane@acme.example about CE-123456"
  opp-engine explain acme.opp.yaml coachee_id
  opp-engine serve acme.opp.yaml --http 127.0.0.1:8765      # REST API
  opp-engine serve acme.opp.yaml --mcp                       # MCP over stdio
  opp-engine serve acme.opp.yaml --http 127.0.0.1:8765 --destinations acme.destinations.yaml \\
      --allow-purpose medical_analysis --decision-log decisions.jsonl
"""
import argparse
import json
import os
import sys
from pathlib import Path

import yaml

import opp

from . import __version__


def _load(p):
    return opp.Model(p)


def _detectors(a, auto=False):
    """Rules, plus OPP Model.

    `generate` uses the model by default (auto): the pinned release from Hugging Face, downloaded
    on first use. Other commands use it when --opp-model or OPP_MODEL asks for it ("auto" for the
    Hugging Face release, or a release folder). --no-opp-model or OPP_MODEL=off turns it off.
    """
    from .detect import RuleDetector
    from .model_hub import resolve
    if getattr(a, "no_opp_model", False):
        return [RuleDetector()]
    path = resolve(getattr(a, "opp_model", None), auto=auto)
    if not path:
        return [RuleDetector()]
    try:
        from .model_detector import OppModelDetector
        det = OppModelDetector(path)
    except ImportError as e:
        raise SystemExit(f"OPP Model needs onnxruntime, tokenizers and numpy ({e}); reinstall open-privacy-protocol-engine")
    print(f"using OPP Model ({path})", file=sys.stderr)
    return [RuleDetector(), det]


def main(argv=None):
    ap = argparse.ArgumentParser(prog="opp-engine", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--version", action="version", version=f"opp-engine {__version__} (OPP {opp.SPEC_VERSION})")
    sub = ap.add_subparsers(dest="cmd", required=True)
    g = sub.add_parser("generate", help="build a privacy model from databases, files, documents and web pages")
    g.add_argument("sources", nargs="+", help="SQLAlchemy URL, file, folder or http(s) URL")
    g.add_argument("--name", required=True)
    g.add_argument("--org", required=True, help="organization name")
    g.add_argument("-o", "--out", default=None, help="output .opp.yaml (default: <name>.opp.yaml)")
    g.add_argument("--merge", default=None, help="existing model: keep its certified entries, concepts, terms, rules")
    g.add_argument("--sample", type=int, default=200, help="rows sampled per table (kept in memory only)")
    g.add_argument("--report", default=None, help="also write a Markdown review report")
    g.add_argument("--industry", default=None, help="NAICS 2022 code or preset id (healthcare, finance, ...)")
    r = sub.add_parser("report", help="Markdown review report of a model")
    r.add_argument("model")
    c = sub.add_parser("check", help="check content before sharing it")
    c.add_argument("model")
    c.add_argument("content", help="text, JSON record(s), or - for stdin")
    c.add_argument("--dest", default="external_ai", help="a category (internal, partner, external_ai, public) or a registry id")
    c.add_argument("--mode", default=None, help="the mode of a registry destination, e.g. confidential")
    c.add_argument("--purpose", default=None)
    c.add_argument("--dataset", default=None)
    e = sub.add_parser("explain", help="what the model says about a field, identifier, term or class")
    e.add_argument("model")
    e.add_argument("query")
    s = sub.add_parser("serve", help="serve the query engine over HTTP or MCP")
    s.add_argument("model")
    s.add_argument("--http", default=None, metavar="HOST:PORT", help="REST API, e.g. 127.0.0.1:8765")
    s.add_argument("--mcp", nargs="?", const="stdio", choices=["stdio", "streamable-http", "sse"], default=None)
    s.add_argument("--token-env", default="OPP_TOKEN", help="env var holding a bearer token for the REST API")
    s.add_argument("--insecure", action="store_true",
                   help="serve on a network address without authentication (HTTP without a token, or MCP over a network transport)")
    s.add_argument("--decision-log", default=None, help="append one JSON line per decision (no content or values)")
    for p in (c, s):
        p.add_argument("--destinations", default=None, help="destination registry (.destinations.yaml)")
        p.add_argument("--allow-purpose", action="append", default=[], metavar="PURPOSE",
                       help="a purpose callers of this engine are authorised for (repeatable)")
    for p in (g, c, e, s):
        p.add_argument("--opp-model", default=None, metavar="FOLDER|auto|off",
                       help="OPP Model: a release folder, auto (the Hugging Face release, cached) or off. "
                            "generate uses auto by default")
        p.add_argument("--no-opp-model", action="store_true", help="rule detectors only")
    m = sub.add_parser("model", help="OPP Model from Hugging Face: pull it ahead of time, or show what is installed")
    msub = m.add_subparsers(dest="model_cmd", required=True)
    mp = msub.add_parser("pull", help="download and verify the model into the cache")
    mp.add_argument("--revision", default=None, help="a release tag on Hugging Face (default: the pinned one)")
    mp.add_argument("--force", action="store_true", help="download again")
    mi = msub.add_parser("info", help="the model version, cache folder and acceptance results")
    mi.add_argument("--revision", default=None)
    a = ap.parse_args(argv)

    if a.cmd == "model":
        from . import model_hub
        if a.model_cmd == "pull":
            try:
                print(model_hub.pull(a.revision, force=a.force))
            except Exception as ex:
                raise SystemExit(f"could not download OPP Model: {ex}")
            return 0
        print(json.dumps(model_hub.info(a.revision), indent=2))
        return 0
    if a.cmd == "generate":
        from .connectors import connect
        from .generate import generate
        from .hygiene import clean_model
        from .report import report
        prev = opp.read(a.merge) if a.merge else None
        preset = None
        if a.industry:
            preset = (opp.preset_for_naics(a.industry) if a.industry.isdigit()
                      else opp.presets().get(a.industry))
            if preset is None:
                raise SystemExit(f"unknown industry {a.industry}; use a NAICS code or one of {sorted(opp.presets())}")
        sources = []
        for loc in a.sources:
            print(f"reading {loc.split('@')[-1] if '://' in loc else loc} ...", file=sys.stderr)
            sources.append(connect(loc, sample=a.sample))
        doc = generate(sources, a.name, a.org, detectors=_detectors(a, auto=True), previous=prev)
        if preset:
            doc["provenance"]["notes"] = f"industry preset: {preset['id']}"
        doc, removed = clean_model(doc)
        errs = opp.validate(doc)
        if errs:
            raise SystemExit("generated model is invalid: " + "; ".join(errs))
        out = Path(a.out or f"{a.name}.opp.yaml")
        out.write_text(yaml.safe_dump(doc, sort_keys=False, allow_unicode=True, width=120))
        print(f"wrote {out}", file=sys.stderr)
        if a.report:
            Path(a.report).write_text(report(doc, removed=removed, preset=preset))
            print(f"wrote {a.report}", file=sys.stderr)
        return 0
    if a.cmd == "report":
        from .report import report
        sys.stdout.write(report(opp.read(a.model)))
        return 0
    from .engine import Engine
    try:
        eng = Engine(_load(a.model), detectors=_detectors(a), destinations=getattr(a, "destinations", None),
                     purposes=getattr(a, "allow_purpose", ()), decision_log=getattr(a, "decision_log", None))
    except ValueError as e:
        raise SystemExit(str(e))
    if a.cmd == "check":
        raw = sys.stdin.read() if a.content == "-" else a.content
        try:
            content = json.loads(raw) if raw.lstrip()[:1] in "[{" else raw
        except json.JSONDecodeError:
            content = raw
        try:
            res = eng.check(content, a.dest, a.dataset, mode=a.mode, purpose=a.purpose, obligations_supported=True)
        except ValueError as e:
            raise SystemExit(str(e))
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 0 if res["verdict"] != "block" else 2
    if a.cmd == "explain":
        print(json.dumps(eng.explain(a.query), indent=2, ensure_ascii=False))
        return 0
    if a.cmd == "serve":
        if bool(a.http) == bool(a.mcp):
            raise SystemExit("give exactly one of --http HOST:PORT or --mcp")
        if a.mcp:
            from .mcp_server import build
            if a.mcp != "stdio" and not a.insecure:
                raise SystemExit(f"MCP over {a.mcp} has no caller authentication in this engine. Put it behind an "
                                 "authenticating proxy on a private network and pass --insecure, or use --mcp stdio.")
            build(eng).run(transport=a.mcp)
            return 0
        import uvicorn
        from .server import create_app
        host, _, port = a.http.rpartition(":")
        host, token = host or "127.0.0.1", os.environ.get(a.token_env)
        if not token and not a.insecure and host not in ("127.0.0.1", "localhost", "::1", "[::1]"):
            raise SystemExit(f"refusing to serve on {host} without a bearer token: set {a.token_env}, bind to "
                             "127.0.0.1, or pass --insecure")
        # No access log: request lines can carry values (GET /v1/explain?q=...).
        uvicorn.run(create_app(eng, token), host=host, port=int(port), access_log=False)
        return 0


if __name__ == "__main__":
    sys.exit(main())
