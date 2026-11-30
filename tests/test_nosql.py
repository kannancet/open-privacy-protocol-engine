"""MongoDB connector: field paths, BSON values, and an optional run against a local MongoDB."""
import datetime
import os
import socket

import pytest

from opp_engine.connectors import connect
from opp_engine.nosql import collection_table, leaves, read_mongodb
from opp_engine.generate import generate


class FakeColl:
    def __init__(self, docs): self.docs = docs
    def aggregate(self, pipeline, **kw): return iter(self.docs[: pipeline[0]["$sample"]["size"]])


class FakeDb(dict):
    def list_collection_names(self): return list(self)


class FakeClient(dict):
    def list_database_names(self): return list(self)


DOCS = [
    {"_id": "65f0a1", "name": "Mara Lindqvist", "email": "jane@example.com",
     "address": {"city": "Berlin", "street": "Torstrasse 1"},
     "orders": [{"card": {"last4": "6381"}, "total": 42.5}, {"card": {"last4": "1111"}}],
     "tags": ["vip", "beta"], "joined": datetime.datetime(2026, 1, 2), "photo": b"\x89PNG"},
    {"_id": "65f0a2", "name": "Jon Berg", "email": "934044d2-f343-444c-97e6-159a697f2189@example.com", "address": {"city": "Oslo"}},
]


def test_leaves_use_spec_field_paths():
    paths = {p for p, _ in leaves(DOCS[0])}
    assert {"name", "email", "address.city", "orders[].card.last4", "orders[].total", "tags[]", "joined"} <= paths


def test_collection_table_skips_binary_and_converts_dates():
    t = collection_table("customers", DOCS)
    cols = {c.name: c for c in t.columns}
    assert t.type == "collection"
    assert "photo" not in cols
    assert cols["joined"].samples == ["2026-01-02T00:00:00"]
    assert cols["address.city"].samples == ["Berlin", "Oslo"]


def test_read_mongodb_with_a_fake_client_and_no_credentials_in_locator():
    client = FakeClient(crm=FakeDb(customers=FakeColl(DOCS), **{"system.views": FakeColl([])}))
    src = read_mongodb("mongodb://admin:s3cret@db.internal:27017/?authSource=admin", sample=10, client=client)
    assert src.type == "database" and src.locator == "mongodb://db.internal:27017/"
    assert [t.name for t in src.datasets] == ["customers"]


def test_generated_model_validates():
    import opp
    client = FakeClient(crm=FakeDb(customers=FakeColl(DOCS)))
    src = read_mongodb("mongodb://localhost:27017/crm", client=client)
    doc = generate([src], name="mongo_demo", organization="Demo")
    assert opp.validate(doc) == []
    ds = doc["sources"][0]["datasets"][0]
    assert ds["type"] == "collection"
    found = {f["name"]: [c["class"] for c in f.get("classes", [])] for f in ds["fields"]}
    assert "personal.email" in found["email"]


def _mongo_up():
    try:
        socket.create_connection(("127.0.0.1", 27017), timeout=0.5).close()
        return True
    except OSError:
        return False


@pytest.mark.skipif(not (os.environ.get("OPP_TEST_MONGODB") and _mongo_up()), reason="set OPP_TEST_MONGODB=1 with a local MongoDB")
def test_local_mongodb_round_trip():
    pymongo = pytest.importorskip("pymongo")
    c = pymongo.MongoClient("mongodb://127.0.0.1:27017", serverSelectionTimeoutMS=2000)
    db = c["opp_engine_test"]
    db.customers.drop()
    db.customers.insert_many([dict(d) for d in DOCS])
    try:
        src = connect("mongodb://127.0.0.1:27017/opp_engine_test")
        names = {col.name for col in src.datasets[0].columns}
        assert "orders[].card.last4" in names and "email" in names
    finally:
        c.drop_database("opp_engine_test")
