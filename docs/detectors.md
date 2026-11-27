# Detectors

Built-in rules (`privet_kit.detect.RuleDetector`) find values with a fixed shape: emails, phone
numbers, IBANs (mod-97 checked), payment cards (Luhn checked), IP and MAC addresses, US social
security numbers, API keys with known prefixes, private keys, JSON web tokens and `key=value`
secrets. Topic classes are found from the catalog's cue phrases and the model's concept cues.

Names, addresses, organizations and free-text meaning need a machine-learning model. Any object
with a `name` and a `find(text) -> [Span]` method is a detector:

```python
from privet_kit.detect import RuleDetector, Span
from privet_kit.engine import Engine

class MyNer:
    name = "my-ner"
    def find(self, text):
        for start, end, label in my_model(text):          # label: PERSON, ADDRESS, ORG, ...
            yield Span(label, start, end, score=0.9, detector=self.name)

engine = Engine(model, detectors=[RuleDetector(), MyNer()])
```

Span types map to classes through the catalog's `hints.value_types`. The same detectors are used by
the generator (`privet_kit.generate.Classifier(detectors=...)`), so a model that finds names in
prompts also finds name columns whose headers say nothing.

Yoshida-Rachel's on-device PII model (ONNX: `input_ids`, `attention_mask` → `logits`,
`category_logits`, `text_vec`) is planned as an optional detector package.
