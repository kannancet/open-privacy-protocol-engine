"""Generate a OPP privacy model from sources.

For every column: evidence from its name (catalog name hints) and from its sampled values (value
detectors), combined into a confidence. For long text columns and documents: topic classes from cue
phrases, and value classes from detectors. ID-like columns get an identifier format inferred from
the shape of their values. Everything is marked `proposed`; certified entries of an existing model
are kept. No value is written anywhere: evidence holds counts and shares only."""
import datetime as dt
import re
from collections import Counter

import opp

from . import __version__
from .detect import RuleDetector, detect, value_shape
from .hygiene import is_null

# Detector type -> class, where a type could mean several classes.
TYPE_CLASS = {"ID_NUMBER": "personal.government_id", "SECRET": "credential.secret", "API_KEY": "credential.secret",
              "IP": "personal.online_identifier", "MAC": "personal.online_identifier"}
# Hints so generic that they only count when they are the whole column name.
GENERIC = {"name", "ip", "host", "hash", "pin", "token", "mail", "code", "date", "salt", "secret", "orientation",
           "condition", "gene", "geo", "lat", "lon", "lng", "handle", "login", "plan", "tel", "cell", "zip", "school",
           "organization", "organisation", "faith", "belief", "religion", "race", "iris", "picture", "photo"}
NOT_A_PERSON = {"product", "item", "company", "org", "organization", "organisation", "file", "table", "category",
               "city", "country", "state", "region", "brand", "bank", "model", "project", "team", "group", "role",
               "plan", "tier", "sku", "service", "app", "host", "domain", "street", "event", "campaign", "column",
               "field", "tag", "label", "status", "type", "display", "database", "schema", "store", "shop", "vendor",
               "supplier", "warehouse", "branch", "department", "course", "document", "template", "feature", "metric"}
PERSONISH = {"customer", "client", "patient", "employee", "member", "user", "student", "person", "contact", "coachee",
             "candidate", "applicant", "guest", "subscriber", "account", "staff", "driver", "passenger", "citizen",
             "resident", "tenant", "beneficiary", "insured", "policyholder", "donor", "volunteer", "lead"}
ID_WORDS = {"id", "no", "number", "num", "nr", "code", "ref", "reference", "key", "identifier"}
MIN_CONF = 0.5


def tokens(name):
    s = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", str(name))
    return [t for t in re.split(r"[^a-z0-9]+", s.lower()) if t]


def name_score(col_tokens, hint):
    h = tokens(hint)
    if not h or not col_tokens:
        return 0.0
    if col_tokens == h:
        return 0.9
    if hint in GENERIC:
        return 0.0
    n = len(h)
    for i in range(len(col_tokens) - n + 1):
        if col_tokens[i:i + n] == h:
            return 0.75
    return 0.9 if "".join(col_tokens) == "".join(h) else 0.0


def cue_regex(cue):
    return re.compile(r"(?<![\w])" + re.escape(cue.strip()).replace(r"\ ", r"\s+") + r"(?![\w])", re.IGNORECASE)


