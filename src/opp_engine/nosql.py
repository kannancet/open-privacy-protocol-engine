"""NoSQL connectors. Each reads a document or key-value store into datasets of type `collection`
whose fields are OPP field paths (spec 4.3): `email`, `address.city`, `orders[].card.last4`.

  connect("mongodb://localhost:27017")              every database and collection the user can read
  connect("mongodb://localhost:27017/crm")          one database
  connect("mongodb+srv://cluster.example.net/crm")  MongoDB Atlas

Documents are sampled with `$sample`, values stay in memory for classification only, and the
locator written into the model never contains credentials or connection options.
"""
import datetime
import decimal
from urllib.parse import urlsplit

from .connectors import Column, Source, Table, _guess_type, safe_locator, source_id

SYSTEM_DATABASES = {"admin", "local", "config"}
MAX_VALUES_PER_FIELD = 1000


def leaves(obj, prefix=""):
    """(path, value) for every scalar in a nested document; lists add `[]` to the path."""
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield from leaves(v, f"{prefix}.{k}" if prefix else str(k))
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            yield from leaves(v, f"{prefix}[]")
    else:
        yield prefix, obj


def scalar(v):
    """A BSON value as a plain Python value, or None when it carries nothing to classify."""
    if v is None or isinstance(v, (bytes, bytearray, memoryview)):
        return None
    if isinstance(v, (str, int, float, bool)):
        return v
    if isinstance(v, (datetime.datetime, datetime.date)):
        return v.isoformat()
    if isinstance(v, decimal.Decimal):
        return str(v)
    name = type(v).__name__
    if name in ("Binary", "Code", "MinKey", "MaxKey", "Regex", "Timestamp"):
        return None
    return str(v)          # ObjectId, Decimal128, UUID, Int64, ...


def collection_table(name, docs):
    values = {}
    for d in docs:
        for path, v in leaves(d):
            v = scalar(v)
            if v is not None and v != "":
                bucket = values.setdefault(path, [])
                if len(bucket) < MAX_VALUES_PER_FIELD:
                    bucket.append(v)
    cols = [Column(p, _guess_type(vs), vs) for p, vs in values.items()]
    return Table(name, cols, "collection")


def read_mongodb(url, sample=200, max_collections=500, client=None):
    try:
        from pymongo import MongoClient
    except ImportError as e:  # pragma: no cover
        raise SystemExit('MongoDB needs pymongo: pip install "open-privacy-protocol-engine[mongodb]"') from e
    client = client or MongoClient(url, serverSelectionTimeoutMS=5000)
    path_db = urlsplit(url).path.strip("/")
    dbs = [path_db] if path_db else sorted(d for d in client.list_database_names() if d not in SYSTEM_DATABASES)
    tables = []
    for db in dbs:
        for coll in sorted(client[db].list_collection_names()):
            if coll.startswith("system.") or len(tables) >= max_collections:
                continue
            docs = list(client[db][coll].aggregate([{"$sample": {"size": sample}}], allowDiskUse=True))
            tables.append(collection_table(coll if len(dbs) == 1 else f"{db}.{coll}", docs))
    return Source(source_id(url if path_db else urlsplit(url).hostname or "mongodb"), "database", safe_locator(url), tables)


# URL schemes handled here instead of SQLAlchemy.
NOSQL_SCHEMES = {
    "mongodb": read_mongodb,
    "mongodb+srv": read_mongodb,
}
