# Connecting agents

The query engine answers one question before an agent shares data: *is this safe to send there, and
what in it is confidential?*

## MCP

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

Tools:

| Tool | Arguments | Returns |
|---|---|---|
| `overview` | none | the industry, the frameworks, and one entry per kind of private data held: sensitivity, handling, the action for each destination, risk, how often it was found (counts only, no source names) and the clauses that cover it |
| `check` | `content` (text, a record or a list of records), `destination` (`internal`, `partner`, `external_ai`, `public`, or an id listed by `list_destinations`), optional `dataset`, `mode`, `purpose`, `stage` (`input`, `output`, `tool_call`), `obligations_supported` | `verdict`, `summary`, `findings` (class, sensitivity, action, rule, reason, offsets or field), `safe_content`, `decision` (id, expiry, destination and mode, purpose, obligations, digests) |
| `list_destinations` | none | the registered services, their modes (`plaintext`, `tee`, `fhe`, `mpc`, `local`) and the assurance of each |
| `explain` | `query`: a field, table, identifier value, term, class or concept | what the model records about it, with the action for each destination |
| `list_classes` | optional `group` | the classes and concepts the organization tracks |

Tell the agent in its system prompt: *"Before sending data outside the system it came from, call
`check`. Send `safe_content` instead of the original. If the verdict is `block` or `review`, do not
send and tell the user why. If `decision.obligations` is not empty, fulfil each one or do not send.
Before you pass an answer or a tool result on to anyone else, call `check` on it with the destination
it is going to."*

An agent can skip the call, and injected text can tell it to. Treat MCP checking as guidance for a
cooperative agent. Where the rule has to hold, put the check in the path the content takes: a gateway or
the application code that sends the request.

## HTTP

```bash
OPP_TOKEN=change-me opp-engine serve acme.opp.yaml --http 127.0.0.1:8765
curl -s -H "Authorization: Bearer change-me" -H 'content-type: application/json' \
  -d '{"content": "Email jane@acme.example about CE-123456", "destination": "external_ai"}' \
  http://127.0.0.1:8765/v1/check
```

Endpoints: `POST /v1/check`, `GET /v1/explain?q=`, `GET /v1/overview`, `GET /v1/classes`, `GET /v1/model`, `GET /healthz`.

## Where to run it

Next to the agent: on the same machine or inside the organization's network. The content an agent
sends to `check` is the data being checked, so the engine must never be a third-party cloud service.
It needs no network access of its own.

## What checking does not do

An agent that asks is protected; an agent that does not ask is not. Enforcement (a proxy that
inspects traffic) is a separate layer that can use the same privacy model.
