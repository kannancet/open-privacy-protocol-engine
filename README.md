# Privet Kit

**Part of Apache Privet. Generate a [Privet](https://github.com/kannancet/privet) privacy model from any data
source, and serve it to agents so they know what is confidential before they share it.**

```
 databases, files,      privet-kit generate      acme.privet.yaml      privet-kit serve      agents
 documents, web pages  ─────────────────────►   (review, certify)   ────────────────────►  (MCP / HTTP)
```

- **Connect anything**: any SQLAlchemy database URL (PostgreSQL, MySQL, SQL Server, Oracle, SQLite,
  Snowflake, BigQuery, ... with its driver), CSV, TSV, JSON, JSON Lines and Parquet files,
  text, Markdown, HTML, PDF and Word documents, folders, and web pages.
- **Generate**: every column is classified against the Privet baseline catalog from its name and its
  sampled values; text columns and documents get topic classes (health data, HR matters, internal
  financials, ...); ID columns get their format (`CE-[0-9]{6}`). Each entry carries its evidence and
  starts `proposed`. Sampled values stay in memory: **nothing in the model, the report or the logs
  contains a data value.**
- **Better with Privet Sense**: with the open-weight model installed (`--sense`), names, addresses and
  confidential topics are found in free text and headerless columns, and concepts match by meaning.
- **Industry presets**: `--industry 622110` (a NAICS code) or `--industry healthcare` lists the
  classes that industry usually holds and were not found.
- **Hygiene**: cues, terms and identifier patterns that would match ordinary text are removed and
  reported.
- **Review**: a Markdown report lists what to check. Certified entries survive the next run
  (`--merge`).
- **Serve**: the query engine answers `check` (verdict, findings, safe content), `explain` and
  `list_classes` over MCP or a REST API. Run it next to the agent.

## Quick start

```bash
pip install -e ../privet -e ".[server,mcp,documents]"

python tests/sample_data.py demo            # synthetic CRM database, exports and documents
privet-kit generate sqlite:///demo/crm.db demo/exports demo/docs \
    --name northwind --org "Northwind (fictional)" -o northwind.privet.yaml --report review.md

privet-kit check northwind.privet.yaml --dest external_ai "Email jane@acme.example about CE-123456"
privet-kit serve northwind.privet.yaml --mcp              # for Claude Desktop, Cursor, any MCP client
privet-kit serve northwind.privet.yaml --http 127.0.0.1:8765
```

Use a read-only database account. Connection strings are never written into the model; only the
host and database name are kept.

Docs: [connecting agents](docs/agents.md) · [detectors and Privet Sense](docs/detectors.md) ·
[Privet specification](https://github.com/kannancet/privet/blob/main/spec/spec.md)

## Status

`0.1.0.dev0`, alongside Privet `0.1.0.dev0`. Part of Privet, intended for the Apache Software Foundation Incubator; not yet an Apache project.

## License

Apache License 2.0.
