"""Hygiene for privacy models: remove cues, synonyms, terms and identifier patterns that would match ordinary
text, before a model is served or imported. Every removal is reported with a reason.

  - Null-like sample values ('null', 'N/A', '', ...) are ignored before classification.
  - Cues and synonyms: no stopword-only fragments or fragments that start or end with a stopword ('of the',
    'and our'), nothing shorter than the minimum length (CAPS acronyms like 'ARR' may be shorter), no pure numbers.
  - Terms: no generic job titles ('CEO', 'coach') or generic phrases ('contact us', 'platform'); no duplicates.
  - Identifiers: no patterns built from a null literal, matching the empty string, invalid, or so generic they match
    ordinary words.
"""
import json
import re
from pathlib import Path

L = json.loads((Path(__file__).resolve().parent / "data" / "hygiene_lists.json").read_text())

NULLS = set(L["null_values"])
STOP = set(w for ws in L["stopwords"].values() for w in ws)
TITLES = set(L["generic_job_titles"])
GENERIC = set(L["generic_phrases"])
WORD = re.compile(r"[\w'-]+", re.UNICODE)
# A cue may start with a verb/negation stopword ('do not share') but not with a conjunction, article, preposition or
# possessive ('and our coaches', 'of revenue').
FRAGMENT_START = set(L.get("fragment_start_words", []))


def is_null(v):
    if v is None:
        return True
    if isinstance(v, str):
        return v.strip().lower() in NULLS
    if isinstance(v, (list, dict, tuple, set)):
        return len(v) == 0
    if isinstance(v, float) and v != v:
        return True
    return False


def clean_sample(obj):
    """Recursively drop null/empty values from a parsed sample (dict/list/scalars). Returns (cleaned, n_dropped)."""
    dropped = 0
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            c, d = clean_sample(v); dropped += d
            if is_null(c):
                dropped += 1
            else:
                out[k] = c
        return out, dropped
    if isinstance(obj, list):
        out = []
        for v in obj:
            c, d = clean_sample(v); dropped += d
            if is_null(c):
                dropped += 1
            else:
                out.append(c)
        return out, dropped
    return obj, 0


def sample_values(obj):
    """Flatten a cleaned sample to its string values (what extraction may look at)."""
    if isinstance(obj, dict):
        for v in obj.values():
            yield from sample_values(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from sample_values(v)
    elif not is_null(obj):
        yield str(obj)


def _words(s):
    return WORD.findall(s.lower())


def cue_problem(cue):
    c = cue.strip()
    if is_null(c):
        return "null/empty"
    w = _words(c)
    if not w:
        return "no words"
    if all(x in STOP for x in w):
        return "stopwords only"
    if w[0] in FRAGMENT_START or w[-1] in STOP:
        return "starts/ends with a stopword (fragment)"
    if re.fullmatch(r"[\d\W_]+", c):
        return "numbers/punctuation only"
    is_acronym = c.isupper() and c.isalpha()
    if len(c) < (L["min_acronym_chars"] if is_acronym else L["min_cue_chars"]):
        return f"shorter than {L['min_acronym_chars'] if is_acronym else L['min_cue_chars']} chars"
    return None


def term_problem(term):
    t = term.strip()
    p = cue_problem(t)
    if p and not (p.startswith("shorter") and len(t) >= L["min_term_chars"] and t.isupper()):
        return p
    low = " ".join(_words(t))
    if low in TITLES:
        return "generic job title"
    if low in GENERIC:
        return "generic phrase"
    if all(x in GENERIC or x in STOP or x in TITLES for x in _words(t)):
        return "only generic words"
    return None


def entity_problem(ent):
    pat = ent.get("pattern")
    src = ent.get("derived_from", ent.get("example"))
    if src is not None and is_null(src):
        return "derived from a null value"
    if not isinstance(pat, str) or is_null(pat):
        return "empty or null pattern"
    core = re.sub(r"\\[bBsSwWdD]|\(\?i\)|[\^$()?:\[\]|*+{}\d,]", "", pat).strip().lower()
    if core in NULLS or re.fullmatch(r"(null[\s_-]*)+", core):
        return "pattern built from the literal 'null'"
    try:
        rx = re.compile(pat)
    except re.error as e:
        return f"invalid regex ({e})"
    if rx.fullmatch("") is not None:
        return "pattern matches the empty string"
    if sum(bool(rx.search(w)) for w in ("the", "and", "report", "meeting", "hello", "2024")) >= 3:
        return "pattern too generic (matches ordinary words)"
    for probe in ("null", "None", "N/A"):
        if rx.fullmatch(probe):
            return f"pattern matches the null literal {probe!r}"
    return None


def clean_model(doc):
    """(clean privacy-model document, removed: [{field, value, reason}]). Never adds anything."""
    p = json.loads(json.dumps(doc))
    removed = []

    def keep_cues(where, values):
        out, seen = [], set()
        for q in values or []:
            prob = "null/empty" if is_null(q) else cue_problem(q)
            if prob or q.strip().lower() in seen:
                removed.append({"field": where, "value": q, "reason": prob or "duplicate"})
                continue
            seen.add(q.strip().lower())
            out.append(q.strip())
        return out
    for c in p.get("concepts", []):
        for k in ("cues", "synonyms"):
            if k in c:
                c[k] = keep_cues(f"concepts[{c['id']}].{k}", c[k])
    terms, seen = [], set()
    for t in p.get("terms", []):
        v = t.get("term")
        prob = "null/empty" if is_null(v) else term_problem(v)
        if not prob and v.strip().lower() in seen:
            prob = "duplicate"
        if prob:
            removed.append({"field": "terms", "value": v, "reason": prob})
            continue
        seen.add(v.strip().lower())
        terms.append(dict(t, term=v.strip()))
    if "terms" in p:
        p["terms"] = terms
    ids = []
    for i in p.get("identifiers", []):
        prob = entity_problem(i)
        if prob:
            removed.append({"field": "identifiers", "value": i.get("id"), "reason": prob})
            continue
        if "keywords" in i:
            i["keywords"] = keep_cues(f"identifiers[{i['id']}].keywords", i["keywords"])
        ids.append(i)
    if "identifiers" in p:
        p["identifiers"] = ids
    gone = {r["value"] for r in removed if r["field"] == "identifiers"}
    for s in p.get("sources", []):
        for d in s["datasets"]:
            for f in d.get("fields", []):
                if f.get("identifier") in gone:
                    f.pop("identifier")
    return p, removed
