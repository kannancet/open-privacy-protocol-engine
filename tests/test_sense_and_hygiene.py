"""Privet Sense adapter (with a stub model, so no download is needed) and hygiene."""
import numpy as np
import pytest

import privet
from privet_kit.detect import RuleDetector
from privet_kit.engine import Engine
from privet_kit.hygiene import clean_model
from privet_kit.sense import SenseDetector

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
def sense():
    return SenseDetector(session=StubSession(), tokenizer=tokenizer(), labels=LABELS)


def test_sense_finds_values_topics_and_concepts(sense):
    text = "Mara Lindqvist has chemotherapy today"
    spans = sense.find(text)
    assert [(s.type, text[s.start:s.end]) for s in spans] == [("PERSON", "Mara Lindqvist")]
    assert sense.topics(text) == [("special.health", pytest.approx(0.982, abs=1e-3))]
    assert sense.topics("the weather is nice") == []
    assert sense.concept_probability("session with mara", "Coachee notes", "") > 0.9
    assert sense.concept_probability("the weather is nice", "Coachee notes", "") < 0.1


def test_engine_uses_sense(sense):
    m = privet.Model("../privet/examples/northwind-coaching.privet.yaml")
    eng = Engine(m, detectors=[RuleDetector(), sense])
    r = eng.check("Mara Lindqvist has chemotherapy today", "external_ai")
    classes = {f["class"] for f in r["findings"]}
    assert {"personal.name", "special.health"} <= classes and r["verdict"] == "block"
    r = eng.check("Mara Lindqvist session with notes", "internal")
    assert any(f["class"] == "org.coachee_notes" and "meaning match" in f["reason"] for f in r["findings"])
    rules_only = Engine(m).check("Mara Lindqvist has chemotherapy today", "external_ai")
    assert "personal.name" not in {f["class"] for f in rules_only["findings"]}          # only the model finds names


def test_hygiene_removes_fragments_and_bad_patterns():
    doc = privet.read("../privet/examples/northwind-coaching.privet.yaml")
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
    assert "do not share" in clean["concepts"][0]["cues"] and privet.validate(clean) == []
