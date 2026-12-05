"""Versions of a privacy model: the full one for review, and the enforcement one for distribution.

  opp-engine profiles                                  # the versions of the model here, and what each holds
  opp-engine export --profile enforcement -o out.yaml   # write the version that is safe to distribute

The full model says where an organisation keeps its private data: sources, tables, fields and the
evidence for each class. People need that to review it. Something that only applies the rules (a
laptop agent, a gateway) does not, and a copy on every endpoint is a map for whoever breaks into
one. The enforcement version keeps what enforcing needs and drops the rest; it is still a valid
OPP model and gives the same decisions for content.
"""
import copy

PROFILES = {
    "full": "Everything: sources, tables and fields, evidence, vocabulary and rules. For review; keep it "
            "with the people who review it.",
    "enforcement": "What applying the rules needs: classes found, vocabulary and rules. No source, table or "
                   "field names. For machines and gateways.",
}


def _found(doc):
    """class id -> [highest confidence, any copy certified], for field classes and for topics."""
    fields, topics = {}, {}

    def note(into, c):
        e = into.setdefault(c["class"], [0.0, False])
        e[0] = max(e[0], float(c.get("confidence") or 0.0))
        e[1] = e[1] or c.get("status") == "certified"

    for s in doc.get("sources", []):
        for d in s.get("datasets", []):
            for f in d.get("fields", []):
                for c in f.get("classes", []):
                    note(fields, c)
            for c in d.get("topics", []):
                note(topics, c)
    return fields, topics


def enforcement_model(doc):
    """The enforcement version of a model.

    The sources become one entry, `summary`, listing each class found once (certified if any copy
    was). Source ids, locators, dataset and field names, datatypes, evidence, descriptions, the
    field-name hints of concepts and classification settings, the reviewers' names and the
    overview (industry, frameworks, data types) are left out. Concepts, identifiers, terms, classification settings, rules and purposes stay as they
    are: text is matched against them. That includes their ids and labels, and a scan names an
    identifier after the field it was found in (`coachees_coachee_id`); rename it in the model if
    that says too much.
    """
    fields, topics = _found(doc)

    def entry(cid, e):
        return {"class": cid, "confidence": e[0], "status": "certified" if e[1] else "proposed"}

    out = copy.deepcopy({k: v for k, v in doc.items() if k not in ("sources", "description", "extensions", "industry", "frameworks", "data_types")})
    out_sources = []
    if fields or topics:
        dataset = {"name": "classes", "type": "table"}
        if fields:
            dataset["fields"] = [{"name": cid, "classes": [entry(cid, e)]} for cid, e in sorted(fields.items())]
        if topics:
            dataset["topics"] = [entry(cid, e) for cid, e in sorted(topics.items())]
        out_sources = [{"id": "summary", "type": "database", "locator": "summary", "datasets": [dataset]}]
    # Keep the usual key order: sources right after the catalog.
    ordered = {}
    for k, v in out.items():
        ordered[k] = v
        if k == "catalog":
            ordered["sources"] = out_sources
    ordered.setdefault("sources", out_sources)
    for key in ("concepts", "classifications"):
        for item in ordered.get(key, []):
            item.pop("name_hints", None)
    prov = ordered.get("provenance")
    if isinstance(prov, dict):
        prov.pop("reviewed_by", None)
        prov.pop("notes", None)
        if not prov:
            del ordered["provenance"]
    return ordered


def profile(doc, name):
    if name == "full":
        return doc
    if name == "enforcement":
        return enforcement_model(doc)
    raise ValueError(f"unknown profile {name}; use one of {', '.join(PROFILES)}")


def describe(doc):
    """One row per profile: what it holds, in counts."""
    rows = []
    fields, topics = _found(doc)
    for name in PROFILES:
        d = profile(doc, name)
        srcs = d.get("sources", [])
        rows.append({
            "profile": name,
            "for": PROFILES[name],
            "sources": len(srcs) if name == "full" else 0,
            "datasets": sum(len(s.get("datasets", [])) for s in srcs) if name == "full" else 0,
            "fields": sum(len(x.get("fields", [])) for s in srcs for x in s.get("datasets", [])) if name == "full" else 0,
            "classes_found": len(set(fields) | set(topics)),
            "concepts": len(d.get("concepts", [])),
            "identifiers": len(d.get("identifiers", [])),
            "terms": len(d.get("terms", [])),
        })
    return rows
