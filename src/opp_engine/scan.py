"""Scan sources into a privacy model, one source at a time if you like, and take sources out again.

  opp-engine scan postgres://reader@db.internal/app ./documents     # creates or updates the model
  opp-engine scan ./exports                                         # adds one more source later
  opp-engine sources                                                # what the model covers
  opp-engine remove exports                                         # take a source out again

With a Hub, enroll this machine once and `sync` sends the model whenever you are ready:
  opp-engine enroll https://hub.example/connect/hub_model_...       # the link the Hub shows
  opp-engine sync                                                   # send the model as the Hub's draft

`scan` differs from `generate` in one thing: a model that already exists is added to. Sources scanned
before and not named again stay exactly as they are, a source named again is read afresh (its
certified entries are kept), and concepts, terms and rules are never touched.

Nothing here writes a value: a password typed at the prompt is used for the connection and
forgotten, and locators are stored without credentials.
"""
import getpass
import json
import os
import re
import socket
import sys
import time
import urllib.error
import urllib.request
from collections import Counter
from pathlib import Path
from urllib.parse import quote, urlsplit

from .connectors import SourceError, plain_url, safe_locator

MODEL_SUFFIXES = (".opp.yaml", ".opp.yml", ".opp.json")
SCAN_SUFFIXES = (".scan.yaml", ".scan.yml", ".scan.json")
NO_LOGIN = {"http", "https", "file", "sqlite", "duckdb"}
TOKEN_PREFIX = "hub_model_"
ENGINE_PREFIX = "hub_engine_"


# ---------------------------------------------------------------- which model file
def find_model(folder="."):
    """The privacy model in a folder: the one file ending in .opp.yaml, or None when there is none."""
    # An exported version (`opp-engine export -o name.enforcement.opp.yaml`) is not the model.
    found = sorted(p for p in Path(folder).iterdir() if p.is_file() and p.name.endswith(MODEL_SUFFIXES)
                   and ".enforcement.opp." not in p.name)
    if len(found) > 1:
        raise SourceError("several privacy models here (" + ", ".join(p.name for p in found) + "); name one with --model")
    return found[0] if found else None


def find_scan(folder="."):
    """what `scan` has read so far: the one file ending in .scan.yaml, or None."""
    found = sorted(p for p in Path(folder).iterdir() if p.is_file() and p.name.endswith(SCAN_SUFFIXES))
    if len(found) > 1:
        raise SourceError("several scans here (" + ", ".join(p.name for p in found) + "); name the model with --model")
    return found[0] if found else None


def _stem(path, suffixes):
    name = Path(path).name
    for suf in suffixes:
        if name.endswith(suf):
            return name[:-len(suf)]
    return name.rsplit(".", 1)[0]


def scan_file_for(model_path):
    """The scan that belongs to a model file: acme.opp.yaml -> acme.scan.yaml, next to it."""
    return Path(model_path).with_name(_stem(model_path, MODEL_SUFFIXES) + ".scan.yaml")


def model_file_for(scan_path):
    return Path(scan_path).with_name(_stem(scan_path, SCAN_SUFFIXES) + ".opp.yaml")


INTAKE_KEYS = ("opp", "name", "organization", "catalog", "sources", "classifications", "concepts", "identifiers", "provenance")


def intake_only(doc):
    """A scan holds what was read. Terms, rules, purposes and the overview belong to the model."""
    return {k: doc[k] for k in INTAKE_KEYS if k in doc}


def slug(text):
    s = re.sub(r"[^a-z0-9]+", "-", str(text).lower()).strip("-")
    return s or "privacy-model"


# ---------------------------------------------------------------- sources as people write them
def resolve_source(arg, ask=None, interactive=None):
    """The locator to connect to, for a source as typed.

    `env:NAME` is replaced by the value of that environment variable, so a URL with a password
    never has to be typed. A database URL without a password is completed by asking for it
    (hidden) when a person is at the terminal.
    """
    loc = str(arg)
    if loc.startswith("env:"):
        name = loc[4:]
        if not os.environ.get(name):
            raise SourceError(f"the environment variable {name} is not set")
        return os.environ[name]
    scheme = urlsplit(loc).scheme.split("+")[0].lower()
    if "://" not in loc or len(scheme) < 2 or scheme in NO_LOGIN:
        return loc
    interactive = sys.stdin.isatty() if interactive is None else interactive
    head, sep, rest = loc.partition("://")
    netloc, slash, tail = rest.partition("/")
    creds, at, host = netloc.rpartition("@")
    if not interactive or ":" in creds or not host:
        return loc
    ask = ask or getpass.getpass
    user = creds                                   # as typed, so already URL-encoded
    if not user:
        typed = input(f"User for {host} (a read-only account): ").strip()
        if not typed:
            return loc
        user = quote(typed, safe="")
    password = ask(f"Password for {user}@{host} (hidden, used once, not stored): ")
    login = user + (":" + quote(password, safe="") if password else "")
    return f"{head}://{login}@{host}{slash}{tail}"


