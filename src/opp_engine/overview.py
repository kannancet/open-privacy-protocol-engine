"""The privacy model itself: what a scan found that matters, and what to do with it.

  opp-engine scan postgres://reader@db.internal/crm ./exports    # read sources into NAME.scan.yaml
  opp-engine generate                                           # write NAME.opp.yaml: the model
  opp-engine view                                               # review and edit it in the browser

A scan reads everything: every table, every column. Most of it is not private, and a model that
lists it all is a copy of the database schema. `generate` keeps the fields and documents where
private or confidential data was found, and puts on top what a reader, human or agent, needs first:

  - a description of the model in a few sentences,
  - the industry it belongs to,
  - the laws and standards that name the data found,
  - and for every kind of data found: how sensitive it is, how it is handled, where it may go,
    a risk score, where it was found, and the clauses that cover it.

That overview is computed out of the model and the catalog, so it is never the source of truth: it
is written into the file (as `description`, `industry`, `frameworks` and `data_types`, section 4.11
of the specification) to be read, and worked out again whenever the model changes.
"""
import copy
import datetime as dt
import json
import math
import re
import pathlib

import opp

VENDOR = "opp-engine"
DATA = pathlib.Path(__file__).parent / "data"
BASE_RISK = {"public": 0, "internal": 20, "confidential": 50, "restricted": 80}
GROUP_RISK = {"special": 10, "credential": 10, "national_id": 10, "financial": 5}
RISK_METHOD = ("0 to 100. Starts at the sensitivity (internal 20, confidential 50, restricted 80), adds 10 for special "
               "category data, credentials and national identifiers and 5 for financial data, and up to 10 for how "
               "many places hold it. Under 30 is low, under 60 medium, under 85 high, the rest critical.")
PERSONAL_GROUPS = ("personal", "financial", "special", "national_id")
ALL_PERSONAL = "applies to all personal data"
CLAUSE_NOTE = "Clause summaries are in plain words, not the legal text. Check the official text before relying on one."
OVERVIEW_KEYS = ("industry", "frameworks", "data_types")
CHOSEN = "chosen when the model was generated"
NAMED = "names data found in this model"
_GENERATED = re.compile(r"^(\d[\d,]* .* read|Nothing private or confidential was found)")


def clauses():
    doc = json.loads((DATA / "clauses.json").read_text(encoding="utf-8"))
    return {k: v for k, v in doc.items() if not k.startswith("_")}


# ---------------------------------------------------------------- the model, without what does not matter
def _plural(n, one, many):
    return f"{n:,} {one if n == 1 else many}"


