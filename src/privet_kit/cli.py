"""privet-kit: generate a privacy model from sources, review it, and serve it to agents.

  privet-kit generate postgresql://reader@db/crm exports/ https://intranet/handbook \\
      --name acme --org "Acme Ltd" -o acme.privet.yaml --report acme-review.md
  privet-kit check acme.privet.yaml --dest external_ai "Email jane@acme.example about CE-123456"
  privet-kit explain acme.privet.yaml coachee_id
  privet-kit serve acme.privet.yaml --http 127.0.0.1:8765      # REST API
  privet-kit serve acme.privet.yaml --mcp                       # MCP over stdio
"""
import argparse
import json
import os
import sys
from pathlib import Path

import yaml

import privet

from . import __version__


def _load(p):
    return privet.Model(p)


def _detectors(a):
    """Rules, plus Privet Sense when --sense or PRIVET_SENSE_MODEL points at a release folder."""
    from .detect import RuleDetector
    path = getattr(a, "sense", None) or os.environ.get("PRIVET_SENSE_MODEL")
    if not path:
        return [RuleDetector()]
    from .sense import SenseDetector
    return [RuleDetector(), SenseDetector(path)]


def main(argv=None):
    ap = argparse.ArgumentParser(prog="privet-kit", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--version", action="version", version=f"privet-kit {__version__} (Privet {privet.SPEC_VERSION})")
    sub = ap.add_subparsers(dest="cmd", required=True)
    g = sub.add_parser("generate", help="build a privacy model from databases, files, documents and web pages")
    g.add_argument("sources", nargs="+", help="SQLAlchemy URL, file, folder or http(s) URL")
    g.add_argument("--name", required=True)
    g.add_argument("--org", required=True, help="organization name")
    g.add_argument("-o", "--out", default=None, help="output .privet.yaml (default: <name>.privet.yaml)")
    g.add_argument("--merge", default=None, help="existing model: keep its certified entries, concepts, terms, rules")
    g.add_argument("--sample", type=int, default=200, help="rows sampled per table (kept in memory only)")
    g.add_argument("--report", default=None, help="also write a Markdown review report")
    g.add_argument("--industry", default=None, help="NAICS 2022 code or preset id (healthcare, finance, ...)")
    r = sub.add_parser("report", help="Markdown review report of a model")
    r.add_argument("model")
    c = sub.add_parser("check", help="check content before sharing it")
    c.add_argument("model")
    c.add_argument("content", help="text, JSON record(s), or - for stdin")
    c.add_argument("--dest", default="external_ai", choices=privet.DESTINATIONS)
    c.add_argument("--dataset", default=None)
    e = sub.add_parser("explain", help="what the model says about a field, identifier, term or class")
    e.add_argument("model")
    e.add_argument("query")
    s = sub.add_parser("serve", help="serve the query engine over HTTP or MCP")
    s.add_argument("model")
    s.add_argument("--http", default=None, metavar="HOST:PORT", help="REST API, e.g. 127.0.0.1:8765")
    s.add_argument("--mcp", nargs="?", const="stdio", choices=["stdio", "streamable-http", "sse"], default=None)
    s.add_argument("--token-env", default="PRIVET_TOKEN", help="env var holding a bearer token for the REST API")
    for p in (g, c, e, s):
        p.add_argument("--sense", default=None, help="Privet Sense release folder (model.onnx, tokenizer.json, labels.json)")
    a = ap.parse_args(argv)

    if a.cmd == "generate":
        from .connectors import connect
        from .generate import generate
        from .hygiene import clean_model
        from .report import report
        prev = privet.read(a.merge) if a.merge else None
        preset = None
        if a.industry:
            preset = (privet.preset_for_naics(a.industry) if a.industry.isdigit()
                      else privet.presets().get(a.industry))
            if preset is None:
                raise SystemExit(f"unknown industry {a.industry}; use a NAICS code or one of {sorted(privet.presets())}")
        sources = []
        for loc in a.sources:
            print(f"reading {loc.split('@')[-1] if '://' in loc else loc} ...", file=sys.stderr)
            sources.append(connect(loc, sample=a.sample))
        doc = generate(sources, a.name, a.org, detectors=_detectors(a), previous=prev)
        if preset:
            doc["provenance"]["notes"] = f"industry preset: {preset['id']}"
        doc, removed = clean_model(doc)
        errs = privet.validate(doc)
        if errs:
            raise SystemExit("generated model is invalid: " + "; ".join(errs))
        out = Path(a.out or f"{a.name}.privet.yaml")
        out.write_text(yaml.safe_dump(doc, sort_keys=False, allow_unicode=True, width=120))
        print(f"wrote {out}", file=sys.stderr)
        if a.report:
            Path(a.report).write_text(report(doc, removed=removed, preset=preset))
            print(f"wrote {a.report}", file=sys.stderr)
        return 0
    if a.cmd == "report":
        from .report import report
        sys.stdout.write(report(privet.read(a.model)))
        return 0
    from .engine import Engine
    eng = Engine(_load(a.model), detectors=_detectors(a))
    if a.cmd == "check":
        raw = sys.stdin.read() if a.content == "-" else a.content
        try:
            content = json.loads(raw) if raw.lstrip()[:1] in "[{" else raw
        except json.JSONDecodeError:
            content = raw
        res = eng.check(content, a.dest, a.dataset)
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
            build(eng).run(transport=a.mcp)
            return 0
        import uvicorn
        from .server import create_app
        host, _, port = a.http.rpartition(":")
        uvicorn.run(create_app(eng, os.environ.get(a.token_env)), host=host or "127.0.0.1", port=int(port))
        return 0


if __name__ == "__main__":
    sys.exit(main())
