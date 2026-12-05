"""Query engine: "I am about to send this to that destination. Is it safe, and what in it is confidential?"

It applies a privacy model (opp spec section 5) to text or records and returns a verdict, every
finding with its class, sensitivity, action and reason, and a version of the content that is safe to
send (None when the verdict is block or review). Findings carry offsets or field names, never the
values themselves.

Since OPP 0.2 the destination can be an entry of a destination registry, reached through a named mode
(plaintext, tee, fhe, mpc, local), and the request can carry a purpose. The engine resolves both itself:
a caller cannot describe a mode or grant itself a purpose. Every answer carries a decision (spec 5.3)."""
import datetime
import hashlib
import json
import re
import uuid
from collections import defaultdict

import opp

from .detect import RuleDetector, detect
from .generate import Classifier, cue_regex


STAGES = ("input", "output", "tool_call")


def digest(obj):
    """sha256 of a JSON-serializable object in a canonical form."""
    raw = json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str)
    return "sha256:" + hashlib.sha256(raw.encode("utf-8")).hexdigest()


class Engine:
    def __init__(self, model, detectors=None, destinations=None, purposes=(), decision_ttl=300, decision_log=None):
        """`destinations`: a destination registry (opp.Destinations, a path or a dict). `purposes`: the purposes
        callers of this engine are authorised for. `decision_log`: a file that gets one line per decision."""
        self.model = model if isinstance(model, opp.Model) else opp.Model(model)
        self.registry = (destinations if isinstance(destinations, opp.Destinations) or destinations is None
                         else opp.Destinations(destinations))
        unknown = sorted(set(purposes) - set(self.model.purposes))
        if unknown:
            raise ValueError(f"purposes not declared in the privacy model: {unknown}")
        self.authorised = set(purposes)
        self.decision_ttl, self.decision_log = decision_ttl, decision_log
        self.model_digest = digest(self.model.doc)
        self.registry_digest = digest(self.registry.doc) if self.registry else None
        custom = {st["class"]: {k: st[k] for k in ("name_hints", "cues") if st.get(k)}
                  for st in self.model.doc.get("classifications", [])}
        self.cl = Classifier(self.model.catalog, detectors if detectors is not None else [RuleDetector()], custom)
        m = self.model
        self.concept_cues = {cid: [(q, cue_regex(q)) for q in c.get("cues", []) + c.get("synonyms", [])]
                             for cid, c in m.concepts.items()}
        self.terms = [(t, cue_regex(t["term"])) for t in m.doc.get("terms", [])]
        self.fields = defaultdict(list)          # lowercase field name -> [(dataset name, field)]
        for _, d, f in m.fields():
            self.fields[f["name"].lower()].append((d["name"], f))
            self.fields[f["name"].split(".")[-1].lower()].append((d["name"], f))

    # ---------------------------------------------------------------- public API
    def resolve(self, destination, mode=None):
        """(category, registry entry or None, mode) for a category or a registry id. Raises ValueError."""
        if self.registry:
            return self.registry.resolve(destination, mode)
        if destination not in opp.DESTINATIONS:
            raise ValueError(f"destination must be one of {opp.DESTINATIONS} (no destination registry is loaded)")
        if mode not in (None, "plaintext"):
            raise ValueError(f"mode '{mode}' needs a destination registry")
        return destination, None, opp.PLAINTEXT_MODE

    def check(self, content, destination="external_ai", dataset=None, mode=None, purpose=None, stage="input",
              obligations_supported=False, today=None):
        category, entry, mode_d = self.resolve(destination, mode)
        if purpose is not None and purpose not in self.model.purposes:
            raise ValueError(f"unknown purpose {purpose}; the privacy model declares {sorted(self.model.purposes)}")
        if stage not in STAGES:
            raise ValueError(f"stage must be one of {STAGES}")
        now = datetime.datetime.now(datetime.timezone.utc)
        today = today or now.date().isoformat()
        granted = purpose if purpose in self.authorised else None      # a stated purpose is not an authorisation
        q = {"category": category, "mode": mode_d, "purpose": granted, "today": today, "obligations": [], "rules": []}
        if isinstance(content, str):
            findings, safe = self._text(content, q)
        elif isinstance(content, dict):
            findings, safe = self._records([content], q, dataset)
            safe = safe[0] if safe else safe
        elif isinstance(content, list) and all(isinstance(r, dict) for r in content):
            findings, safe = self._records(content, q, dataset)
        else:
            raise ValueError("content must be text, a record (object) or a list of records")
        verdict = opp.strictest_action([f["action"] for f in findings])
        obligations = [o for o in opp.OBLIGATIONS if o in q["obligations"]]
        held = bool(obligations) and not obligations_supported and verdict not in ("review", "block")
        if held:                          # spec 5.3: never hand a conditional allow to a caller that ignores conditions
            verdict = "review"
        where = entry["id"] if entry else category
        summary = self._summary(verdict, findings, where)
        if held:
            summary = (f"Allowed to {where} only with obligations ({', '.join(obligations)}); this caller did not "
                       "declare that it handles obligations, so a person must review.")
        dest = {"category": category, "mechanism": mode_d["mechanism"],
                "assurance": opp.effective_assurance(mode_d, today)}
        if entry:
            dest.update(id=entry["id"], mode=mode_d["id"])
        decision = {
            "id": str(uuid.uuid4()), "opp": opp.SPEC_VERSION,
            "at": now.isoformat(timespec="seconds"),
            "expires": (now + datetime.timedelta(seconds=self.decision_ttl)).isoformat(timespec="seconds"),
            "stage": stage, "destination": dest,
            "model": {"name": self.model.doc["name"], "digest": self.model_digest},
            "content_digest": digest(content),
            "rules": sorted(set(q["rules"])), "obligations": obligations,
            "evidence": [e["ref"] for e in mode_d.get("evidence", []) if e.get("expires", "9999-12-31") >= today],
            "detectors": [self._describe(d) for d in self.cl.detectors],
        }
        if purpose is not None:
            decision["purpose"] = {"id": purpose, "status": "authorised" if granted else "asserted"}
        if self.registry:
            decision["registry"] = {"name": self.registry.name, "digest": self.registry_digest}
        self._log(decision, verdict, findings)
        return {
            "verdict": verdict,
            "destination": category,
            "summary": summary,
            "findings": findings,
            "safe_content": None if verdict in ("block", "review") else safe,
            "model": self.model.doc["name"],
            "decision": decision,
        }

    @staticmethod
    def _describe(detector):
        """What a detector is and what it covers, for the decision. A detector may implement describe()."""
        d = detector.describe() if hasattr(detector, "describe") else {}
        return {"id": getattr(detector, "name", type(detector).__name__), **d}

    def _log(self, decision, verdict, findings):
        """One line per decision: metadata and counts only, never content, values or offsets."""
        if not self.decision_log:
            return
        counts = defaultdict(int)
        for f in findings:
            counts[f"{f['class']}:{f['action']}"] += 1
        line = json.dumps({**decision, "verdict": verdict, "findings": dict(sorted(counts.items()))}, ensure_ascii=False)
        with open(self.decision_log, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")

    def explain(self, query):
        """What the model says about a class, concept, field, identifier or term."""
        q = query.strip().lower()
        m, out = self.model, []

        def entry(kind, cid, **kw):
            s, h = m.profile(cid)
            return {"kind": kind, "class": cid, "label": m.label(cid), "sensitivity": s, "handling": h,
                    "actions": {d: m.action(cid, d) for d in opp.DESTINATIONS}, **kw}
        for cid, c in list(m.catalog.classes.items()) + list(m.concepts.items()):
            if q in cid.lower() or q in c["label"].lower() or q in c.get("description", "").lower():
                out.append(entry("concept" if cid in m.concepts else "class", cid, description=c["description"]))
        for s, d, f in m.fields():
            path = f"{d['name']}.{f['name']}"
            if q == f["name"].lower() or q in path.lower():
                for c in f.get("classes", []) or [{"class": None}]:
                    if c["class"]:
                        out.append(entry("field", c["class"], source=s["id"], field=path, status=c["status"],
                                         confidence=c["confidence"]))
                    else:
                        out.append({"kind": "field", "source": s["id"], "field": path, "class": None,
                                    "sensitivity": "public", "note": "no private data recorded for this field"})
        for i in m.doc.get("identifiers", []):
            if q in i["id"].lower() or q in i["label"].lower() or m.patterns[i["id"]].fullmatch(query.strip()):
                out.append(entry("identifier", i["class"], identifier=i["id"], label_of_identifier=i["label"], pattern=i["pattern"]))
        for t in m.doc.get("terms", []):
            if q == t["term"].lower():
                out.append(entry("term", t["class"], term=t["term"]))
        return {"query": query, "matches": out[:50]}

    def overview(self):
        """What kinds of private data this organization holds and what to do with each: sensitivity,
        handling, the action per destination, a risk score, and the laws and clauses that cover it."""
        from . import overview as ov
        return ov.build(self.model.doc)

    def classes(self, group=None):
        cat = self.model.catalog
        rows = [{"class": cid, "label": c["label"], "group": c["group"], "kind": c["kind"],
                 "sensitivity": c["sensitivity"], "handling": c["handling"],
                 "refs": [f"{r['source']} {r['item']}" for r in c.get("refs", [])]}
                for cid, c in cat.classes.items() if group in (None, c["group"])]
        rows += [{"class": cid, "label": c["label"], "group": "organization", "kind": "concept", "extends": c["extends"],
                  "sensitivity": self.model.profile(cid)[0], "handling": self.model.profile(cid)[1]}
                 for cid, c in self.model.concepts.items() if group in (None, "organization")]
        return rows

    # ---------------------------------------------------------------- internals
    def _finding(self, cid, q, source, reason, sensitivity=None, handling=None, **where):
        """One finding. `sensitivity` and `handling` are the entry's own overrides (spec section 5, step 2)."""
        s, _ = self.model.profile(cid)
        names = [where["dataset"]] if where.get("dataset") else []
        d = self.model.decide(cid, q["category"], mode=q["mode"], purpose=q["purpose"], sensitivity=sensitivity,
                              handling=handling, target_names=names, today=q["today"])
        q["rules"].append(d["rule"])
        q["obligations"] += d["obligations"]
        out = {"class": cid, "label": self.model.label(cid), "sensitivity": sensitivity or s, "action": d["action"],
               "rule": d["rule"], "source": source, "reason": reason, **where}
        if d["unmet"]:
            out["unmet"] = True
        return out

    def _text_findings(self, text, destination):
        m, out = self.model, []
        for sp in detect(text, self.cl.detectors):
            cid = self.cl.type_class.get(sp.type)
            if cid:
                out.append(self._finding(cid, destination, sp.detector, f"{sp.type} value", start=sp.start, end=sp.end))
        taken = [(f["start"], f["end"]) for f in out]
        for i in m.doc.get("identifiers", []):
            rx = re.compile(r"(?<![\w-])(?:" + i["pattern"] + r")(?![\w-])")
            for mt in rx.finditer(text):
                if not any(a < mt.end() and mt.start() < b for a, b in taken):
                    out.append(self._finding(i["class"], destination, "identifier", f"matches {i['label']}",
                                             start=mt.start(), end=mt.end()))
        for t, rx in self.terms:
            for mt in rx.finditer(text):
                out.append(self._finding(t["class"], destination, "term", f"names '{t['term']}'", start=mt.start(), end=mt.end()))
        for cid, conf, ev in self.cl.topics(text):
            out.append(self._finding(cid, destination, "topic", ev[0]["detail"]))
        found = {f["class"] for f in out}
        for d in self.cl.detectors:                 # a detector that is unsure asks for a person, it does not stay silent
            for cid, p in (d.uncertain(text) if hasattr(d, "uncertain") else []):
                if cid in found or not self.model.known(cid):
                    continue
                f = self._finding(cid, destination, d.name, f"{d.name} is unsure ({p:.2f})")
                if f["action"] != "allow":
                    f["action"] = "review"
                    out.append(f)
        opp_model = next((d for d in self.cl.detectors if hasattr(d, "concept_probability")), None)
        for cid, rxs in self.concept_cues.items():
            hit = sorted({q for q, rx in rxs if rx.search(text)})
            c = self.model.concepts[cid]
            p = opp_model.concept_probability(text, c["label"], c["description"]) if opp_model else None
            if hit:
                out.append(self._finding(cid, destination, "concept", "cues: " + ", ".join(hit[:6])))
            elif p is not None and p >= 0.5:
                out.append(self._finding(cid, destination, "concept", f"{opp_model.name} meaning match ({p:.2f})"))
        return out

    def _text(self, text, destination):
        findings = self._text_findings(text, destination)
        return findings, self._mask(text, [f for f in findings if "start" in f])

    def _mask(self, text, spans):
        counters, seen, out, last = defaultdict(int), {}, [], 0
        for f in sorted(spans, key=lambda f: f["start"]):
            if f["start"] < last:
                continue
            out.append(text[last:f["start"]])
            out.append(self._replacement(text[f["start"]:f["end"]], f, counters, seen))
            last = f["end"]
        out.append(text[last:])
        return "".join(out)

    @staticmethod
    def _replacement(value, f, counters, seen):
        tag = f["class"].split(".")[-1].upper()
        a = f["action"]
        if a == "pseudonymize":
            if (f["class"], value) not in seen:
                counters[tag] += 1
                seen[(f["class"], value)] = f"<{tag}_{counters[tag]}>"
            return seen[(f["class"], value)]
        if a == "generalize":
            year = re.search(r"\b(1[89]\d\d|20\d\d)\b", value)
            return year.group(1) if year and f["class"] == "personal.date_of_birth" else f"[{tag}]"
        if a in ("redact", "block", "review"):
            return f"[REDACTED {tag}]"
        return value

    def _records(self, rows, destination, dataset):
        findings, safe = [], []
        counters, seen = defaultdict(int), {}
        for n, row in enumerate(rows):
            out = {}
            for k, v in row.items():
                matches = [(d, f) for d, f in self.fields.get(str(k).lower(), []) if dataset in (None, d)]
                field_f = []
                for d, f in matches[:1]:
                    for c in f.get("classes", []):
                        field_f.append(self._finding(c["class"], destination, "field", f"field {d}.{f['name']}",
                                                     sensitivity=f.get("sensitivity"), handling=f.get("handling"),
                                                     row=n, field=k, dataset=d))
                if isinstance(v, str):
                    inner = self._text_findings(v, destination)
                    for x in inner:
                        x.update(row=n, field=k)
                    v2 = self._mask(v, [x for x in inner if "start" in x])
                    findings += inner
                else:
                    v2 = v
                if field_f:
                    worst = max(field_f, key=lambda x: opp.ACTION_ORDER.index(x["action"]))
                    if worst["action"] != "allow" and v is not None:
                        v2 = self._replacement(str(v), worst, counters, seen)
                    findings += field_f
                out[k] = v2
            safe.append(out)
        return findings, safe

    def _summary(self, verdict, findings, destination):
        if not findings:
            return f"Nothing private found; allowed to {destination}."
        labels = sorted({f["label"] for f in findings if f["action"] != "allow"}) or sorted({f["label"] for f in findings})
        what = ", ".join(labels[:5]) + (f" and {len(labels) - 5} more" if len(labels) > 5 else "")
        return {"allow": f"Allowed to {destination}; contains {what}, permitted for this destination.",
                "block": f"Do not send to {destination}: contains {what}.",
                "review": f"A person must review before sending to {destination}: contains {what}.",
                }.get(verdict, f"Send to {destination} only as safe_content ({verdict}): contains {what}.")
