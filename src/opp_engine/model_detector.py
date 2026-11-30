"""OPP Model detector: the open-weight model as a OPP Engine detector.

A OPP Model release is a folder with `model.onnx`, `tokenizer.json` and `labels.json`. The model reads
`input_ids` and `attention_mask` and returns:
  logits          [batch, seq, labels]   BIO tags for private values (PERSON, ORG, ADDRESS, ...)
  category_logits [batch, classes]       OPP topic classes (labels.json `categories`, e.g. special.health)
  text_vec        [batch, 256]           a text embedding; an organization's concepts are matched by cosine

Long texts are read in windows of 512 tokens with 64 tokens of overlap, as in training. Needs the
`model` extra: onnxruntime, tokenizers, numpy.

  pip install "open-privacy-protocol-engine[model]"
  opp-engine generate ... --opp-model ./opp-model-v1
"""
import json
import math
from pathlib import Path

from .detect import Span

MAX_LEN, OVERLAP = 512, 64


class OppModelDetector:
    name = "opp-model"

    def __init__(self, model_dir=None, threads=4, session=None, tokenizer=None, labels=None):
        if model_dir is not None:
            d = Path(model_dir)
            labels = labels or json.loads((d / "labels.json").read_text())
            if tokenizer is None:
                from tokenizers import Tokenizer
                tokenizer = Tokenizer.from_file(str(d / "tokenizer.json"))
            if session is None:
                import onnxruntime as ort
                so = ort.SessionOptions()
                so.intra_op_num_threads = threads
                so.log_severity_level = 3
                session = ort.InferenceSession(str(d / "model.onnx"), so, providers=["CPUExecutionProvider"])
        if session is None or tokenizer is None or labels is None:
            raise ValueError("give a model folder, or a session, a tokenizer and labels")
        self.session, self.tok, self.labels = session, tokenizer, labels
        self.tok.no_truncation()
        self.tok.no_padding()
        e = self.tok.encode("", add_special_tokens=True).ids
        self.prefix, self.suffix = e[:1], e[1:]
        self.id2label = {int(k): v for k, v in labels["id2label"].items()}
        self.categories = list(labels.get("categories", []))
        tv = labels.get("text_vec") or {}
        self.calibration = {"a": tv["a"], "b": tv["b"]} if tv.get("a") is not None and tv.get("b") is not None else None
        self.concepts_ready = tv.get("status") == "ready" and self.calibration is not None
        self.prefix_text = tv.get("description_prefix", "category: ")
        self._cache = {}

    # ---------------------------------------------------------------- running the model
    def _run(self, text):
        """(per-token logits, offsets, category probs (max over windows), text vectors per window), cached."""
        if text in self._cache:
            return self._cache[text]
        import numpy as np
        enc = self.tok.encode(text, add_special_tokens=False)
        ids, offs = enc.ids, enc.offsets
        body = MAX_LEN - len(self.prefix) - len(self.suffix)
        wins, s = [], 0
        while True:
            e = min(s + body, len(ids))
            wins.append((s, e))
            if e >= len(ids):
                break
            s += body - OVERLAP
        n = len(ids)
        best = [-1] * n
        tok_logits = [None] * n
        cats, vecs = [], []
        for (s, e) in wins:
            x = np.array([self.prefix + ids[s:e] + self.suffix], dtype=np.int64)
            lg, cl, tv = self.session.run(["logits", "category_logits", "text_vec"],
                                          {"input_ids": x, "attention_mask": np.ones_like(x)})
            lg = lg[0][len(self.prefix):len(self.prefix) + (e - s)]
            cats.append(cl[0])
            vecs.append(tv[0])
            for k in range(e - s):
                margin = min(k, (e - s) - 1 - k) if len(wins) > 1 else 0
                if margin > best[s + k]:
                    best[s + k] = margin
                    tok_logits[s + k] = lg[k]
        probs = 1 / (1 + np.exp(-np.max(np.array(cats), axis=0))) if cats else np.zeros(len(self.categories))
        out = (tok_logits, offs, probs, np.array(vecs, dtype=np.float32))
        if len(self._cache) >= 8:
            self._cache.pop(next(iter(self._cache)))
        self._cache[text] = out
        return out

    # ---------------------------------------------------------------- detector interface
    def find(self, text):
        if not text.strip():
            return []
        import numpy as np
        logits, offs, _, _ = self._run(text)
        spans, cur = [], None
        for (ts, te), lg in zip(offs, logits):
            if te <= ts or lg is None:
                continue
            i = int(np.argmax(lg))
            tag = self.id2label[i]
            p = float(np.exp(lg[i] - np.max(lg)) / np.sum(np.exp(lg - np.max(lg))))
            if tag == "O":
                if cur:
                    spans.append(cur)
                cur = None
                continue
            bi, typ = tag.split("-", 1)
            if bi == "B" or cur is None or cur[2] != typ:
                if cur:
                    spans.append(cur)
                cur = [ts, te, typ, [p]]
            else:
                cur[1] = te
                cur[3].append(p)
        if cur:
            spans.append(cur)
        out = []
        for s, e, typ, ps in spans:
            while s < e and text[s].isspace():
                s += 1
            while e > s and text[e - 1].isspace():
                e -= 1
            if e > s:
                out.append(Span(typ, s, e, round(sum(ps) / len(ps), 4), self.name))
        return out

    def topics(self, text, threshold=0.5):
        """[(OPP class, probability)] for topic classes at or above the threshold."""
        if not text.strip():
            return []
        _, _, probs, _ = self._run(text)
        return [(c, round(float(p), 4)) for c, p in zip(self.categories, probs) if p >= threshold]

    def embed(self, text):
        _, _, _, vecs = self._run(text)
        return vecs

    def concept_probability(self, text, label, description):
        """Calibrated probability that `text` is about the concept, or None when the release's text_vec is not ready."""
        if not self.concepts_ready or not text.strip():
            return None
        q = self.embed(f"{self.prefix_text}{label}. {description}" if description else f"{self.prefix_text}{label}")[0]
        cos = float((self.embed(text) @ q).max())
        return 1 / (1 + math.exp(-(self.calibration["a"] * cos + self.calibration["b"])))
