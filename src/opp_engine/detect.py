"""Value detectors: find spans of private values in text.

Built-in rules cover values with a fixed shape and, where one exists, a checksum. A machine-learning
detector (for names, addresses and free-text topics) plugs in through the `Detector` protocol; see
docs/detectors.md. Detector types match the catalog's `hints.value_types`."""
import ipaddress
import re
from dataclasses import dataclass
from typing import Iterable, Protocol


@dataclass(frozen=True)
class Span:
    type: str            # detector type, e.g. EMAIL
    start: int
    end: int
    score: float = 1.0
    detector: str = "rules"


class Detector(Protocol):
    name: str

    def find(self, text: str) -> Iterable[Span]: ...


def luhn_ok(digits: str) -> bool:
    total, alt = 0, False
    for ch in reversed(digits):
        d = int(ch)
        if alt:
            d = d * 2 - 9 if d > 4 else d * 2
        total += d
        alt = not alt
    return total % 10 == 0


def iban_ok(iban: str) -> bool:
    s = iban.replace(" ", "").upper()
    if not 15 <= len(s) <= 34:
        return False
    s = s[4:] + s[:4]
    return int("".join(str(int(c, 36)) for c in s)) % 97 == 1


_B = r"(?<![\w@.-])"          # left boundary: not inside a word, email or dotted name
_E = r"(?![\w@-])"
PATTERNS = [
    ("EMAIL", re.compile(_B + r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}" + _E)),
    ("IBAN", re.compile(_B + r"[A-Z]{2}\d{2}(?: ?[A-Z0-9]{4}){2,7}(?: ?[A-Z0-9]{1,3})?" + _E)),
    ("CARD", re.compile(_B + r"(?:\d[ -]?){12,18}\d" + _E)),
    ("API_KEY", re.compile(_B + r"(?:sk-[A-Za-z0-9_-]{20,}|sk_live_[A-Za-z0-9]{16,}|AKIA[0-9A-Z]{16}|gh[pousr]_[A-Za-z0-9]{30,}"
                           r"|xox[baprs]-[A-Za-z0-9-]{10,}|AIza[0-9A-Za-z_-]{35})" + _E)),
    ("SECRET", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |)PRIVATE KEY-----[\s\S]+?-----END (?:RSA |EC |OPENSSH |)PRIVATE KEY-----"
                          r"|\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}")),
    ("MAC", re.compile(_B + r"(?:[0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}" + _E)),
    ("IP", re.compile(_B + r"(?:\d{1,3}\.){3}\d{1,3}" + _E)),
    ("PHONE", re.compile(_B + r"(?:\+\d{1,3}[ .-]?)?(?:\(\d{1,4}\)[ .-]?)?\d{2,4}(?:[ .-]?\d{2,4}){2,4}" + _E)),
    ("ID_NUMBER", re.compile(_B + r"\d{3}-\d{2}-\d{4}" + _E)),           # US SSN shape
]
# key=value secrets: "password: hunter2", "api_key=..."
SECRET_KV = re.compile(r"(?i)\b(?:password|passwd|pwd|secret|api[_-]?key|access[_-]?token|client[_-]?secret)\b\s*[:=]\s*"
                       r"['\"]?([^\s'\",;]{4,})")


def _valid(kind, value):
    if kind == "CARD":
        d = re.sub(r"\D", "", value)
        return 13 <= len(d) <= 19 and luhn_ok(d)
    if kind == "IBAN":
        return iban_ok(value)
    if kind == "IP":
        try:
            ip = ipaddress.ip_address(value)
        except ValueError:
            return False
        return not (ip.is_unspecified or ip.is_loopback)
    if kind == "PHONE":
        d = re.sub(r"\D", "", value)
        return 7 <= len(d) <= 15 and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value) and (
            value.lstrip().startswith(("+", "(")) or re.search(r"[ .-]", value) is not None)
    if kind == "ID_NUMBER":
        a, g, s = value.split("-")
        return a not in ("000", "666") and not a.startswith("9") and g != "00" and s != "0000"
    return True


class RuleDetector:
    """Checksummed and fixed-shape values. Overlaps resolve to the earlier, longer, more specific match."""
    name = "rules"

    def describe(self):
        return {"covers": sorted({kind for kind, _ in PATTERNS})}

    def find(self, text):
        found = []
        for kind, rx in PATTERNS:
            for m in rx.finditer(text):
                if _valid(kind, m.group(0)):
                    found.append(Span(kind, m.start(), m.end()))
        for m in SECRET_KV.finditer(text):
            found.append(Span("SECRET", m.start(1), m.end(1)))
        return resolve(found)


PRIORITY = ["SECRET", "API_KEY", "EMAIL", "IBAN", "CARD", "ID_NUMBER", "MAC", "IP", "PHONE"]


def resolve(spans):
    """Keep non-overlapping spans: specific types first, then longer, then earlier."""
    rank = {t: i for i, t in enumerate(PRIORITY)}
    out = []
    for s in sorted(spans, key=lambda s: (rank.get(s.type, len(rank)), -(s.end - s.start), s.start)):
        if all(s.end <= o.start or s.start >= o.end for o in out):
            out.append(s)
    return sorted(out, key=lambda s: s.start)


def detect(text, detectors=None):
    detectors = detectors if detectors is not None else [RuleDetector()]
    spans = [s for d in detectors for s in d.find(text)]
    return resolve(spans)


def value_shape(v):
    """A regex for the shape of one value: letters and digits become classes, the rest is literal.
    'CE-123456' -> 'CE-[0-9]{6}'. Letters are kept literal when they look like a fixed prefix."""
    parts, i = [], 0
    while i < len(v):
        ch = v[i]
        if ch.isdigit():
            j = i
            while j < len(v) and v[j].isdigit():
                j += 1
            parts.append(f"[0-9]{{{j - i}}}")
            i = j
        elif ch.isalpha():
            j = i
            while j < len(v) and v[j].isalpha():
                j += 1
            word = v[i:j]
            parts.append(re.escape(word) if (i == 0 and word.isupper() and len(word) <= 4)
                         else ("[A-Z]" if word.isupper() else "[a-z]" if word.islower() else "[A-Za-z]") + f"{{{j - i}}}")
            i = j
        else:
            parts.append(ch if ch in "-_/:@ ,'" else re.escape(ch))
            i += 1
    return "".join(parts)