def refine(scan, previous=None, generator=None):
    """The privacy model for a scan: the fields and documents where something private was found.

    `previous` is the model as it is now. A reviewer's work in it is kept: certified classes,
    field settings, identifier formats as they were renamed, concepts, terms, classification
    settings, purposes, rules, a description they wrote, and other vendors' extensions.
    """
    prev = previous or {}
    old_fields = {(s["id"], d["name"], f["name"]): f for s in prev.get("sources", [])
                  for d in s.get("datasets", []) for f in d.get("fields", [])}
    old_sets = {(s["id"], d["name"]): d for s in prev.get("sources", []) for d in s.get("datasets", [])}
    old_sources = {s["id"]: s for s in prev.get("sources", [])}
    old_ids = {i["id"]: i for i in prev.get("identifiers", [])}
    scan_ids = {i["id"]: i for i in scan.get("identifiers", [])}

    def classes(found, was):
        kept = [c for c in was if c.get("status") == "certified"]
        have = {c["class"] for c in kept}
        return kept + [c for c in found if c["class"] not in have]

    sources, used = [], []
    for s in scan.get("sources", []):
        datasets, read, fields_read, fields_kept = [], 0, 0, 0
        for d in s.get("datasets", []):
            read += 1
            was = old_sets.get((s["id"], d["name"]), {})
            out = {"name": d["name"], "type": d["type"]}
            for k in ("description", "sensitivity"):
                if k in was or k in d:
                    out[k] = was.get(k, d.get(k))
            fields = []
            for f in d.get("fields", []):
                fields_read += 1
                old = old_fields.get((s["id"], d["name"], f["name"]), {})
                g = {k: v for k, v in f.items() if k != "classes"}
                cl = classes(f.get("classes", []), old.get("classes", []))
                if cl:
                    g["classes"] = cl
                if old.get("identifier") in old_ids:          # a reviewer may have renamed it
                    g["identifier"] = old["identifier"]
                for k in ("sensitivity", "handling", "ossie_field"):
                    if k in old:
                        g[k] = old[k]
                if g.get("classes") or g.get("identifier"):
                    fields.append(g)
                    if g.get("identifier"):
                        used.append(g["identifier"])
            topics = classes(d.get("topics", []), was.get("topics", []))
            if fields:
                out["fields"] = fields
            if topics:
                out["topics"] = topics
            if fields or topics:
                datasets.append(out)
                fields_kept += len(fields)
        src = {k: v for k, v in s.items() if k not in ("datasets", "description")}
        mine = old_sources.get(s["id"], {}).get("description") or s.get("description")
        if mine and not _GENERATED.match(mine):
            src["description"] = mine
        elif datasets:
            src["description"] = (f"{_plural(read, 'table or document', 'tables and documents')} read, "
                                  f"{len(datasets):,} with private or confidential data"
                                  + (f" ({fields_kept:,} of {_plural(fields_read, 'field', 'fields')})." if fields_read else "."))
        else:
            src["description"] = (f"Nothing private or confidential was found in the "
                                  f"{_plural(read, 'table or document', 'tables and documents')} read.")
        src["datasets"] = datasets
        sources.append(src)

    doc = {"opp": scan["opp"], "name": prev.get("name") or scan["name"],
           "organization": prev.get("organization") or scan["organization"]}
    if prev.get("description") and not prev["description"].startswith("Privacy model of "):
        doc["description"] = prev["description"]
    for k in ("industry", "frameworks"):     # apply() reads the choices made before out of these
        if k in prev:
            doc[k] = copy.deepcopy(prev[k])
    doc["catalog"] = scan["catalog"]
    doc["sources"] = sources
    for k in ("classifications", "concepts"):
        if prev.get(k):
            doc[k] = copy.deepcopy(prev[k])
    ids = []
    for iid in dict.fromkeys(used + [i for i, x in old_ids.items() if x.get("status") == "certified"]):
        entry = old_ids.get(iid) or scan_ids.get(iid)
        if entry:
            ids.append(copy.deepcopy(entry))
    if ids:
        doc["identifiers"] = ids
    for k in ("terms", "purposes", "rules"):
        if prev.get(k):
            doc[k] = copy.deepcopy(prev[k])
    if prev.get("extensions"):               # 0.2.0a7 and a8 kept the overview in an extension; apply() reads it
        doc["extensions"] = copy.deepcopy(prev["extensions"])
    prov = {}
    if generator:
        prov["generator"] = generator
    prov["generated_at"] = dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    if prev.get("provenance", {}).get("reviewed_by"):
        prov["reviewed_by"] = prev["provenance"]["reviewed_by"]
    notes = scan.get("provenance", {}).get("notes") or prev.get("provenance", {}).get("notes")
    if notes:
        prov["notes"] = notes
    doc["provenance"] = prov
    return doc


# ---------------------------------------------------------------- what is in it, by kind of data
def _old_extension(doc):
    for e in (doc or {}).get("extensions", []):
        if e.get("vendor_name") == VENDOR:
            return e.get("data", {}).get("overview", {})
    return {}


def _choices(doc):
    """The industry and frameworks someone chose for this model earlier: (industry entry, [framework ids])."""
    doc = doc or {}
    old = _old_extension(doc)
    industry = doc.get("industry") or old.get("industry") or {}
    listed = doc.get("frameworks") or []
    chosen = [f["id"] for f in listed] if listed and all(f.get("basis") == CHOSEN for f in listed) else []
    return industry, chosen or old.get("frameworks_chosen") or []


def has_overview(doc):
    return any(k in (doc or {}) for k in OVERVIEW_KEYS) or bool(_old_extension(doc))