class Classifier:
    def __init__(self, catalog=None, detectors=None, custom=None):
        """custom: {class or concept id: {"name_hints": [...], "cues": [...]}} from a model's classifications and concepts."""
        self.custom = custom or {}
        self.catalog = catalog or opp.baseline()
        self.detectors = detectors if detectors is not None else [RuleDetector()]
        self.type_class = {}
        for cid, c in self.catalog.classes.items():
            for t in c.get("hints", {}).get("value_types", []):
                self.type_class.setdefault(t, cid)
        self.type_class.update(TYPE_CLASS)
        self.cues = {cid: [(q, cue_regex(q)) for q in c.get("hints", {}).get("cues", [])]
                     for cid, c in self.catalog.classes.items() if c["kind"] == "topic"}
        for cid, extra in self.custom.items():
            if extra.get("cues"):
                self.cues.setdefault(cid, []).extend((q, cue_regex(q)) for q in extra["cues"])
        # Detectors that also score topic classes (OPP Model).
        self.topic_detectors = [d for d in self.detectors if hasattr(d, "topics")]

    # ---------------------------------------------------------------- columns
    def column(self, col, table_name=""):
        """[(class, confidence, evidence)] for one column."""
        toks = tokens(col.name)
        found = {}
        hint_sets = [(cid, c.get("hints", {}).get("name_hints", [])) for cid, c in self.catalog.classes.items()]
        hint_sets += [(cid, x.get("name_hints", [])) for cid, x in self.custom.items()]
        for cid, names in hint_sets:
            best, hint = 0.0, None
            for h in names:
                sc = name_score(toks, h)
                if sc > best:
                    best, hint = sc, h
            if best and cid == "personal.name" and set(toks) & NOT_A_PERSON:
                best = 0.0
            if best:
                if cid in found and found[cid][0] >= best:
                    continue
                found[cid] = [best, [{"kind": "name", "detail": f"name hint '{hint}'"}]]
        vals = [str(v).strip() for v in col.samples if not is_null(v) and str(v).strip()][:500]
        if vals:
            hits = Counter()
            for v in vals:
                for t in {s.type for s in detect(v, self.detectors) if (s.end - s.start) >= 0.6 * len(v)}:
                    hits[t] += 1
            for t, n in hits.items():
                share = n / len(vals)
                cid = self.type_class.get(t)
                if not cid or share < 0.2:
                    continue
                score = share * (0.95 if len(vals) >= 5 else 0.6)
                ev = {"kind": "values", "detail": f"{t} detector", "share": round(share, 3), "sampled": len(vals)}
                if cid in found:
                    found[cid][0] = 1 - (1 - found[cid][0]) * (1 - score)
                    found[cid][1].append(ev)
                else:
                    found[cid] = [score, [ev]]
            if self.is_text(vals) or (self.topic_detectors and self.is_text(vals, min_avg=25)):
                for cid, conf, ev in self.topics("\n".join(vals), per_text=vals):
                    if cid not in found:
                        found[cid] = [conf, ev]
        return [(cid, round(min(conf, 0.99), 3), ev) for cid, (conf, ev) in found.items() if conf >= MIN_CONF]

    @staticmethod
    def is_text(vals, min_avg=40):
        return sum(len(v) for v in vals) / len(vals) >= min_avg and sum(" " in v for v in vals) >= 0.5 * len(vals)

    # ---------------------------------------------------------------- free text
    def topics(self, text, per_text=None, extra_cues=None):
        """Topic classes from cue phrases (and concepts' cues in extra_cues: {id: [cues]})."""
        cues = dict(self.cues)
        for cid, qs in (extra_cues or {}).items():
            cues[cid] = [(q, cue_regex(q)) for q in qs]
        out = []
        model = {}
        for d in self.topic_detectors:
            if per_text:
                vals = per_text[:50]
                hits = {}
                for t in vals:
                    for cid, p in d.topics(t):
                        hits[cid] = hits.get(cid, 0) + 1
                for cid, n in hits.items():
                    share = n / len(vals)
                    if share >= 0.1 and cid in self.catalog:
                        model[cid] = (min(0.95, 0.55 + 0.4 * share),
                                      {"kind": "detector", "detail": f"{d.name} topic", "share": round(share, 3), "sampled": len(vals)})
            else:
                for cid, p in d.topics(text):
                    if cid in self.catalog:
                        model[cid] = (round(p, 3), {"kind": "detector", "detail": f"{d.name} topic ({p:.2f})"})
        for cid, rxs in cues.items():
            hit = sorted({q for q, rx in rxs if rx.search(text)})
            if not hit:
                continue
            share = (sum(any(rx.search(t) for _, rx in rxs) for t in per_text) / len(per_text)) if per_text else None
            conf = min(0.9, 0.35 + 0.15 * len(hit) + (0.3 * share if share else 0))
            if conf < MIN_CONF:
                continue
            ev = {"kind": "detector", "detail": "cues: " + ", ".join(hit[:6])}
            if share is not None:
                ev.update(share=round(share, 3), sampled=len(per_text))
            if cid in model:
                conf = max(conf, model[cid][0]); ev = [ev, model.pop(cid)[1]]
            else:
                ev = [ev]
            out.append((cid, round(min(conf, 0.99), 3), ev))
        out += [(cid, round(c, 3), [ev]) for cid, (c, ev) in model.items() if c >= MIN_CONF]
        return out

    def document_classes(self, text, extra_cues=None):
        out = self.topics(text, extra_cues=extra_cues)
        counts = Counter(s.type for s in detect(text, self.detectors))
        for t, n in counts.items():
            cid = self.type_class.get(t)
            if cid:
                out.append((cid, round(min(0.95, 0.6 + 0.05 * n), 3),
                            [{"kind": "detector", "detail": f"{n} {t} value{'s' if n > 1 else ''} found"}]))
        return out

    # ---------------------------------------------------------------- identifier formats
    @staticmethod
    def identifier_shape(col, table_name, classes):
        vals = [str(v).strip() for v in col.samples if str(v).strip()]
        if len(vals) < 10 or not all(4 <= len(v) <= 32 for v in vals):
            return None
        toks = set(tokens(col.name)) | set(tokens(table_name))
        named_id = bool(set(tokens(col.name)) & ID_WORDS)
        personal = bool(toks & PERSONISH) or any(c[0] in ("personal.record_identifier", "personal.government_id")
                                                   for c in classes)
        if not (named_id and personal):
            return None
        shapes = Counter(value_shape(v) for v in vals)
        shape, n = shapes.most_common(1)[0]
        if n / len(vals) < 0.95 or "[0-9]" not in shape or not re.search(r"[A-Za-z]|[-/.]", shape.replace("[0-9]", "")):
            return None      # plain integers are surrogate keys, not a recognisable format
        return shape


