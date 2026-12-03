"""OPP Model adapter (with a stub model, so no download is needed) and hygiene."""
import numpy as np
import pytest

import opp
from opp_engine.detect import RuleDetector
from opp_engine.engine import Engine
from opp_engine.hygiene import clean_model
from opp_engine.model_detector import OppModelDetector

tokenizers = pytest.importorskip("tokenizers")
LABELS = {"id2label": {"0": "O", "1": "B-PERSON", "2": "I-PERSON"},
          "categories": ["confidential.marking", "special.health"],
          "text_vec": {"dim": 4, "description_prefix": "category: ", "a": 10.0, "b": -5.0, "status": "ready"}}
WORDS = ["[PAD]", "[UNK]", "[CLS]", "[SEP]", "mara", "lindqvist", "has", "chemotherapy", "today", "the",
         "weather", "is", "nice", "category", "coachee", "notes", ".", "session", "with"]


def tokenizer():
    from tokenizers import Tokenizer, models, pre_tokenizers, normalizers, processors
    t = Tokenizer(models.WordLevel({w: i for i, w in enumerate(WORDS)}, unk_token="[UNK]"))
    t.normalizer = normalizers.Lowercase()
    t.pre_tokenizer = pre_tokenizers.Whitespace()
    t.post_processor = processors.TemplateProcessing(single="[CLS] $A [SEP]", special_tokens=[("[CLS]", 2), ("[SEP]", 3)])
    return t


class StubSession:
    """A fake model: 'mara lindqvist' is a person, 'chemotherapy' means health, vectors by topic."""
    def run(self, names, feeds):
        ids = feeds["input_ids"][0]
        lg = np.full((1, len(ids), 3), -5.0, np.float32)
        lg[0, :, 0] = 5.0
        for k, t in enumerate(ids):
            if t == 4:
                lg[0, k] = [-5, 5, -5]
            elif t == 5:
                lg[0, k] = [-5, -5, 5]
        health = 7 in ids
        cat = np.array([[-6.0, 4.0 if health else -6.0]], np.float32)
        coach = 14 in ids or 17 in ids
        vec = np.array([[1, 0, 0, 0] if coach else [0, 1, 0, 0]], np.float32)
        return [{"logits": lg, "category_logits": cat, "text_vec": vec}[n] for n in names]


@pytest.fixture
def opp_model():
    return OppModelDetector(session=StubSession(), tokenizer=tokenizer(), labels=LABELS)


def test_opp_model_finds_values_topics_and_concepts(opp_model):
    text = "Mara Lindqvist has chemotherapy today"
    spans = opp_model.find(text)
    assert [(s.type, text[s.start:s.end]) for s in spans] == [("PERSON", "Mara Lindqvist")]
    assert opp_model.topics(text) == [("special.health", pytest.approx(0.982, abs=1e-3))]
    assert opp_model.topics("the weather is nice") == []
    assert opp_model.concept_probability("session with mara", "Coachee notes", "") > 0.9
    assert opp_model.concept_probability("the weather is nice", "Coachee notes", "") < 0.1


def test_engine_uses_opp_model(opp_model):
    m = opp.Model(str(__import__("pathlib").Path(__file__).parent / "fixtures" / "northwind-coaching.opp.yaml"))
    eng = Engine(m, detectors=[RuleDetector(), opp_model])
    r = eng.check("Mara Lindqvist has chemotherapy today", "external_ai")
    classes = {f["class"] for f in r["findings"]}
    assert {"personal.name", "special.health"} <= classes and r["verdict"] == "block"
    r = eng.check("Mara Lindqvist session with notes", "internal")
    assert any(f["class"] == "org.coachee_notes" and "meaning match" in f["reason"] for f in r["findings"])
    rules_only = Engine(m).check("Mara Lindqvist has chemotherapy today", "external_ai")
    assert "personal.name" not in {f["class"] for f in rules_only["findings"]}          # only the model finds names


def test_hygiene_removes_fragments_and_bad_patterns():
    doc = opp.read(str(__import__("pathlib").Path(__file__).parent / "fixtures" / "northwind-coaching.opp.yaml"))
    doc["concepts"][0]["cues"] += ["of the", "do not share", "session with"]
    doc["terms"] += [{"term": "CEO", "class": "confidential.product", "status": "proposed"},
                     {"term": "coachmatch ai", "class": "confidential.product", "status": "proposed"}]
    doc["identifiers"].append({"id": "nulls", "label": "x", "class": "personal.record_identifier", "pattern": "null",
                               "status": "proposed"})
    clean, removed = clean_model(doc)
    reasons = {(r["value"], r["reason"]) for r in removed}
    assert ("of the", "stopwords only") in reasons and ("CEO", "generic job title") in reasons
    assert ("session with", "starts/ends with a stopword (fragment)") in reasons and ("coachmatch ai", "duplicate") in reasons
    assert any(r["value"] == "nulls" for r in removed)
    assert "do not share" in clean["concepts"][0]["cues"] and opp.validate(clean) == []


def test_unsure_topics_become_review_and_the_manifest_is_cited():
    class Unsure(StubSession):
        def run(self, names, feeds):
            out = dict(zip(names, super().run(names, feeds)))
            if 7 in feeds["input_ids"][0]:
                out["category_logits"] = np.array([[-6.0, -0.5]], np.float32)       # p = 0.38: inside the band
            return [out[n] for n in names]
    manifest = {"version": "1.0.0", "digest": "sha256:abc", "languages": ["en"], "human_reviewed": False,
                "abstain": {"low": 0.2, "high": 0.6}}
    det = OppModelDetector(session=Unsure(), tokenizer=tokenizer(), labels=LABELS, manifest=manifest)
    text = "Mara Lindqvist has chemotherapy today"
    assert det.topics(text) == [] and det.uncertain(text) == [("special.health", pytest.approx(0.378, abs=1e-3))]
    assert set(det.text_level(text)["types"]) == {"PERSON"} and "special.health" in det.text_level(text)["topics"]
    m = opp.Model(str(__import__("pathlib").Path(__file__).parent / "fixtures" / "northwind-coaching.opp.yaml"))
    eng = Engine(m, detectors=[RuleDetector(), det])
    eng.cl.topics = lambda *a, **k: []          # no cue-word hit: the model's unsure answer is all there is
    r = eng.check(text, "external_ai")
    f = next(f for f in r["findings"] if f["class"] == "special.health")
    assert f["action"] == "review" and "unsure" in f["reason"] and r["verdict"] in ("review", "block")
    assert Engine(m, detectors=[RuleDetector(), det]).check(text, "internal")["verdict"] != "review"   # allowed anyway
    card = next(d for d in r["decision"]["detectors"] if d["id"] == "opp-model")
    assert card["version"] == "1.0.0" and card["digest"] == "sha256:abc" and card["human_reviewed"] is False