def strip(doc):
    """The model without its overview: what decides, and what the overview is worked out of."""
    out = {k: v for k, v in doc.items() if k not in OVERVIEW_KEYS}
    if "extensions" in out:
        out["extensions"] = [e for e in out["extensions"] if e.get("vendor_name") != VENDOR]
        if not out["extensions"]:
            del out["extensions"]
    return out


def _found(doc):
    """class id -> where it shows up: counts, sources, and whether everything is certified."""
    out = {}

    def note(cid, kind, source=None, status=None):
        e = out.setdefault(cid, {"fields": 0, "documents": 0, "identifiers": 0, "terms": 0, "concept": False,
                                 "sources": [], "proposed": 0, "certified": 0})
        if kind == "concept":
            e["concept"] = True
        else:
            e[kind] += 1
        if source and source not in e["sources"]:
            e["sources"].append(source)
        if status in ("proposed", "certified"):
            e[status] += 1

    for s in doc.get("sources", []):
        for d in s.get("datasets", []):
            for f in d.get("fields", []):
                for c in f.get("classes", []):
                    note(c["class"], "fields", s["id"], c.get("status"))
            for c in d.get("topics", []):
                note(c["class"], "documents", s["id"], c.get("status"))
    for i in doc.get("identifiers", []):
        note(i["class"], "identifiers", status=i.get("status"))
    for t in doc.get("terms", []):
        note(t["class"], "terms", status=t.get("status"))
    for c in doc.get("concepts", []):
        note(c["id"], "concept", status=c.get("status"))
    return out


def risk(sensitivity, group, places):
    score = BASE_RISK.get(sensitivity, 50) + GROUP_RISK.get(group, 0) + min(10, round(4 * math.log10(1 + places)))
    score = max(0, min(100, score))
    level = "low" if score < 30 else "medium" if score < 60 else "high" if score < 85 else "critical"
    return {"score": score, "level": level}


def guess_industry(found):
    """The industry preset whose own classes show up most, when the data makes that clear."""
    presets = opp.presets()
    share = {}
    for p in presets.values():
        for c in p.get("focus_classes", []):
            share[c] = share.get(c, 0) + 1
    scores = sorted(((sum(1 for c in p.get("focus_classes", []) if c in found and share[c] <= 3), pid)
                     for pid, p in presets.items() if pid != "generic"), reverse=True)
    if scores and scores[0][0] >= 3 and (len(scores) == 1 or scores[0][0] > scores[1][0]):
        return presets[scores[0][1]]
    return None


def industry_of(doc, industry=None):
    """{id, label, description, basis}. `industry` is a preset id or a NAICS code; without one, the
    choice made before is kept, then a guess is made out of the data found."""
    presets = opp.presets()
    before = _choices(doc)[0]
    naics = None
    if industry:
        if str(industry).isdigit():
            preset, naics = opp.preset_for_naics(industry), str(industry)
        else:
            preset = presets.get(industry)
        if preset is None:
            raise ValueError(f"unknown industry {industry}; use a NAICS code or one of {', '.join(sorted(presets))}")
        basis = "set when the model was generated"
    elif before.get("id") in presets and before.get("basis", "").startswith("set"):
        preset, naics, basis = presets[before["id"]], before.get("naics"), before["basis"]
    else:
        noted = re.search(r"industry preset: ([a-z_]+)", (doc.get("provenance") or {}).get("notes") or "")
        if noted and noted.group(1) in presets:
            preset, basis = presets[noted.group(1)], "set when the sources were scanned"
        else:
            preset = guess_industry(_found(doc))
            basis = "guessed from the data found; set it with --industry"
            if preset is None:
                preset, basis = presets["generic"], "not set; choose one with --industry"
    out = {"id": preset["id"], "label": preset["label"], "description": preset["description"], "basis": basis}
    if naics:
        out["naics"] = naics
    return out