def _classification(cid, conf, ev):
    return {"class": cid, "confidence": conf, "status": "proposed", "evidence": ev}


def _id(text):
    s = re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")
    return s if s and s[0].isalpha() else "x_" + s


def generate(sources, name, organization, catalog=None, detectors=None, previous=None):
    """A privacy-model document (dict) for connectors.Source objects. `previous` (a model document) keeps
    its certified entries, concepts, terms and rules."""
    prev = previous or {}
    custom = {}
    for st in prev.get("classifications", []):
        custom.setdefault(st["class"], {}).update({k: st[k] for k in ("name_hints", "cues") if st.get(k)})
    for c in prev.get("concepts", []):
        if c.get("name_hints"):
            custom.setdefault(c["id"], {})["name_hints"] = c["name_hints"]
    cl = Classifier(catalog, detectors, custom)
    concept_cues = {c["id"]: c.get("cues", []) + c.get("synonyms", []) for c in prev.get("concepts", [])}
    identifiers = {i["id"]: i for i in prev.get("identifiers", []) if i["status"] == "certified"}
    prev_fields = {(s["id"], d["name"], f["name"]): f for s in prev.get("sources", [])
                   for d in s["datasets"] for f in d.get("fields", [])}
    out_sources = []
    for src in sources:
        datasets = []
        for ds in src.datasets:
            if hasattr(ds, "columns"):
                fields = []
                for col in ds.columns:
                    found = cl.column(col, ds.name)
                    f = {"name": str(col.name)}
                    if col.datatype:
                        f["datatype"] = col.datatype
                    old = prev_fields.get((src.id, ds.name, f["name"]), {})
                    kept = [c for c in old.get("classes", []) if c["status"] == "certified"]
                    kept_ids = {c["class"] for c in kept}
                    f["classes"] = kept + [_classification(*x) for x in sorted(found, key=lambda x: -x[1]) if x[0] not in kept_ids]
                    shape = Classifier.identifier_shape(col, ds.name, found)
                    if old.get("identifier") in identifiers:
                        f["identifier"] = old["identifier"]
                    elif shape:
                        iid = _id(f"{ds.name.split('.')[-1]}_{col.name}")
                        ex = next((i for i in identifiers.values() if i["pattern"] == shape), None)
                        if ex:
                            iid = ex["id"]
                        else:
                            identifiers[iid] = {"id": iid, "label": f"{col.name} ({ds.name})",
                                                "class": "personal.record_identifier", "pattern": shape,
                                                "keywords": [t for t in tokens(col.name) if t not in ID_WORDS][:3],
                                                "status": "proposed"}
                        f["identifier"] = iid
                        if "personal.record_identifier" not in {c["class"] for c in f["classes"]}:
                            f["classes"].append(_classification("personal.record_identifier", 0.85, [
                                {"kind": "values", "detail": f"all sampled values share the format {shape}",
                                 "share": 1.0, "sampled": len(col.samples)}]))
                    for k in ("sensitivity", "handling", "ossie_field"):
                        if k in old:
                            f[k] = old[k]
                    if not f["classes"]:
                        del f["classes"]
                    fields.append(f)
                datasets.append({"name": ds.name, "type": ds.type, "fields": fields})
            else:
                found = cl.document_classes(ds.text, concept_cues)
                datasets.append({"name": ds.name, "type": ds.type,
                                 "topics": [_classification(*x) for x in sorted(found, key=lambda x: -x[1])]})
        out_sources.append({"id": src.id, "type": src.type, "locator": src.locator, "datasets": datasets})
    doc = {
        "opp": opp.SPEC_VERSION, "name": name, "organization": organization,
        "catalog": {"name": cl.catalog.name, "version": cl.catalog.version},
        "sources": out_sources,
    }
    for k in ("description", "classifications", "concepts", "terms", "rules", "extensions"):
        if prev.get(k):
            doc[k] = prev[k]
    if identifiers:
        doc["identifiers"] = list(identifiers.values())
    doc["provenance"] = {"generator": f"opp-engine {__version__}",
                         "generated_at": dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")}
    if prev.get("provenance", {}).get("reviewed_by"):
        doc["provenance"]["reviewed_by"] = prev["provenance"]["reviewed_by"]
    return doc
