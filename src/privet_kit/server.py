"""HTTP API for the query engine (FastAPI).

  POST /v1/check     {"content": text | record | [records], "destination": "external_ai", "dataset": null}
  GET  /v1/explain?q=coachee_id
  GET  /v1/classes?group=special
  GET  /v1/model     the privacy model (no data values are ever in it)
  GET  /healthz
Bind it to localhost or a private network: the content agents send is the data being checked."""
from typing import Any, Optional

from .engine import Engine


def create_app(engine: Engine, token: Optional[str] = None):
    from fastapi import Depends, FastAPI, Header, HTTPException
    from pydantic import BaseModel

    class CheckIn(BaseModel):
        content: Any
        destination: str = "external_ai"
        dataset: Optional[str] = None

    def auth(authorization: Optional[str] = Header(default=None)):
        if token and authorization != f"Bearer {token}":
            raise HTTPException(401, "missing or wrong bearer token")

    app = FastAPI(title="Privet query engine", version="0.1", dependencies=[Depends(auth)])

    @app.get("/healthz")
    def healthz():
        return {"ok": True, "model": engine.model.doc["name"]}

    @app.post("/v1/check")
    def check(req: CheckIn):
        try:
            return engine.check(req.content, req.destination, req.dataset)
        except ValueError as e:
            raise HTTPException(422, str(e))

    @app.get("/v1/explain")
    def explain(q: str):
        return engine.explain(q)

    @app.get("/v1/classes")
    def classes(group: Optional[str] = None):
        return engine.classes(group)

    @app.get("/v1/model")
    def model():
        return engine.model.doc

    return app
