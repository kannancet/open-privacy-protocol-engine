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

## Privet Sense

[Privet Sense](https://github.com/kannancet/privet-sense) is the project's open-weight model. One
release folder (`model.onnx`, `tokenizer.json`, `labels.json`) gives three things:

- **Values:** names, organizations, addresses, locations, dates of birth, ID numbers, usernames and
  secrets in free text.
- **Topics:** a probability for each Privet topic class (`confidential.*` and the GDPR special
  categories `special.*`), even without cue words.
- **Meaning match:** a text vector that matches an organization's own concepts by their
  description. Used only when the release's `labels.json` marks `text_vec` as `ready`.

```bash
pip install "privet-kit[sense]"
privet-kit generate postgresql://reader@db/crm --name acme --org Acme --sense ./privet-sense-v1
privet-kit serve acme.privet.yaml --mcp --sense ./privet-sense-v1      # or PRIVET_SENSE_MODEL=...
```