def place(locator):
    """A locator reduced to where it points, so the same source is recognised however it was typed."""
    loc = plain_url(safe_locator(str(locator)))
    p = urlsplit(loc)
    if "://" in loc and len(p.scheme) > 1 and p.scheme != "file":
        return f"{p.scheme.split('+')[0].lower()}://{(p.netloc or '').lower()}{p.path.rstrip('/')}"
    try:
        return str(Path(loc).expanduser().resolve())
    except OSError:
        return loc


def settle_ids(sources, previous):
    """Give each scanned source the id it had before (same place), or an id nothing else uses."""
    prev = previous.get("sources", []) if previous else []
    by_place = {place(s["locator"]): s["id"] for s in prev}
    taken = {s["id"] for s in prev}
    seen = set()
    for src in sources:
        same = by_place.get(place(src.locator))
        if same and same not in seen:
            src.id = same
        else:
            base, n = src.id, 2
            while src.id in taken or src.id in seen:
                src.id = f"{base}_{n}"
                n += 1
        seen.add(src.id)
    return sources


# ---------------------------------------------------------------- adding to and taking from a model
def _field_identifiers(sources):
    return {f["identifier"] for s in sources for d in s["datasets"] for f in d.get("fields", []) if f.get("identifier")}


def merge(previous, scanned):
    """`scanned` (a model generated from the sources just read, with `previous` as its base) plus
    everything of `previous` that was not read again."""
    if not previous:
        return scanned
    new = {s["id"]: s for s in scanned["sources"]}
    rescanned = [s for s in previous.get("sources", []) if s["id"] in new]
    kept = [s for s in previous.get("sources", []) if s["id"] not in new]
    out = dict(scanned)
    out["sources"] = [new.pop(s["id"], s) for s in previous.get("sources", [])] + list(new.values())
    # Identifier formats: generate() keeps certified ones and those it just found. A proposed one
    # is dropped only when the sources it came from were read again and no longer show it.
    have = {i["id"] for i in scanned.get("identifiers", [])}
    stale = _field_identifiers(rescanned) - _field_identifiers(kept)
    back = [i for i in previous.get("identifiers", [])
            if i["id"] not in have and not (i["id"] in stale and i.get("status") != "certified")]
    if back or scanned.get("identifiers"):
        old_order = [i["id"] for i in previous.get("identifiers", [])]
        every = back + list(scanned.get("identifiers", []))
        every.sort(key=lambda i: old_order.index(i["id"]) if i["id"] in old_order else len(old_order))
        out["identifiers"] = every
    for k, v in previous.items():
        out.setdefault(k, v)                      # purposes and anything else generate() does not carry
    return _ordered(out)


def _ordered(doc):
    first = ["opp", "name", "organization", "description", "catalog", "sources", "classifications", "concepts",
             "identifiers", "terms", "purposes", "rules", "extensions"]
    keys = [k for k in first if k in doc] + [k for k in doc if k not in first and k != "provenance"]
    out = {k: doc[k] for k in keys}
    if "provenance" in doc:
        out["provenance"] = doc["provenance"]
    return out


def remove(doc, names):
    """(the model without the named sources, the sources removed, the names that matched nothing).

    A source is named by its id or its locator. Identifier formats that only the removed sources
    used are dropped with them unless they are certified; concepts, terms and rules stay.
    """
    wanted = {str(n) for n in names}
    places = {place(n) for n in wanted}
    gone, kept, matched = [], [], set()
    for s in doc.get("sources", []):
        hit = next((n for n in wanted if n == s["id"] or n == s["locator"]), None)
        if hit is None and place(s["locator"]) in places:
            hit = next(n for n in wanted if place(n) == place(s["locator"]))
        if hit is None:
            kept.append(s)
        else:
            gone.append(s)
            matched.add(hit)
    out = dict(doc)
    out["sources"] = kept
    orphans = _field_identifiers(gone) - _field_identifiers(kept)
    if doc.get("identifiers"):
        out["identifiers"] = [i for i in doc["identifiers"] if not (i["id"] in orphans and i.get("status") != "certified")]
        if not out["identifiers"]:
            del out["identifiers"]
    return out, gone, sorted(wanted - matched)


