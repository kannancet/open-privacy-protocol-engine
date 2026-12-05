"""HTTP API for the query engine (FastAPI).

  POST /v1/check     {"content": text | record | [records], "destination": "external_ai", "dataset": null,
                      "mode": null, "purpose": null, "stage": "input", "obligations_supported": false}
                     destination is a category, or an id of the destination registry (then name its mode)
  POST /v1/explain   {"query": "coachee_id"}       (GET /v1/explain?q= still works; prefer POST, see below)
  GET  /v1/destinations                             the destination registry, if one is loaded
  GET  /v1/classes?group=special
  GET  /v1/overview  the kinds of data held, with handling, destinations, risk and clauses for each
  GET  /v1/model     the privacy model (no data values are ever in it)
  GET  /healthz
Bind it to localhost or a private network: the content agents send is the data being checked.
A value asked about with GET /v1/explain?q= is part of the URL and can end up in proxy or access logs;
POST keeps it in the body."""
import hmac
from typing import Any, Optional

from .engine import Engine


def create_app(engine: Engine, token: Optional[str] = None):
    from fastapi import Depends, FastAPI, Header, HTTPException
    from pydantic import BaseModel

    class CheckIn(BaseModel):
        content: Any
        destination: str = "external_ai"
        dataset: Optional[str] = None
        mode: Optional[str] = None
        purpose: Optional[str] = None
        stage: str = "input"
        obligations_supported: bool = False

    class ExplainIn(BaseModel):
        query: str

    def auth(authorization: Optional[str] = Header(default=None)):
        if token and not hmac.compare_digest((authorization or "").encode(), f"Bearer {token}".encode()):
            raise HTTPException(401, "missing or wrong bearer token")

    # No request telemetry: spans and logs of a request can carry the values it asks about, and the
    # engine promises to write none. (Newer FastAPI versions emit OpenTelemetry by themselves.)
    app = FastAPI(title="OPP query engine", version="0.2", dependencies=[Depends(auth)],
                  telemetry={"tracing": False, "metrics": False, "logs": False})

    @app.get("/healthz")
    def healthz():
        return {"ok": True, "model": engine.model.doc["name"]}

    @app.post("/v1/check")
    def check(req: CheckIn):
        try:
            return engine.check(req.content, req.destination, req.dataset, mode=req.mode, purpose=req.purpose,
                                stage=req.stage, obligations_supported=req.obligations_supported)
        except ValueError as e:
            raise HTTPException(422, str(e))

    @app.post("/v1/explain")
    def explain_post(req: ExplainIn):
        return engine.explain(req.query)

    @app.get("/v1/explain")
    def explain(q: str):
        return engine.explain(q)

    @app.get("/v1/destinations")
    def destinations():
        return engine.registry.doc if engine.registry else {"destinations": []}

    @app.get("/v1/classes")
    def classes(group: Optional[str] = None):
        return engine.classes(group)

    @app.get("/v1/overview")
    def overview():
        return engine.overview()

    @app.get("/v1/model")
    def model():
        return engine.model.doc

    return app