def build(doc, industry=None, frameworks=None, catalog=None):
    """The overview of a model: industry, frameworks, and one entry per kind of data in it."""
    before_frameworks = _choices(doc)[1]
    plain = strip(doc)                       # an overview in the file may be out of date; it is never an input
    model = opp.Model(plain, catalog) if catalog else opp.Model(plain)
    cat = model.catalog
    refs = {r["id"]: r for r in cat.doc.get("references", [])}
    if frameworks is None and before_frameworks:
        frameworks = before_frameworks
    chosen = [f for f in (frameworks or []) if f]
    unknown = [f for f in chosen if f not in refs]
    if unknown:
        raise ValueError(f"unknown framework {', '.join(unknown)}; the catalog knows {', '.join(sorted(refs))}")
    text = clauses()
    general = [r for r in (cat.get("personal.name") or {}).get("refs", []) if r["source"] != "hipaa"] if "personal.name" in cat else []
    types, covered = [], {}
    for cid, e in _found(doc).items():
        if not model.known(cid):
            continue
        base = model.base_class(cid)
        sensitivity, handling = model.profile(cid)
        places = e["fields"] + e["documents"] + e["identifiers"] + e["terms"]
        by_source = {}
        own = list(base.get("refs", []))
        if base["group"] in PERSONAL_GROUPS:      # every kind of personal data is personal data
            cited = {r["source"] for r in own}
            own += [dict(r, note=ALL_PERSONAL) for r in general if r["source"] not in cited]
        for r in own:
            if chosen and r["source"] not in chosen:
                continue
            clause = {"clause": r["item"]}
            if r.get("note"):
                clause["note"] = r["note"]
            if text.get(f"{r['source']}|{r['item']}"):
                clause["summary"] = text[f"{r['source']}|{r['item']}"]
            by_source.setdefault(r["source"], []).append(clause)
        for src in by_source:
            covered[src] = covered.get(src, 0) + 1
        entry = {"class": cid, "label": model.label(cid), "group": "organization" if cid in model.concepts else base["group"],
                 "description": (model.concepts.get(cid) or base).get("description", ""),
                 "sensitivity": sensitivity, "handling": handling,
                 "destinations": {d: model.action(cid, d) for d in opp.DESTINATIONS},
                 "risk": risk(sensitivity, base["group"], places),
                 "found_in": {k: e[k] for k in ("fields", "documents", "identifiers", "terms") if e[k]},
                 "review": "certified" if e["certified"] and not e["proposed"] else "proposed" if e["proposed"] else "certified",
                 "frameworks": [{"id": src, "clauses": cl} for src, cl in by_source.items()]}
        if cid in model.concepts:
            entry["extends"] = model.concepts[cid]["extends"]
        if e["sources"]:
            entry["found_in"]["sources"] = e["sources"]
        if not entry["description"]:
            del entry["description"]
        types.append(entry)
    types.sort(key=lambda t: (-t["risk"]["score"], t["label"]))
    listing = list(refs)                     # the catalog lists the most widely used first
    order = chosen or sorted(covered, key=lambda s: (-covered[s], listing.index(s)))
    listed = []
    for src in order:
        ref = refs[src]
        row = {"id": src, "title": ref["title"]}
        if ref.get("url"):
            row["url"] = ref["url"]
        row["data_types"] = covered.get(src, 0)
        listed.append(row)
    levels = {}
    for t in types:
        levels[t["risk"]["level"]] = levels.get(t["risk"]["level"], 0) + 1
    out = {"industry": industry_of(doc, industry),
           "frameworks": listed,
           "frameworks_basis": ("chosen when the model was generated" if chosen else
                                "every law and standard in the catalog that names data found here; narrow it with --frameworks"),
           "risk": {"highest": types[0]["risk"] if types else {"score": 0, "level": "low"},
                    "by_level": {k: levels[k] for k in ("critical", "high", "medium", "low") if k in levels},
                    "method": RISK_METHOD},
           "data_types": types,
           "note": CLAUSE_NOTE}
    if chosen:
        out["frameworks_chosen"] = chosen
    out["description"] = describe(doc, out)
    return out