# ---------------------------------------------------------------- telling the person what happened
def source_rows(doc):
    """One summary per source: datasets, fields, how many hold something private, and the classes found."""
    rows = []
    for s in doc.get("sources", []):
        classes, fields, private = Counter(), 0, 0
        for d in s["datasets"]:
            for f in d.get("fields", []):
                fields += 1
                private += bool(f.get("classes"))
                classes.update(c["class"] for c in f.get("classes", []))
            classes.update(c["class"] for c in d.get("topics", []))
        rows.append({"id": s["id"], "type": s["type"], "locator": s["locator"], "datasets": len(s["datasets"]),
                     "fields": fields, "private_fields": private, "classes": dict(classes.most_common())})
    return rows


def describe(doc, only=None, label=str):
    """Plain-text lines for `scan` and `sources`. `only` limits it to some source ids."""
    lines = []
    for r in source_rows(doc):
        if only is not None and r["id"] not in only:
            continue
        lines.append(f"  {r['id']}  ({r['type']}, {r['locator']})")
        what = f"{r['datasets']} dataset{'s' if r['datasets'] != 1 else ''}"
        if r["fields"]:
            what += f", {r['fields']} fields, {r['private_fields']} with private data"
        lines.append(f"      {what}")
        if r["classes"]:
            top = list(r["classes"].items())
            shown = ", ".join(f"{label(c)} ({n})" for c, n in top[:6])
            lines.append(f"      found: {shown}" + (f", and {len(top) - 6} more" if len(top) > 6 else ""))
        else:
            lines.append("      found: nothing private")
    return lines


def to_review(doc):
    n = 0
    for s in doc.get("sources", []):
        for d in s["datasets"]:
            n += sum(c.get("status") == "proposed" for f in d.get("fields", []) for c in f.get("classes", []))
            n += sum(c.get("status") == "proposed" for c in d.get("topics", []))
    return n + sum(i.get("status") == "proposed" for i in doc.get("identifiers", []))


# ---------------------------------------------------------------- a Hub that takes the model
def hub_target(link, token=None):
    """(base URL, upload token) from a Hub link `https://hub.example/connect/hub_model_...`.

    The token may also come from OPP_HUB_TOKEN with the link being just the Hub's address, which
    keeps it out of a CI log. Anything but https is refused unless the Hub is on this machine.
    """
    link = str(link).strip()
    p = urlsplit(link)
    if p.scheme not in ("http", "https") or not p.hostname:
        raise SourceError("a Hub link looks like https://hub.example/connect/hub_model_...")
    if p.scheme == "http" and p.hostname not in ("127.0.0.1", "localhost", "::1"):
        raise SourceError("refusing to send an upload token over plain http; use the Hub's https address")
    path = p.path.rstrip("/")
    base_path = path
    last = path.rsplit("/", 1)[-1]
    if last.startswith(TOKEN_PREFIX):
        token = last
        base_path = path[: -len(last)].rstrip("/")
        if base_path.endswith("/connect"):
            base_path = base_path[: -len("/connect")]
    token = token or os.environ.get("OPP_HUB_TOKEN")
    if not token:
        raise SourceError("the Hub link carries no upload token; copy the whole link from the Hub, or set OPP_HUB_TOKEN")
    return f"{p.scheme}://{p.netloc}{base_path}", token


class HubError(SourceError):
    """The Hub refused: `code` is its HTTP status."""

    def __init__(self, code, detail):
        super().__init__(f"the Hub answered {code}: {detail}")
        self.code, self.detail = code, detail


def _call(url, token, data=None, content_type=None, timeout=60, method=None):
    req = urllib.request.Request(url, data=data, method=method or ("POST" if data is not None else "GET"),
                                 headers={"Authorization": f"Bearer {token}", "User-Agent": "opp-engine"})
    if content_type:
        req.add_header("Content-Type", content_type)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            body = r.read(1 << 20)
    except urllib.error.HTTPError as e:
        detail = e.read(2000).decode("utf-8", "replace")
        try:
            detail = json.loads(detail).get("error") or detail
        except (ValueError, AttributeError):
            pass
        raise HubError(e.code, str(detail).strip() or e.reason) from None
    except (urllib.error.URLError, OSError) as e:
        raise SourceError(f"could not reach the Hub at {urlsplit(url).netloc} ({getattr(e, 'reason', e)})") from None
    try:
        return json.loads(body or b"{}")
    except ValueError:
        return {}


def hub_info(base, token):
    """What the Hub knows about whoever made the token: {"organization", "name"}; {} from a Hub
    that cannot say."""
    try:
        out = _call(f"{base}/api/privacy-context/connect", token, timeout=20)
    except SourceError:
        return {}
    return out if isinstance(out, dict) else {}


