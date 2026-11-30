# Contributing to OPP Engine

Thank you for helping build the Open Privacy Protocol. This repository holds connectors, the privacy-model generator, the review report and the query engine (MCP and HTTP).
Issues, pull requests, reviews and documentation are all welcome.

## Ground rules

- **Never put real personal data or real secrets** in code, tests, fixtures, issues or pull
  requests. Use obviously fictional values (`jane@example.com`, `CE-123456`).
- **Security problems go to [SECURITY.md](SECURITY.md)**, not to public issues.
- Open an issue before starting a large change, so we can agree on the approach first.
- Be kind. This project follows the [Code of Conduct](CODE_OF_CONDUCT.md).

## Development setup

```bash
python -m venv .venv && . .venv/bin/activate
pip install -e ../open-privacy-protocol -e ".[test]"
pytest
```

## Adding a connector or detector

- Connectors live in `src/opp_engine/connectors.py`. A connector yields datasets with field names,
  types and sampled values; values must stay in memory and never be logged.
- Detectors implement the interface in `src/opp_engine/detect.py` (see [docs/detectors.md](docs/detectors.md)).
- Add tests with synthetic data only (`tests/sample_data.py` shows how).

## Pull requests

- Keep each pull request focused on one change, with tests and documentation updated alongside it.
- Explain *why* in the description; the diff shows *what*.
- All checks must pass before review.
- By contributing, you agree that your contribution is licensed under the
  [Apache License, Version 2.0](LICENSE).

## Where to start

Issues labelled `good first issue` are a good entry point. Questions are welcome as issues too.
