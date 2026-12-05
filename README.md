<p align="center">
  <a href="https://openprivacyprotocol.com/engine/">
    <picture>
      <source media="(prefers-color-scheme: dark)" srcset="assets/brand/logo-transparent-white.png">
      <img src="assets/brand/logo-transparent-dark.png" alt="Open Privacy Protocol" width="440">
    </picture>
  </a>
</p>

<h3 align="center">OPP Engine</h3>

<p align="center"><b>The privacy context layer for AI</b></p>

<p align="center">
  <a href="LICENSE"><img alt="License: Apache-2.0" src="https://img.shields.io/badge/license-Apache--2.0-5689F5?style=flat-square"></a>
  <a href="https://github.com/kannancet/open-privacy-protocol"><img alt="OPP 0.2.0.dev0" src="https://img.shields.io/badge/OPP-0.2.0.dev0-8964F4?style=flat-square"></a>
  <img alt="MCP server" src="https://img.shields.io/badge/MCP-server-4C5FD7?style=flat-square">
  <img alt="Python 3.10+" src="https://img.shields.io/badge/python-3.10%2B-0B1025?style=flat-square&logo=python&logoColor=white">
  <img alt="Docker" src="https://img.shields.io/badge/docker-ready-0B1025?style=flat-square&logo=docker&logoColor=white">
</p>

<p align="center">
  <a href="https://openprivacyprotocol.com/engine/"><b>Documentation</b></a> ·
  <a href="#quick-start"><b>Quick start</b></a> ·
  <a href="docs/agents.md"><b>Connect agents</b></a> ·
  <a href="docs/detectors.md"><b>Detectors</b></a> ·
  <a href="https://github.com/kannancet/open-privacy-protocol/blob/main/spec/spec.md"><b>Specification</b></a>
</p>


<!-- opp-nav:start -->
<p align="center">
  <a href="https://openprivacyprotocol.com/">openprivacyprotocol.com</a> &nbsp;·&nbsp; <a href="https://openprivacyprotocol.com/guide/"><b>Step-by-step guide</b></a> &nbsp;|&nbsp; <a href="https://github.com/kannancet/open-privacy-protocol">OPP Spec</a> &nbsp;·&nbsp; <b>OPP Engine</b> &nbsp;·&nbsp; <a href="https://github.com/kannancet/open-privacy-protocol-model">OPP Model</a> &nbsp;·&nbsp; <a href="https://github.com/kannancet/opp-python">OPP for Python</a> &nbsp;·&nbsp; <a href="https://github.com/kannancet/opp-js">OPP for JavaScript</a>
</p>
<!-- opp-nav:end -->

---