def describe(doc, ov):
    """The model in a few sentences."""
    srcs = doc.get("sources", [])
    sets = [d for s in srcs for d in s.get("datasets", [])]
    fields = sum(len(d.get("fields", [])) for d in sets)
    docs = sum(1 for d in sets if d.get("topics") and not d.get("fields"))
    types = ov["data_types"]
    kinds = ", ".join(sorted({s["type"] for s in srcs})) or "no"
    first = (f"Privacy model of {doc['organization']}: {_plural(len(types), 'kind', 'kinds')} of private or confidential "
             f"data, found in {_plural(len(srcs), 'source', 'sources')} ({kinds}).")
    if not types:
        return f"Privacy model of {doc['organization']}. No private or confidential data has been found yet."
    where = []
    if fields:
        where.append(f"{_plural(fields, 'field', 'fields')} in {_plural(sum(1 for d in sets if d.get('fields')), 'table', 'tables')}")
    if docs:
        where.append(_plural(docs, "document", "documents"))
    top = [t for t in types if t["risk"]["level"] in ("critical", "high")][:5] or types[:3]
    parts = [first]
    if where:
        parts.append(f"It covers {' and '.join(where)}; fields with nothing private are left out.")
    parts.append(f"Highest risk: {', '.join(t['label'] for t in top)}.")
    if ov["industry"]["id"] != "generic":
        parts.append(f"Industry: {ov['industry']['label']}.")
    if ov["frameworks"]:
        names = [f["id"].upper().replace("_", " ") for f in ov["frameworks"][:6]]
        more = len(ov["frameworks"]) - len(names)
        parts.append(f"Laws and standards that name this data: {', '.join(names)}" + (f", and {more} more." if more > 0 else "."))
    return " ".join(parts)


def short_title(title):
    """'HIPAA Privacy Rule' out of 'HIPAA Privacy Rule, de-identification safe harbor, 45 CFR ...'."""
    short = title.split(",")[0]
    if len(short) < 12:                      # 'Japan, Act on the Protection of Personal Information'
        return title
    head = short.split(" (")[0]
    return head if len(head) >= 12 else short


def apply(doc, industry=None, frameworks=None):
    """The model with its overview written in (specification 4.11): `description`, `industry`,
    `frameworks` and `data_types` on top. A description someone wrote themselves is kept."""
    ov = build(doc, industry=industry, frameworks=frameworks)
    plain = strip(doc)
    mine = plain.get("description")
    out = {k: plain[k] for k in ("opp", "name", "organization")}
    out["description"] = mine if mine and not mine.startswith("Privacy model of ") else ov["description"]
    out["industry"] = {k: ov["industry"][k] for k in ("id", "label", "naics", "description", "basis") if k in ov["industry"]}
    basis = CHOSEN if ov.get("frameworks_chosen") else NAMED
    out["frameworks"] = [dict(f, basis=basis) for f in ov["frameworks"]]
    out["data_types"] = ov["data_types"]
    for k, v in plain.items():
        if k not in out and k != "provenance":
            out[k] = v
    if "provenance" in plain:
        out["provenance"] = plain["provenance"]
    return out


def summary_lines(doc, label=str):
    """Plain-text lines for the terminal: what `generate` wrote."""
    ov = build(doc)
    lines = [f"  Industry: {ov['industry']['label']}  ({ov['industry']['basis']})"]
    fw = ov["frameworks"]
    if fw:
        shown = ", ".join(f["id"] for f in fw[:8])
        lines.append(f"  Frameworks: {shown}" + (f", and {len(fw) - 8} more" if len(fw) > 8 else ""))
    lines.append("")
    lines.append(f"  {'Data':<34} {'Risk':<14} {'Handling':<13} {'To external AI':<15} Found in")
    for t in ov["data_types"][:25]:
        f = t["found_in"]
        where = ", ".join(_plural(f[k], k[:-1], k) for k in ("fields", "documents", "identifiers", "terms") if f.get(k)) or "vocabulary"
        lines.append(f"  {t['label'][:33]:<34} {str(t['risk']['score']) + ' ' + t['risk']['level']:<14} {t['handling']:<13} "
                     f"{t['destinations'].get('external_ai', ''):<15} {where}")
    if len(ov["data_types"]) > 25:
        lines.append(f"  ... and {len(ov['data_types']) - 25} more")
    return lines
