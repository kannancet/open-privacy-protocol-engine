"""Connectors: read a source into tables (columns with sampled values) or documents (text).

Sampled values stay in memory for classification only; nothing here writes them anywhere.

  connect("postgresql://user@host/db")            any SQLAlchemy URL: PostgreSQL, MySQL, SQL Server,
                                                   Oracle, SQLite, Snowflake, BigQuery, ... (driver needed)
  connect("mongodb://localhost:27017/crm")         MongoDB and Atlas (pymongo): collections, nested fields
  connect("exports/orders.csv")                    CSV, TSV, JSON, JSON Lines, Parquet (pyarrow)
  connect("handbook.pdf")                          text, Markdown, HTML, PDF (pypdf), Word (python-docx)
  connect("https://intranet/policies")             a web page
  connect("data/")                                 every supported file in a folder
"""
import csv
import html
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

TABLE_FILES = {".csv", ".tsv", ".json", ".jsonl", ".ndjson", ".parquet"}
DOC_FILES = {".txt", ".md", ".markdown", ".html", ".htm", ".pdf", ".docx", ".rst", ".log"}


@dataclass
class Column:
    name: str
    datatype: str = ""
    samples: list = field(default_factory=list, repr=False)


@dataclass
class Table:
    name: str
    columns: list
    type: str = "table"          # table | file


@dataclass
class Document:
    name: str
    text: str = field(repr=False)
    type: str = "document"       # document | page


@dataclass
class Source:
    id: str
    type: str                    # database | file | document | web
    locator: str                 # without credentials
    datasets: list


def safe_locator(loc):
    """Drop user, password and query string from a URL; keep paths as they are."""
    p = urlsplit(loc)
    if not p.scheme or p.scheme in ("file",) or len(p.scheme) == 1:
        return loc
    host = p.hostname or ""
    if p.port:
        host += f":{p.port}"
    return urlunsplit((p.scheme, host, p.path, "", ""))


def source_id(loc):
    base = re.sub(r"[^a-z0-9]+", "_", (urlsplit(loc).path.rstrip("/").split("/")[-1] or urlsplit(loc).hostname or loc).lower())
    base = base.strip("_") or "source"
    return base if base[0].isalpha() else "s_" + base


# Plain database URLs, as people write them: the scheme SQLAlchemy knows, the drivers to try in order
# (SQLAlchemy name, module), and the install extra that brings the first one.
PLAIN_DATABASES = {
    "postgres": ("postgresql", [("psycopg", "psycopg"), ("psycopg2", "psycopg2")], "postgres"),
    "postgresql": ("postgresql", [("psycopg", "psycopg"), ("psycopg2", "psycopg2")], "postgres"),
    "mysql": ("mysql", [("pymysql", "pymysql"), ("mysqldb", "MySQLdb")], "mysql"),
    "mariadb": ("mariadb", [("pymysql", "pymysql"), ("mysqldb", "MySQLdb")], "mysql"),
}


class SourceError(Exception):
    """A source that cannot be read, said in words a person can act on."""


def plain_url(loc):
    """`postgres://` written as `postgresql://`; every other locator unchanged."""
    scheme, sep, rest = str(loc).partition("://")
    return f"postgresql://{rest}" if sep and scheme.lower() == "postgres" else str(loc)


def driver_url(loc):
    """A database URL SQLAlchemy can open: `postgres://host/db` gets the installed driver
    (`postgresql+psycopg://host/db`). A URL that already names a driver is left alone."""
    import importlib.util
    scheme, sep, rest = str(loc).partition("://")
    known = PLAIN_DATABASES.get(scheme.lower())
    if not sep or not known:
        return str(loc)
    dialect, drivers, extra = known
    for name, module in drivers:
        if importlib.util.find_spec(module):
            return f"{dialect}+{name}://{rest}"
    raise SourceError(f"no {dialect} driver is installed; run: pip install \"open-privacy-protocol-engine[{extra}]\"")


def connect(locator, sample=200, max_tables=500, max_doc_chars=2_000_000):
    loc = str(locator)
    scheme = urlsplit(loc).scheme
    if scheme in ("http", "https"):
        return Source(source_id(loc), "web", safe_locator(loc), [read_web(loc, max_doc_chars)])
    if scheme in ("mongodb", "mongodb+srv"):
        from .nosql import NOSQL_SCHEMES
        return NOSQL_SCHEMES[scheme](loc, sample, max_tables)
    if "://" in loc and len(scheme) > 1:
        return read_database(loc, sample, max_tables)
    p = Path(loc)
    if p.is_dir():
        files = sorted(f for f in p.rglob("*") if f.is_file() and f.suffix.lower() in TABLE_FILES | DOC_FILES)
        sets = [read_file(f, sample, max_doc_chars, rel=f.relative_to(p)) for f in files]
        kind = "document" if sets and all(isinstance(s, Document) for s in sets) else "file"
        return Source(source_id(str(p.resolve())), kind, str(p), sets)
    if not p.exists():
        raise FileNotFoundError(loc)
    ds = read_file(p, sample, max_doc_chars, rel=Path(p.name))
    return Source(source_id(p.stem), "document" if isinstance(ds, Document) else "file", str(p), [ds])