**OPP Engine** is the reference toolkit of the [Open Privacy Protocol](https://github.com/kannancet/open-privacy-protocol),
the privacy context layer for AI.
It connects to an organization's databases, files, documents and web pages, writes a draft
**privacy model** describing what in them is private or confidential, and serves that model to
agents so they can check content *before* they share it. Since OPP 0.2 a check also knows *how* the
destination will process the content (an ordinary API, a confidential enclave, encrypted inference, a
local model), and answers with a decision that names the obligations the sender must fulfil.

```
 databases, files,       scan        acme.scan.yaml     generate      acme.opp.yaml      serve       agents
 documents, web pages  ─────────►  (everything read)  ───────────►  (view, certify)  ───────────►  (MCP / HTTP)
```

Everything runs on your own infrastructure. **No data value is ever written into the model, the
review report or the logs.**

## Start here

OPP Engine is the tool you run in every step below. Follow the **[step-by-step guide](https://openprivacyprotocol.com/guide/)**; each step ends with a check that it worked.

| Step | |
|---|---|
| 1 | [Install](https://openprivacyprotocol.com/guide/install/) |
| 2 | [Connect your data](https://openprivacyprotocol.com/guide/connect/) |
| 3 | [Generate the privacy model](https://openprivacyprotocol.com/guide/generate/) |
| 4 | [Review and customize](https://openprivacyprotocol.com/guide/customize/) |
| 5 | [Test decisions](https://openprivacyprotocol.com/guide/test/) |
| 6 | [Serve to agents over MCP](https://openprivacyprotocol.com/guide/mcp/) |
| 7 | [Deploy as a service](https://openprivacyprotocol.com/guide/deploy/) |

New to the ideas? Read [Core concepts](https://openprivacyprotocol.com/get-started/concepts/). Want a five-minute try on example data first? See [Get started](https://openprivacyprotocol.com/get-started/).

## Features

| | |
|---|---|
| **Connect anything** | Any SQLAlchemy database URL (PostgreSQL, MySQL, SQL Server, Oracle, SQLite, Snowflake, BigQuery and more with their drivers); MongoDB and MongoDB Atlas (`mongodb://`, `mongodb+srv://`, with the `[mongodb]` extra), nested fields included; CSV, TSV, JSON, JSON Lines and Parquet files; text, Markdown, HTML, PDF and Word documents; folders and web pages |
| **Generate** | Every column is classified against the OPP baseline catalog from its name and sampled values; text columns and documents get topic classes (health data, HR matters, internal financials); ID columns get their format (`CE-[0-9]{6}`). Each entry carries its evidence and starts `proposed` |
| **Better with OPP Model** | With the open-weight [OPP Model](https://github.com/kannancet/open-privacy-protocol-model) (downloaded from Hugging Face on first use and applied automatically by `scan` and `generate`), names, addresses and confidential topics are found in free text and headerless columns, and the organization's own concepts match by meaning |
| **Industry presets** | `--industry 622110` (a NAICS code) or `--industry healthcare` lists the classes that industry usually holds and were not found |
| **Hygiene** | Cues, terms and identifier patterns that would match ordinary text are removed and reported |
| **Only what matters** | `generate` writes the model out of the scan: the fields and documents where private or confidential data was found, not a copy of the database schema |
| **Overview on top** | The model opens with a description, the industry, the laws and standards that name the data, and for every kind of data its sensitivity, handling, allowed destinations, risk score and clauses |
| **One source at a time** | `scan` adds to what was scanned before: sources not named again stay as they are, a source named again is read afresh, `sources` lists them and `remove` takes one out |
| **Human review** | `view` opens the model in the browser to read, edit and certify; certified entries survive the next scan and generate |
| **Serve** | The query engine answers `overview` (what kinds of data there are and what to do with each), `check` (verdict, findings, safe content), `explain` and `list_classes` over MCP or a REST API |

## Quick start

```bash
pip install "open-privacy-protocol-engine[server,mcp]"

python tests/sample_data.py demo            # a synthetic CRM database, exports and documents
opp-engine scan sqlite:///demo/crm.db demo/docs --org "Acme Coaching (fictional)" --name acme   # reads into acme.scan.yaml
opp-engine scan demo/exports                # scan more, as often as you like
opp-engine generate                         # writes the privacy model, acme.opp.yaml
opp-engine view                             # review and edit it in the browser
opp-engine sources                          # what has been scanned
opp-engine remove exports                   # take a source out again

opp-engine check acme.opp.yaml --dest external_ai "Email jane@example.com about CE-123456"
opp-engine serve acme.opp.yaml --mcp                     # for any MCP client
opp-engine serve acme.opp.yaml --http 127.0.0.1:8765      # REST API
```

Three steps, three files to know:

| Step | Command | What it does |
|---|---|---|
| 1 | `opp-engine scan SOURCE...` | Reads sources into `NAME.scan.yaml`: everything it saw, every table and field. Run it once per source or with several. |
| 2 | `opp-engine generate` | Writes `NAME.opp.yaml`, the privacy model: only what is private or confidential, with the overview on top. Add `--industry healthcare` and `--frameworks gdpr,hipaa` to say which apply; the choice is remembered. |
| 3 | `opp-engine view` | Opens the model in the browser: the overview, the tree, the version machines get, and the YAML, all editable. |

Run `generate` again after scanning more: what a reviewer certified or changed in the model is kept.

A source is a database URL, a file, a folder or a web page:

```bash
opp-engine scan postgres://reader@db.internal/crm     # asks for the password, hidden; it is not stored
opp-engine scan env:CRM_URL                           # or take the whole URL from an environment variable
```

Use a read-only database account. Connection strings are never written into the model; only the
host and database name are kept. `scan` reads with the rule detectors and
[OPP Model](https://huggingface.co/tiny-bubble-company/opp-model), which is downloaded from Hugging Face
once, verified, and then used from the local cache (`opp-engine model info` shows where). The model
records which detectors read it under `provenance.notes`.

To work with a Hub, enroll the machine once with the link the Hub shows, then `sync` whenever the
model is ready:

```bash
opp-engine enroll https://hub.example/connect/hub_model_...   # once; the link works one time
opp-engine scan postgres://reader@db.internal/crm             # no --org needed: the Hub says whose model it is
opp-engine generate                                           # write the model
opp-engine sync                                               # sends the model as the Hub's draft
```

`enroll` trades the link for this machine's own credential, kept in `~/.config/opp-engine/hub.json`
(readable by you only). It can send privacy model drafts and nothing else, and an admin can remove
the machine on the Hub. `sync` does not overwrite a draft someone edited on the Hub since your last
sync unless you add `--force`. `opp-engine enroll` without a link shows the enrollment and
`opp-engine unenroll` ends it. For CI, `opp-engine send LINK` and `scan SOURCE --hub LINK` still send
with a one-day link and keep nothing on the machine.

`opp-engine generate SOURCE... --name N --org O -o FILE` scans the sources named and writes the model
in one go, for scripts that rebuild it from scratch.

### What the model says on top

```yaml
description: 'Privacy model of Acme: 21 kinds of private or confidential data, found in 3 sources ...'
extensions:
- vendor_name: opp-engine
  data:
    overview:
      industry: {id: healthcare, label: Healthcare, basis: set when the model was generated}
      frameworks:
      - {id: gdpr, title: Regulation (EU) 2016/679 (General Data Protection Regulation), data_types: 14}
      data_types:
      - class: special.health
        label: Health data
        sensitivity: restricted
        handling: block
        destinations: {internal: block, partner: block, external_ai: block, public: block}
        risk: {score: 91, level: critical}
        found_in: {fields: 1, sources: [crm_db]}
        review: proposed
        frameworks:
        - id: gdpr
          clauses:
          - clause: Art. 9(1)
            summary: Prohibits processing of special categories ... unless an exception in Art. 9(2) applies.
```

The overview is worked out of the model and the catalog every time the model is generated or saved
in `view`; change the model, not the overview. Clause summaries are in plain words, not the legal
text. It sits under `extensions` because the OPP 0.2 schema has no keys for it yet. Agents get the
same overview from the `overview` tool over MCP and `GET /v1/overview`.

### Two versions of the model

The full model says where your private data is: sources, tables, fields and the evidence for each
class. Reviewers need that. Something that only applies the rules does not, and should not carry it.

```bash
opp-engine profiles                                                   # what each version holds
opp-engine export --profile enforcement -o acme.enforcement.opp.yaml   # the one to distribute
```

The `enforcement` version keeps the classes found, your concepts, identifier formats, terms and
rules, and leaves out source, table and field names, evidence and reviewers. It is a valid model
that gives the same decisions for content. Terms and identifier formats stay in it, because text is
matched against them; a scan names an identifier after the field it was found in, so rename it in
the model if that name says too much. A Hub does this itself: `sync` sends it the full model, and it sends machines
the enforcement version.

### Review the model in the browser

```bash
opp-engine view                # the model in this folder
opp-engine view --read-only    # look, do not change
```

Opens the privacy model as a tree you can search and edit: click a value to change it, certify what a
scan proposed (one entry, a table or a whole source at a time), add, duplicate and remove entries,
or edit the YAML. A switch shows the full model or the version machines get. Every edit is checked
against the OPP schema, and nothing is written until you save. The page is served on this machine
only (`127.0.0.1`), needs the key in the address the command prints, and loads nothing over the
network. Press Ctrl+C to stop it; then `opp-engine sync` sends the reviewed model to your Hub.

### Connect an agent over MCP

```json
{
  "mcpServers": {
    "opp": {
      "command": "opp-engine",
      "args": ["serve", "/path/to/acme.opp.yaml", "--mcp"]
    }
  }
}
```

Then tell the agent: *"Before sending data outside the system it came from, call `check`. Send
`safe_content` instead of the original. If the verdict is `block` or `review`, do not send."*
See [docs/agents.md](docs/agents.md) for the REST API and tool reference.

### Docker

```bash
docker build -t opp-engine .
docker run --rm -p 8765:8765 -v "$PWD/acme.opp.yaml:/model.opp.yaml" -e OPP_TOKEN=change-me opp-engine
```

## Protection-aware checks (OPP 0.2)

Give the engine a destination registry and it resolves the service and its mode itself. A caller names a
registry id and a mode; it cannot describe a mode or grant itself a purpose.

```bash
opp-engine serve acme.opp.yaml --http 127.0.0.1:8765 \
    --destinations acme.destinations.yaml --allow-purpose medical_analysis --decision-log decisions.jsonl
```

```bash
curl -s localhost:8765/v1/check -H "Authorization: Bearer $OPP_TOKEN" -H "Content-Type: application/json" -d '{
  "content": "Summarise the oncology file.", "destination": "hosted-llm", "mode": "confidential",
  "purpose": "medical_analysis", "obligations_supported": true}'
```

The answer keeps `verdict`, `findings` and `safe_content`, and adds `decision`: an id and expiry, the
destination, mode, mechanism and assurance that were used, whether the purpose was authorised, digests of
the privacy model, the registry and the checked content, the rules that applied, the `obligations`, and
the detectors that looked at the content.

- **Obligations are part of the answer.** `allow` with `enforce_mode` means "only through this mode". A
  caller that does not send `obligations_supported: true` gets `review` instead of a conditional `allow`.
- **Check the output too.** An answer that came back over an encrypted route is plaintext again. Check it
  against where it goes next (`"stage": "output"`, or `"tool_call"` for an agent's next call).
- **Evidence expires.** A mode whose approval or attestation has expired no longer satisfies a rule.
- **The decision log holds no content.** One JSON line per decision with counts per class, no values and
  no offsets.

The engine decides. Something else has to enforce: a gateway, a proxy or the application that sends the
content. A check that an agent may skip is advice.

### Security defaults

- `serve --http` refuses a non-loopback address without a bearer token (`OPP_TOKEN`) unless `--insecure`.
- `serve --mcp streamable-http|sse` has no caller authentication; it needs `--insecure` and belongs behind
  an authenticating proxy. `--mcp` (stdio) is unaffected.
- The HTTP access log is off, and `POST /v1/explain` keeps the value you ask about out of the URL.
- A purpose is authorised per engine instance (`--allow-purpose`). Per-caller identities are not
  implemented yet; run one instance per trust domain.

## Documentation

- [Connecting data sources](docs/data-sources.md): SQL and NoSQL databases, files, folders and web pages, with install and URL examples
- [Connecting agents](docs/agents.md): MCP tools, REST endpoints, system-prompt guidance
- [Detectors and OPP Model](docs/detectors.md): built-in rules, custom detectors, the open-weight model
- [OPP specification](https://github.com/kannancet/open-privacy-protocol/blob/main/spec/spec.md): the document kinds this engine reads and writes
- [Website](https://openprivacyprotocol.com/engine/)

## Status

`0.1.0.dev0`, tracking OPP `0.1.0.dev0`. Interfaces may change before `0.1.0`.


<!-- opp-project:start -->
## One project, five repositories

Open Privacy Protocol is developed as a set of repositories that version together. This repository implements the standard: it reads and writes the documents defined in the spec, and uses the model as an optional detector.

| Part | Repository | What it is | Docs |
|---|---|---|---|
| **OPP Spec** | [`open-privacy-protocol`](https://github.com/kannancet/open-privacy-protocol) | The standard: specification, JSON Schemas, baseline catalog, industry presets, reference validator | [Docs](https://openprivacyprotocol.com/spec/) |
| **OPP Engine** | [`open-privacy-protocol-engine`](https://github.com/kannancet/open-privacy-protocol-engine) **(this repository)** | Generates a privacy model from your sources and serves it to agents over MCP and HTTP | [Docs](https://openprivacyprotocol.com/engine/) |
| **OPP Model** | [`open-privacy-protocol-model`](https://github.com/kannancet/open-privacy-protocol-model) | Open-weight model that finds private values and confidential topics in text, on CPU | [Docs](https://openprivacyprotocol.com/model/) |
| **OPP for Python** | [`opp-python`](https://github.com/kannancet/opp-python) | `pip install open-privacy-protocol`: validate models, resolve rules, call the engine | [Docs](https://openprivacyprotocol.com/get-started/) |
| **OPP for JavaScript** | [`opp-js`](https://github.com/kannancet/opp-js) | `npm install open-privacy-protocol`: the same API for Node.js, Bun and Deno | [Docs](https://openprivacyprotocol.com/get-started/) |

```
  your sources ──► OPP Engine ──► acme.opp.yaml ──► OPP Engine ──► any agent
                   generate       (OPP Spec)        serve          MCP / HTTP
                       ▲                               ▲
                       └────────── OPP Model ──────────┘
```

Website and documentation: **[openprivacyprotocol.com](https://openprivacyprotocol.com/)**
<!-- opp-project:end -->

## Contributing

Contributions are welcome: connectors, detectors, tests and documentation. Read
[CONTRIBUTING.md](CONTRIBUTING.md), report security problems as described in
[SECURITY.md](SECURITY.md), and follow the [Code of Conduct](CODE_OF_CONDUCT.md).

## License

Licensed under the [Apache License, Version 2.0](LICENSE). Part of the Open Privacy Protocol
project.
