"""opp-engine: scan your data into a privacy model, review it, and serve it to agents.

  opp-engine scan postgres://reader@db.internal/crm ./exports      # create the model, or add to it
  opp-engine sources                                               # what the model covers
  opp-engine remove exports                                        # take a source out again
  opp-engine enroll https://hub.example/connect/hub_model_...      # once: connect this machine to a Hub
  opp-engine sync                                                  # send the model to that Hub
  opp-engine profiles                                              # the versions of the model that can be served
  opp-engine export --profile enforcement -o acme.enforcement.opp.yaml
  opp-engine view                                                  # open the model in the browser: a tree you can edit
  opp-engine check acme.opp.yaml --dest external_ai "Email jane@acme.example about CE-123456"
  opp-engine explain acme.opp.yaml coachee_id
  opp-engine serve acme.opp.yaml --http 127.0.0.1:8765      # REST API
  opp-engine serve acme.opp.yaml --mcp                       # MCP over stdio
  opp-engine serve acme.opp.yaml --http 127.0.0.1:8765 --destinations acme.destinations.yaml \\
      --allow-purpose medical_analysis --decision-log decisions.jsonl

`generate` writes a whole model from the sources named in one go (for scripts and CI):
  opp-engine generate postgresql://reader@db/crm exports/ --name acme --org "Acme Ltd" -o acme.opp.yaml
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
        det.folder = Path(path)
    except ImportError as e:
        raise SystemExit(f"OPP Model needs onnxruntime, tokenizers and numpy ({e}); reinstall open-privacy-protocol-engine")
    print(f"using OPP Model ({path})", file=sys.stderr)
    return [RuleDetector(), det]


def _detector_note(dets):
    """What read the data, in words: 'rule detectors' or 'rule detectors + OPP Model v1'."""
    names = []
    for d in dets:
        folder = getattr(d, "folder", None)
        names.append(f"OPP Model {folder.name}" if folder is not None else
                     "rule detectors" if d.__class__.__name__ == "RuleDetector" else getattr(d, "name", "detector"))
    return " + ".join(names)


def _write_model(doc, path):
    path = Path(path)
    if path.name.endswith(".json"):
        path.write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    else:
        path.write_text(yaml.safe_dump(doc, sort_keys=False, allow_unicode=True, width=120), encoding="utf-8")


def _model_file(a):
    """The privacy model the command works on: --model, else the one in this folder."""
    from .scan import find_model
    path = Path(a.model) if a.model else find_model(".")
    if path is None or not path.exists():
        raise SystemExit("no privacy model here; run `opp-engine scan SOURCE` first, or name one with --model FILE")
    return path


def _labeller(doc):
    try:
        return opp.Model(doc).label
    except Exception:
        return str


def _preset(industry):
    if not industry:
        return None
    preset = opp.preset_for_naics(industry) if industry.isdigit() else opp.presets().get(industry)
    if preset is None:
        raise SystemExit(f"unknown industry {industry}; use a NAICS code or one of {sorted(opp.presets())}")
    return preset


def _read_source(arg, sample):
    """Connect to one source as typed; errors name the source without its credentials."""
    from urllib.parse import unquote, urlsplit
    from .connectors import SourceError, connect, plain_url, safe_locator
    from .scan import resolve_source
    loc = resolve_source(arg)
    shown = safe_locator(plain_url(loc))
    print(f"reading {shown} ...", file=sys.stderr)
    try:
        return connect(loc, sample=sample)
    except SourceError:
        raise
    except FileNotFoundError:
        raise SourceError(f"{shown}: no such file or folder") from None
    except Exception as ex:
        msg = str(ex).strip().splitlines()[0] if str(ex).strip() else ex.__class__.__name__
        secret = urlsplit(loc).password if "://" in loc else None
        for s in filter(None, (secret, unquote(secret) if secret else None)):
            msg = msg.replace(s, "***")
        raise SourceError(f"could not read {shown}: {msg}") from None


def _scan(a):
    from . import scan as sc
    from .generate import generate
    from .hygiene import clean_model
    from .report import report
    hub = sc.hub_target(a.hub) if a.hub else None       # a bad link stops the run before any reading
    path = Path(a.model) if a.model else sc.find_model(".")
    prev = opp.read(path) if path is not None and path.exists() else None
    asked = sc.hub_info(*hub) if hub and not prev and not (a.org and a.name) else {}
    enrolled = None if hub else sc.enrollment()
    org = (a.org or (prev or {}).get("organization") or asked.get("organization")
           or (enrolled or {}).get("organization"))
    if not org and sys.stdin.isatty():
        org = input("Organization name (whose privacy model is this?): ").strip()
    if not org:
        raise SystemExit('this is a new privacy model: say whose it is with --org "Your organization"')
    name = a.name or (prev or {}).get("name") or asked.get("name") or sc.slug(org)
    path = path if path is not None else Path(f"{sc.slug(name)}.opp.yaml")
    preset = _preset(a.industry)
    dets = _detectors(a, auto=True)
    sources = sc.settle_ids([_read_source(arg, a.sample) for arg in a.sources], prev)
    doc = generate(sources, name, org, detectors=dets, previous=prev)
    old_notes = (prev or {}).get("provenance", {}).get("notes", "")
    kept = [n for n in old_notes.split("; ") if n.startswith("industry preset: ")]
    notes = [f"industry preset: {preset['id']}"] if preset else kept[:1]
    doc["provenance"]["notes"] = "; ".join(notes + [f"detectors: {_detector_note(dets)}"])
    doc, removed = clean_model(sc.merge(prev, doc))
    errs = opp.validate(doc)
    if errs:
        raise SystemExit("the scanned model is invalid: " + "; ".join(errs))
    _write_model(doc, path)
    ids = [s.id for s in sources]
    print(f"Scanned {len(ids)} source{'s' if len(ids) != 1 else ''} with {_detector_note(dets)}.\n")
    print("\n".join(sc.describe(doc, only=set(ids), label=_labeller(doc))))
    total, todo = len(doc["sources"]), sc.to_review(doc)
    print(f"\n{'Updated' if prev else 'Wrote'} {path}: {total} source{'s' if total != 1 else ''} in the model, "
          f"{todo} proposed entr{'ies' if todo != 1 else 'y'} to review.")
    if a.report:
        Path(a.report).write_text(report(doc, removed=removed, preset=preset), encoding="utf-8")
        print(f"Wrote the review report {a.report}.")
    if hub:
        sc.hub_send(hub[0], hub[1], path)
        print(f"Sent to {hub[0]} as a draft. Review and deploy it on the Hub's Privacy context page.")
    elif enrolled:
        print(f"Next: opp-engine sync   (sends it to {_hub_name(enrolled)})")
    else:
        print(f"Next: opp-engine report {path}   (what to review)   |   opp-engine sources   |   opp-engine remove SOURCE")
    return 0


def _sources(a):
    from . import scan as sc
    path = _model_file(a)
    doc = opp.read(path)
    if a.json:
        print(json.dumps(sc.source_rows(doc), indent=2, ensure_ascii=False))
        return 0
    n = len(doc.get("sources", []))
    print(f"{path}: {doc.get('name')} ({doc.get('organization')}), {n} source{'s' if n != 1 else ''}\n")
    print("\n".join(sc.describe(doc, label=_labeller(doc))) if n else "  no sources yet; add one with `opp-engine scan SOURCE`")
    if n:
        print("\nRead one again with `opp-engine scan SOURCE`; take one out with `opp-engine remove ID`.")
    return 0


def _remove(a):
    from . import scan as sc
    path = _model_file(a)
    before = opp.read(path)
    doc, gone, unknown = sc.remove(before, a.sources)
    if unknown:
        have = ", ".join(s["id"] for s in before.get("sources", [])) or "none"
        raise SystemExit(f"not a source of {path}: {', '.join(unknown)}. Its sources are: {have}. Nothing was changed.")
    errs = opp.validate(doc)
    if errs:
        raise SystemExit("removing that would leave an invalid model: " + "; ".join(errs) + ". Nothing was changed.")
    _write_model(doc, path)
    dropped = len(before.get("identifiers", [])) - len(doc.get("identifiers", []))
    for s in gone:
        print(f"removed {s['id']}  ({s['type']}, {s['locator']})")
    if dropped:
        print(f"removed {dropped} identifier format{'s' if dropped != 1 else ''} only {'they' if len(gone) != 1 else 'it'} used")
    left = len(doc["sources"])
    print(f"Updated {path}: {left} source{'s' if left != 1 else ''} left. Concepts, terms and rules were not touched.")
    return 0


def _send(a):
    from . import scan as sc
    if not a.hub:
        raise SystemExit("give the link the Hub shows: opp-engine send https://hub.example/connect/hub_model_...")
    base, token = sc.hub_target(a.hub)
    path = _model_file(a)
    errs = opp.validate(opp.read(path))
    if errs:
        raise SystemExit(f"{path} is not a valid privacy model: " + "; ".join(errs))
    sc.hub_send(base, token, path)
    print(f"Sent {path} to {base} as a draft. Review and deploy it on the Hub's Privacy context page.")
    return 0


def _profiles(a):
    import yaml as _yaml
    from . import profiles as pf
    path = _model_file(a)
    doc = opp.read(path)
    rows = pf.describe(doc)
    if a.json:
        print(json.dumps(rows, indent=2, ensure_ascii=False))
        return 0
    print(f"{path}: {doc.get('name')} ({doc.get('organization')}) can be served in {len(rows)} versions\n")
    for r in rows:
        size = len(_yaml.safe_dump(pf.profile(doc, r["profile"]), sort_keys=False, allow_unicode=True).encode())
        print(f"  {r['profile']}  ({size / 1024:.0f} KB)")
        print(f"      {r['for']}")
        where = (f"{r['sources']} source{'s' if r['sources'] != 1 else ''}, {r['datasets']} tables and documents, "
                 f"{r['fields']} fields by name" if r["profile"] == "full" else "no source, table or field names")
        n = lambda k, one, many: f"{r[k]} {one if r[k] == 1 else many}"
        print(f"      holds: {where}; {n('classes_found', 'class', 'classes')} found, {n('concepts', 'concept', 'concepts')}, "
              f"{n('identifiers', 'identifier format', 'identifier formats')}, {n('terms', 'term', 'terms')}, the rules")
    named = [i["id"] for i in doc.get("identifiers", [])]
    if named:
        print(f"\nBoth versions carry your identifier formats by name ({', '.join(named[:4])}{', ...' if len(named) > 4 else ''}). "
              "A scan names them after the field they were found in.")
    print("\nWrite one with `opp-engine export --profile NAME -o FILE`. `opp-engine sync` sends the full model to the "
          "Hub, which sends machines the enforcement version.")
    return 0


def _export(a):
    from . import profiles as pf
    path = _model_file(a)
    doc = pf.profile(opp.read(path), a.profile)
    errs = opp.validate(doc)
    if errs:
        raise SystemExit(f"the {a.profile} version of {path} is not a valid privacy model: " + "; ".join(errs))
    if a.out in (None, "-"):
        sys.stdout.write(yaml.safe_dump(doc, sort_keys=False, allow_unicode=True, width=120))
        return 0
    if Path(a.out).resolve() == Path(path).resolve():
        raise SystemExit(f"{a.out} is the model itself; write the export to another file")
    _write_model(doc, a.out)
    print(f"Wrote the {a.profile} version of {path} to {a.out}.", file=sys.stderr)
    return 0


def _view(a):
    from . import view
    path = _model_file(a)
    opp.read(path)                         # not a model file: say so here, not in the browser
    return view.run(path, port=a.port, read_only=a.read_only, browser=not a.no_browser)


def _hub_name(doc):
    """'Acme on hub.example': whose Hub this machine is enrolled with."""
    from urllib.parse import urlsplit
    host = urlsplit(doc["hub"]).netloc
    return f"{doc['organization']} on {host}" if doc.get("organization") else host


def _enroll(a):
    from . import scan as sc
    if not a.link:
        doc = sc.enrollment()
        if not doc:
            raise SystemExit("give the link the Hub shows on its Privacy context page: "
                             "opp-engine enroll https://hub.example/connect/hub_model_...")
        print(f"Enrolled with {_hub_name(doc)} as {doc.get('name')} since {doc.get('enrolled_at')}.")
        print(f"Last sync: {doc.get('last_sync') or 'never'}.   Leave with `opp-engine unenroll`.")
        return 0
    doc = sc.enroll(a.link, name=a.name, version=__version__)
    print(f"Enrolled with {_hub_name(doc)} as {doc['name']}.")
    print("This machine can now send privacy model drafts to that Hub, and nothing else. An admin can revoke it there.")
    print("Next: opp-engine scan SOURCE   then   opp-engine sync")
    return 0


def _unenroll(a):
    from . import scan as sc
    doc, told = sc.unenroll()
    if not doc:
        print("This machine is not enrolled with a Hub.")
        return 0
    print(f"Left {_hub_name(doc)}." + ("" if told else " The Hub could not be told; an admin can remove this machine there."))
    return 0


def _sync(a):
    from . import scan as sc
    doc = sc.enrollment()
    if not doc:
        raise SystemExit("this machine is not enrolled with a Hub. Copy the enroll command from the Hub's "
                         "Privacy context page: opp-engine enroll https://hub.example/connect/hub_model_...")
    path = _model_file(a)
    model = opp.read(path)
    errs = opp.validate(model)
    if errs:
        raise SystemExit(f"{path} is not a valid privacy model: " + "; ".join(errs))
    print(f"Sending {path} to {_hub_name(doc)} ...", file=sys.stderr)
    sc.sync(path, force=a.force)
    n = len(model.get("sources", []))
    print(f"Synced {path} ({n} source{'s' if n != 1 else ''}) to {_hub_name(doc)} as a draft.")
    print(f"Review and deploy it: {doc['hub']}/privacy-context")
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(prog="opp-engine", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--version", action="version", version=f"opp-engine {__version__} (OPP {opp.SPEC_VERSION})")
    sub = ap.add_subparsers(dest="cmd", required=True)
    g = sub.add_parser("generate", help="write a whole privacy model from the sources named (for scripts; see scan)")
    g.add_argument("sources", nargs="+", help="SQLAlchemy URL, file, folder or http(s) URL")
    g.add_argument("--name", required=True)
    g.add_argument("--org", required=True, help="organization name")
    g.add_argument("-o", "--out", default=None, help="output .opp.yaml (default: <name>.opp.yaml)")
    g.add_argument("--merge", default=None, help="existing model: keep its certified entries, concepts, terms, rules")
    g.add_argument("--sample", type=int, default=200, help="rows sampled per table (kept in memory only)")
    g.add_argument("--report", default=None, help="also write a Markdown review report")
    g.add_argument("--industry", default=None, help="NAICS 2022 code or preset id (healthcare, finance, ...)")
    sn = sub.add_parser("scan", help="read sources into the privacy model here: creates it, or adds to it",
                        description="Read databases, files, folders and web pages into a privacy model. A model that "
                                    "already exists is added to: sources scanned before and not named again are kept.")
    sn.add_argument("sources", nargs="+", metavar="SOURCE",
                    help="a database URL (postgres://user@host/db), a file, a folder, an http(s) URL, or env:NAME "
                         "to take the URL from an environment variable")
    sn.add_argument("--org", default=None, help="organization name (asked for when the model is new)")
    sn.add_argument("--name", default=None, help="model name (default: from the organization)")
    sn.add_argument("--industry", default=None, help="NAICS 2022 code or preset id (healthcare, finance, ...)")
    sn.add_argument("--sample", type=int, default=200, help="rows sampled per table (kept in memory only)")
    sn.add_argument("--report", default=None, help="also write a Markdown review report")
    sn.add_argument("--hub", default=os.environ.get("OPP_HUB"), metavar="LINK",
                    help="send the model to a Hub when done: the link the Hub shows (or set OPP_HUB)")
    ls = sub.add_parser("sources", help="list the sources the privacy model covers")
    ls.add_argument("--json", action="store_true", help="print JSON")
    rm = sub.add_parser("remove", help="take sources out of the privacy model",
                        description="Remove sources by id or locator (see `opp-engine sources`). Concepts, terms "
                                    "and rules stay; identifier formats only those sources used go with them.")
    rm.add_argument("sources", nargs="+", metavar="SOURCE", help="a source id or its locator")
    sd = sub.add_parser("send", help="send the privacy model to a Hub as a draft")
    sd.add_argument("hub", nargs="?", default=os.environ.get("OPP_HUB"), metavar="LINK",
                    help="the link the Hub shows, https://hub.example/connect/hub_model_... (or set OPP_HUB)")
    en = sub.add_parser("enroll", help="connect this machine to a Hub, once, with the link the Hub shows",
                        description="Connect this machine to a Hub. The link works once; what is saved afterwards "
                                    "can only send privacy model drafts, and an admin can revoke it on the Hub. "
                                    "Without a link, shows the current enrollment.")
    en.add_argument("link", nargs="?", default=None, metavar="LINK",
                    help="the link on the Hub's Privacy context page, https://hub.example/connect/hub_model_...")
    en.add_argument("--name", default=None, help="what the Hub calls this machine (default: its hostname)")
    sub.add_parser("unenroll", help="disconnect this machine from its Hub")
    sy = sub.add_parser("sync", help="send the privacy model to the Hub this machine is enrolled with",
                        description="Send the privacy model here to the Hub as its draft. Nothing changes on "
                                    "machines until an admin deploys it there.")
    sy.add_argument("--force", action="store_true",
                    help="replace the Hub's draft even if someone edited it there since the last sync")
    pr = sub.add_parser("profiles", help="the versions of the privacy model that can be served, and what each holds")
    pr.add_argument("--json", action="store_true", help="print JSON")
    ex = sub.add_parser("export", help="write one version of the privacy model, e.g. the one safe to distribute",
                        description="Write a version of the privacy model. `enforcement` keeps what applying the rules "
                                    "needs (classes found, vocabulary, rules) and leaves out source, table and field "
                                    "names and evidence; it is a valid model with the same decisions for content.")
    ex.add_argument("--profile", default="enforcement", choices=["full", "enforcement"],
                    help="which version (default: enforcement)")
    ex.add_argument("-o", "--out", default=None, metavar="FILE", help="write to FILE (.yaml or .json); default: print")
    vw = sub.add_parser("view", help="open the privacy model in the browser: a tree you can search and edit",
                        description="Open the privacy model in the browser as a tree: the full model, the version "
                                    "machines get, and the YAML. Change values, certify what was proposed, add and "
                                    "remove entries; edits are checked against the OPP schema and saved to the file. "
                                    "Served on this machine only (127.0.0.1), until you press Ctrl+C.")
    vw.add_argument("--read-only", action="store_true", help="look, do not change")
    vw.add_argument("--port", type=int, default=0, metavar="N", help="the port to serve on (default: a free one)")
    vw.add_argument("--no-browser", action="store_true", help="print the address, do not open a browser")
    for p in (sn, ls, rm, sd, sy, pr, ex, vw):
        p.add_argument("-m", "--model", default=None, metavar="FILE",
                       help="the privacy model file (default: the .opp.yaml in this folder)")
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
    for p in (g, sn, c, e, s):
        p.add_argument("--opp-model", default=None, metavar="FOLDER|auto|off",
                       help="OPP Model: a release folder, auto (the Hugging Face release, cached) or off. "
                            "scan and generate use auto by default")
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
    if a.cmd in ("scan", "sources", "remove", "send", "enroll", "unenroll", "sync", "profiles", "export", "view"):
        from .connectors import SourceError
        try:
            return {"scan": _scan, "sources": _sources, "remove": _remove, "send": _send,
                    "enroll": _enroll, "unenroll": _unenroll, "sync": _sync,
                    "profiles": _profiles, "export": _export, "view": _view}[a.cmd](a)
        except SourceError as ex:
            raise SystemExit(str(ex))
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
