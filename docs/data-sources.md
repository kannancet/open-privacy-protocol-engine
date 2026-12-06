# Connecting data sources

`opp-engine scan` reads one or more sources, samples their values in memory, and writes what it saw into
`<name>.scan.yaml`, or adds to the scan that is already in the folder. `opp-engine generate` then writes
the privacy model, `<name>.opp.yaml`, out of everything scanned. Pass any mix of database URLs, files,
folders and web pages:

```bash
opp-engine scan <source> [<source> ...]
```

The first scan asks for the organization name (or takes `--org "Acme"`). Later scans need only the
source. Then:

```bash
opp-engine generate     # write the privacy model
opp-engine view         # review and edit it in the browser
```

| Command | What it does |
|---|---|
| `opp-engine scan SOURCE...` | Reads the sources into the scan file: every table and field it saw. Sources scanned before and not named again stay as they are; a source named again is read afresh. |
| `opp-engine generate` | Writes the privacy model out of the scan. Keeps the fields and documents where private or confidential data was found and leaves the rest out. Puts on top a description, the industry (`--industry`), the laws and standards that name the data (`--frameworks gdpr,hipaa` to choose), and for every kind of data its sensitivity, handling, allowed destinations, risk score and clauses. Certified entries, concepts, terms and rules in the model are kept. |
| `opp-engine sources` | Lists the sources scanned, with what was found in each (`--json` for scripts). |
| `opp-engine remove ID...` | Takes sources out of the scan and the model, by id or locator. Identifier formats only they used go with them, unless certified. |
| `opp-engine enroll LINK` | Connects this machine to a Hub, once, with the link the Hub shows. Keeps a credential that can only send drafts; `opp-engine unenroll` ends it. |
| `opp-engine sync` | Sends the model to the Hub this machine is enrolled with, as a draft. A draft edited on the Hub since the last sync is not replaced without `--force`. |
| `opp-engine send LINK` | Sends the model to a Hub as a draft without enrolling, for CI. `scan ... --hub LINK` does both in one go. |
| `opp-engine profiles` | Lists the versions of the model that can be served and what each holds: `full` for review, `enforcement` for machines. |
| `opp-engine export --profile enforcement -o FILE` | Writes the enforcement version: classes found, vocabulary and rules, with no source, table or field names and no evidence. A valid model with the same decisions for content. |
| `opp-engine view` | Opens the model in your browser, starting with the overview by kind of data, and as a tree you can search and edit: change values, certify what was proposed, add and remove entries, or edit the YAML. Shows the full model and the version machines get. Edits are checked against the schema and saved to the file. Served on this machine only. |

The commands work on the `.opp.yaml` in the current folder and the `.scan.yaml` next to it; name another model with `--model FILE`. The file is
rewritten in a fixed layout, so comments added by hand are not kept.

**Before you start**

- Use a **read-only** account. The engine only runs `SELECT` / find queries with a row limit.
- Credentials and connection options are **never written** into the model: only the scheme, host, port
  and database name are kept (`postgresql://db.internal:5432/crm`).
- Values are sampled (200 rows or documents per table by default, `--sample N` to change) and used only
  for classification. No value is ever written into the model, the report or the logs.
- Leave the password out of the URL. At a terminal the engine asks for it with hidden input, uses it
  for the connection and forgets it. In scripts, put the whole URL in an environment variable and name
  it with `env:`:

```bash
opp-engine scan postgres://reader@db.internal/crm      # asks: Password for reader@db.internal
export CRM_URL='postgres://readonly:••••@db.internal:5432/crm'
opp-engine scan env:CRM_URL                            # for CI
```

`opp-engine generate SOURCE... --name N --org O -o FILE` writes a whole model from the sources named
in one go and takes the same sources; use it in scripts that rebuild the model from scratch.

## SQL databases

