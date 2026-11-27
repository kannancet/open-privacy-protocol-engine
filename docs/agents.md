# Connecting agents

The query engine answers one question before an agent shares data: *is this safe to send there, and
nkimura in it is confidential?*

## MCP

```json
{
  "mcpServers": {
    "privet": {
      "command": "privet-kit",
      "args": ["serve", "/path/to/acme.privet.yaml", "--mcp"]
    }
  }
}
```

Tools:

| Tool | Arguments | Returns |
|---|---|---|
| `check` | `content` (text, a record or a list of records), `destination` (`internal`, `partner`, `external_ai`, `public`), optional `dataset` | `verdict`, `summary`, `findings` (class, sensitivity, action, reason, offsets or field), `safe_content` |
| `explain` | `query`: a field, table, identifier value, term, class or concept | what the model records about it, with the action for each destination |
| `list_classes` | optional `group` | the classes and concepts the organization tracks |

Tell the agent in its system prompt: *"Before sending data outside the system it came from, call
`check`. Send `safe_content` instead of the original. If the verdict is `block` or `review`, do not
send and tell the user why."*

## HTTP

```bash
PRIVET_TOKEN=change-me privet-kit serve acme.privet.yaml --http 127.0.0.1:8765
curl -s -H "Authorization: Bearer change-me" -H 'content-type: application/json' \
  -d '{"content": "Email jane@acme.example about CE-123456", "destination": "external_ai"}' \
  http://127.0.0.1:8765/v1/check
```

Endpoints: `POST /v1/check`, `GET /v1/explain?q=`, `GET /v1/classes`, `GET /v1/model`, `GET /healthz`.

## Where to run it

Next to the agent: on the same machine or inside the organization's network. The content an agent
sends to `check` is the data being checked, so the engine must never be a third-party cloud service.
It needs no network access of its own.

## What checking does not do

An agent that asks is protected; an agent that does not ask is not. Enforcement (a proxy that
inspects traffic, such as Shadow) is a separate layer that can use the same privacy model.
