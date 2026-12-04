# Detectors

Built-in rules (`opp_engine.detect.RuleDetector`) find values with a fixed shape: emails, phone
numbers, IBANs (mod-97 checked), payment cards (Luhn checked), IP and MAC addresses, US social
security numbers, API keys with known prefixes, private keys, JSON web tokens and `key=value`
secrets. Topic classes are found from the catalog's cue phrases and the model's concept cues.

Names, addresses, organizations and free-text meaning need a machine-learning model. Any object
with a `name` and a `find(text) -> [Span]` method is a detector:

```python
from opp_engine.detect import RuleDetector, Span
from opp_engine.engine import Engine

class MyNer:
    name = "my-ner"
    def find(self, text):
        for start, end, label in my_model(text):          # label: PERSON, ADDRESS, ORG, ...
            yield Span(label, start, end, score=0.9, detector=self.name)

engine = Engine(model, detectors=[RuleDetector(), MyNer()])
```

Span types map to classes through the catalog's `hints.value_types`. The same detectors are used by
the generator (`opp_engine.generate.Classifier(detectors=...)`), so a model that finds names in
prompts also finds name columns whose headers say nothing.

## OPP Model

[OPP Model](https://github.com/kannancet/open-privacy-protocol-model) is the project's open-weight model. One
release folder (`model.onnx`, `tokenizer.json`, `labels.json`) gives three things:

- **Values:** names, organizations, addresses, locations, dates of birth, ID numbers, usernames and
  secrets in free text.
- **Topics:** a probability for each OPP topic class (`confidential.*` and the GDPR special
  categories `special.*`), even without cue words.
- **Meaning match:** a text vector that matches an organization's own concepts by their
  description. Used only when the release's `labels.json` marks `text_vec` as `ready`.

Releases are published on Hugging Face as [`tiny-bubble-company/opp-model`](https://huggingface.co/tiny-bubble-company/opp-model),
one tag per version. `pip install open-privacy-protocol-engine` installs the model runtime (ONNX Runtime,
tokenizers, NumPy); the model itself is downloaded on first use, because pip cannot run code at install
time. `opp-engine generate` then uses it automatically:

```bash
pip install "open-privacy-protocol-engine[postgres]"
opp-engine generate postgresql://reader@db/crm --name acme --org Acme   # downloads OPP Model once, then uses it
opp-engine model pull                  # or download it ahead of time (container images, offline machines)
opp-engine model info                  # version, cache folder and the release's acceptance results
```

- **Version:** each engine release pins a model release and ships its SHA-256 digests, so a file
  changed on the Hub is refused. `OPP_MODEL_REVISION=v2` (or `opp-engine model pull --revision v2`)
  uses another release, checked against that release's own `SHA256SUMS`.
- **Cache:** `$OPP_MODEL_HOME`, else `$XDG_CACHE_HOME/opp-engine/models`, else `~/.cache/opp-engine/models`.
  After the first download the engine works offline.
- **Off or elsewhere:** `--no-opp-model` or `OPP_MODEL=off` runs on rules only; `--opp-model ./folder`
  (or `OPP_MODEL=./folder`) uses a release folder you manage. `HF_ENDPOINT` points at a mirror.
- **Offline first run:** if the model cannot be downloaded, `generate` says so and continues with the
  rule detectors.
- **`check`, `explain` and `serve`** use the model only when asked (`--opp-model auto`, a folder, or
  `OPP_MODEL`), so a decision point never changes behaviour because a download happened.

Every class the model finds is written as `proposed`, like every other finding, so a person reviews it
before it is certified.