Any database with a [SQLAlchemy](https://docs.sqlalchemy.org/en/20/dialects/) dialect works. PostgreSQL,
MySQL and MariaDB work after a plain install and take a plain URL; for the others, install the driver
next to the engine, then pass the URL. Every schema the account can read is scanned (system schemas
are skipped).

| Database | Install | URL format |
|---|---|---|
| PostgreSQL | nothing extra | `postgres://user@host:5432/dbname` |
| MySQL / MariaDB | nothing extra | `mysql://user@host:3306/dbname` |
| SQLite | nothing extra | `sqlite:///path/to/file.db` |
| Microsoft SQL Server / Azure SQL | `pip install pyodbc` (and the ODBC driver) | `mssql+pyodbc://user:pass@host/dbname?driver=ODBC+Driver+18+for+SQL+Server` |
| Oracle | `pip install oracledb` | `oracle+oracledb://user:pass@host:1521/?service_name=ORCL` |
| Snowflake | `pip install snowflake-sqlalchemy` | `snowflake://user:pass@account/database/schema?warehouse=WH` |
| Google BigQuery | `pip install sqlalchemy-bigquery` | `bigquery://project-id/dataset` |
| Amazon Redshift | `pip install sqlalchemy-redshift redshift_connector` | `redshift+redshift_connector://user:pass@cluster:5439/dbname` |
| Databricks | `pip install databricks-sqlalchemy` | `databricks://token:TOKEN@host?http_path=/sql/1.0/warehouses/ID&catalog=main&schema=default` |
| ClickHouse | `pip install clickhouse-sqlalchemy` | `clickhouse+native://user:pass@host:9000/dbname` |
| DuckDB | `pip install duckdb-engine` | `duckdb:///path/to/file.duckdb` |
| Trino / Presto | `pip install trino` | `trino://user@host:8080/catalog/schema` |
| IBM Db2 | `pip install ibm_db_sa` | `db2+ibm_db://user:pass@host:50000/dbname` |

Tables become datasets of type `table`; each column becomes a field, named as in the database.

```bash
opp-engine scan postgres://readonly@db.internal/crm
opp-engine generate --industry 541511 --report review.md
```

## NoSQL databases

### MongoDB and MongoDB Atlas

```bash
pip install "open-privacy-protocol-engine[mongodb]"

opp-engine generate mongodb://localhost:27017/crm --name acme --org "Acme" -o acme.opp.yaml
opp-engine generate "mongodb+srv://readonly:••••@cluster0.example.mongodb.net/crm" --name acme --org "Acme" -o acme.opp.yaml
```

- With a database name in the URL, that database is scanned; without one, every database the user can read
  (except `admin`, `local` and `config`).
- Each collection becomes a dataset of type `collection`, sampled with `$sample`.
- Nested data becomes [field paths](https://openprivacyprotocol.com/spec/#43-field): `address.city`,
  `orders[].card.last4`, `tags[]`. Binary values are skipped; dates and ObjectIds are read as text.
- Up to 500 collections per run. For larger servers, run once per database by naming it in the URL.
- The account needs the `read` role on the databases you scan.

### Other document and key-value stores

Elasticsearch, DynamoDB, Firestore, Cassandra, Redis and Couchbase do not have a built-in connector yet.
Two ways to cover them today:

1. **Export a sample** to JSON Lines or Parquet and scan the file. Nested JSON gets the same field paths as
   MongoDB:

    ```bash
    # Elasticsearch: the first 200 documents of an index
    curl -s "http://localhost:9200/customers/_search?size=200" | jq -c '.hits.hits[]._source' > customers.jsonl
    # DynamoDB
    aws dynamodb scan --table-name customers --max-items 200 --output json | jq -c '.Items[]' > customers.jsonl

    opp-engine generate customers.jsonl --name acme --org "Acme" -o acme.opp.yaml
    ```

2. **Write a connector.** A connector returns datasets with field names and sampled values; see
   `src/opp_engine/nosql.py` for the MongoDB one, and contribute yours.

## Files and folders

| Kind | Extensions | Install |
|---|---|---|
| Tables | `.csv`, `.tsv`, `.json`, `.jsonl`, `.ndjson` | nothing extra |
| Columnar | `.parquet` | `pip install "open-privacy-protocol-engine[parquet]"` |
| Documents | `.txt`, `.md`, `.html`, `.rst`, `.log` | nothing extra |
| Office and PDF | `.pdf`, `.docx` | `pip install "open-privacy-protocol-engine[documents]"` |

A folder is scanned recursively. Tables become datasets with fields; documents become datasets with
`topics` (the confidential subjects found in their text).

```bash
opp-engine generate ./exports ./policies/handbook.pdf --name acme --org "Acme" -o acme.opp.yaml
```

Files in cloud storage (S3, GCS, Azure Blob): sync them to a local folder first, for example
`aws s3 sync s3://bucket/exports ./exports`, then scan the folder.

## Web pages

```bash
opp-engine generate https://intranet.example.com/policies --name acme --org "Acme" -o acme.opp.yaml
```

The page is fetched once and read as a document.

## Combining sources and keeping the model current

- Pass several sources in one run; each becomes its own `source` in the model.
- Scan again and run `opp-engine generate`: entries people already **certified** are kept. With the one-go form for scripts, pass `--merge acme.opp.yaml` for the same.
- Add `--industry <NAICS code>` to `generate` so the overview names your industry and the review report lists classes your industry usually holds that were not
  found.
- OPP Model finds names, addresses and topics in free-text columns too; `generate` downloads and uses it automatically (`--no-opp-model` turns it off).

## Troubleshooting

| Problem | Fix |
|---|---|
| `No module named 'psycopg'` (or another driver) | Install the driver from the tables above |
| `ServerSelectionTimeoutError` (MongoDB) | Check the host and port, and that your IP is allowed (Atlas network access) |
| Only some tables appear | The account lacks read rights on the others, or the 500-table limit was reached |
| A column has no classes | Nothing private was found in the sample; raise `--sample`, or add an identifier pattern or term to the model |