# ---------------------------------------------------------------- databases
def read_database(url, sample, max_tables):
    import sqlalchemy as sa
    locator = safe_locator(plain_url(url))
    try:
        eng = sa.create_engine(driver_url(url))
    except (ImportError, sa.exc.NoSuchModuleError) as e:
        raise SourceError(f"{locator}: its database driver is not installed ({e}); see "
                          "https://openprivacyprotocol.com/engine/data-sources/") from None
    insp = sa.inspect(eng)
    tables = []
    with eng.connect() as con:
        schemas = [s for s in insp.get_schema_names() if s not in ("information_schema", "pg_catalog", "sys", "mysql",
                                                                     "performance_schema", "INFORMATION_SCHEMA")] or [None]
        default = insp.default_schema_name
        for sch in schemas:
            for t in insp.get_table_names(schema=sch):
                if len(tables) >= max_tables:
                    break
                cols = [Column(c["name"], str(c["type"])) for c in insp.get_columns(t, schema=sch)]
                tbl = sa.Table(t, sa.MetaData(), schema=sch, autoload_with=eng)
                rows = con.execute(sa.select(tbl).limit(sample)).fetchall()
                for i, c in enumerate(cols):
                    c.samples = [r[i] for r in rows if r[i] is not None]
                name = t if sch in (None, default) else f"{sch}.{t}"
                tables.append(Table(name, cols))
    eng.dispose()
    return Source(source_id(url), "database", locator, tables)


# ---------------------------------------------------------------- files
def read_file(p, sample, max_doc_chars, rel):
    ext = p.suffix.lower()
    name = rel.as_posix()
    if ext in (".csv", ".tsv"):
        with open(p, newline="", encoding="utf-8", errors="replace") as fh:
            rd = csv.DictReader(fh, delimiter="\t" if ext == ".tsv" else ",")
            rows = [r for _, r in zip(range(sample), rd)]
            return _records_table(name, rows, rd.fieldnames or [])
    if ext in (".json", ".jsonl", ".ndjson"):
        text = p.read_text(encoding="utf-8", errors="replace")
        if ext == ".json":
            data = json.loads(text)
            data = data if isinstance(data, list) else next((v for v in data.values() if isinstance(v, list)), [data]) \
                if isinstance(data, dict) else [data]
        else:
            data = [json.loads(l) for l in text.splitlines()[: sample * 2] if l.strip()]
        rows = [flatten(r) for r in data[:sample] if isinstance(r, dict)]
        return _records_table(name, rows, list(dict.fromkeys(k for r in rows for k in r)))
    if ext == ".parquet":
        import pyarrow.parquet as pq
        t = pq.read_table(p).slice(0, sample)
        return Table(name, [Column(f.name, str(f.type), [v for v in t.column(f.name).to_pylist() if v is not None])
                            for f in t.schema], "file")
    return Document(name, read_text(p)[:max_doc_chars])


def flatten(obj, prefix=""):
    out = {}
    for k, v in obj.items():
        key = f"{prefix}{k}"
        if isinstance(v, dict):
            out.update(flatten(v, key + "."))
        elif isinstance(v, list) and v and all(isinstance(x, (str, int, float)) for x in v):
            out[key] = ", ".join(map(str, v))
        elif not isinstance(v, list):
            out[key] = v
    return out


def _records_table(name, rows, columns):
    cols = []
    for c in columns:
        vals = [r.get(c) for r in rows]
        vals = [v for v in vals if v not in (None, "")]
        cols.append(Column(c, _guess_type(vals), vals))
    return Table(name, cols, "file")


def _guess_type(vals):
    if not vals:
        return ""
    if all(isinstance(v, bool) for v in vals):
        return "boolean"
    if all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in vals):
        return "number"
    return "string"


# ---------------------------------------------------------------- documents and the web
def read_text(p):
    ext = p.suffix.lower()
    if ext == ".pdf":
        from pypdf import PdfReader
        return "\n".join(page.extract_text() or "" for page in PdfReader(str(p)).pages)
    if ext == ".docx":
        import docx
        d = docx.Document(str(p))
        cells = [c.text for t in d.tables for r in t.rows for c in r.cells]
        return "\n".join([para.text for para in d.paragraphs] + cells)
    raw = p.read_text(encoding="utf-8", errors="replace")
    return html_to_text(raw) if ext in (".html", ".htm") else raw


def html_to_text(raw):
    raw = re.sub(r"(?is)<(script|style|noscript)[^>]*>.*?</\1>", " ", raw)
    raw = re.sub(r"(?i)<br\s*/?>|</(p|div|li|tr|h[1-6])>", "\n", raw)
    return html.unescape(re.sub(r"[ \t]+", " ", re.sub(r"<[^>]+>", " ", raw))).strip()


def read_web(url, max_chars):
    import urllib.request
    req = urllib.request.Request(url, headers={"User-Agent": "opp-engine"})
    with urllib.request.urlopen(req, timeout=30) as r:
        ctype = r.headers.get_content_charset() or "utf-8"
        body = r.read(max_chars * 4).decode(ctype, errors="replace")
    title = re.search(r"(?is)<title[^>]*>(.*?)</title>", body)
    return Document((html.unescape(title.group(1)).strip() if title else safe_locator(url))[:200],
                    html_to_text(body)[:max_chars], "page")