def hub_send(base, token, path):
    """Upload a privacy model file as the Hub's new draft."""
    p = Path(path)
    kind = "application/json" if p.name.endswith(".json") else "application/yaml"
    return _call(f"{base}/api/privacy-context/models", token, data=p.read_bytes(), content_type=kind)


# ---------------------------------------------------------------- a Hub this machine is enrolled with
def config_home():
    """Where the enrollment is kept: $OPP_ENGINE_HOME, else $XDG_CONFIG_HOME/opp-engine, else
    ~/.config/opp-engine."""
    if os.environ.get("OPP_ENGINE_HOME"):
        return Path(os.environ["OPP_ENGINE_HOME"]).expanduser()
    base = os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config"
    return Path(base).expanduser() / "opp-engine"


def enrollment_file():
    return config_home() / "hub.json"


def enrollment():
    """This machine's enrollment ({"hub", "token", "organization", ...}), or None."""
    try:
        doc = json.loads(enrollment_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return doc if isinstance(doc, dict) and doc.get("hub") and doc.get("token") else None


def save_enrollment(doc):
    """Write the enrollment so that only this user can read it: it holds the machine's credential."""
    path = enrollment_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(doc, f, indent=2)
        f.write("\n")
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return path


def _now():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def enroll(link, name=None, version=None):
    """Trade the Hub's one-time link for this machine's own credential and save it.

    The link's code works once. What is kept afterwards can only send a privacy model draft, and
    an admin can revoke it on the Hub.
    """
    base, code = hub_target(link)
    name = (name or socket.gethostname() or "engine").strip()[:80]
    body = json.dumps({"name": name, "version": version}).encode()
    try:
        out = _call(f"{base}/api/privacy-context/enroll", code, data=body, content_type="application/json", timeout=30)
    except HubError as e:
        if e.code == 401:
            raise SourceError("this enrollment link is not valid any more: it works once, for 24 hours. "
                              "Copy a new one from the Hub's Privacy context page.") from None
        if e.code in (404, 405):
            raise SourceError(f"the Hub at {urlsplit(base).netloc} cannot enroll engines yet; "
                              "send the model with `opp-engine send LINK` instead") from None
        raise
    if not str(out.get("token", "")).startswith(ENGINE_PREFIX):
        raise SourceError("the Hub did not answer with a credential for this machine; nothing was saved")
    doc = {"hub": base, "token": out["token"], "engine_id": out.get("id"), "organization": out.get("organization"),
           "name": name, "enrolled_at": _now(), "last_draft": None, "last_sync": None}
    save_enrollment(doc)
    return doc


def unenroll():
    """Forget the enrollment, telling the Hub first if it can be reached. Returns what was removed."""
    doc = enrollment()
    if not doc:
        return None, False
    try:
        _call(f"{doc['hub']}/api/privacy-context/enroll", doc["token"], method="DELETE", timeout=20)
        told = True
    except SourceError:
        told = False
    try:
        enrollment_file().unlink()
    except OSError:
        pass
    return doc, told


def sync(path, force=False):
    """Send the privacy model to the enrolled Hub as its draft.

    The Hub refuses (409) when someone edited the draft there since this machine last sent one;
    `force` replaces it anyway.
    """
    doc = enrollment()
    if not doc:
        raise SourceError("this machine is not enrolled with a Hub. Copy the enroll command from the Hub's "
                          "Privacy context page: opp-engine enroll https://hub.example/connect/hub_model_...")
    p = Path(path)
    kind = "application/json" if p.name.endswith(".json") else "application/yaml"
    query = []
    if doc.get("last_draft") is not None:
        query.append(f"replaces={quote(str(doc['last_draft']))}")
    if force:
        query.append("force=1")
    url = f"{doc['hub']}/api/privacy-context/models" + ("?" + "&".join(query) if query else "")
    try:
        out = _call(url, doc["token"], data=p.read_bytes(), content_type=kind)
    except HubError as e:
        if e.code == 401:
            raise SourceError(f"{urlsplit(doc['hub']).netloc} no longer accepts this machine (its enrollment was "
                              "revoked). Enroll again with a new link from the Hub's Privacy context page.") from None
        if e.code == 409:
            raise SourceError(f"{e.detail}\nNothing was sent. To replace the Hub's draft with this file, run: "
                              "opp-engine sync --force") from None
        raise
    draft = out.get("draft") if isinstance(out.get("draft"), dict) else {}
    doc["last_draft"], doc["last_sync"] = draft.get("id"), _now()
    save_enrollment(doc)
    return doc
