import logging

from fastapi import APIRouter, HTTPException

log = logging.getLogger("api")


def router(trace_store, explainer) -> APIRouter:
    r = APIRouter(prefix="/api/traces")

    def find(cid):
        t = trace_store.get(cid)
        if t is None:
            raise HTTPException(404, "unknown trace")
        return t

    @r.get("")
    async def traces():
        return trace_store.list()

    @r.get("/{cid}")
    async def one(cid: str):
        return find(cid)

    @r.get("/{cid}/explanation")
    async def explanation(cid: str):
        t = find(cid)
        try:
            return await explainer.explain(t)
        except Exception:  # an explainer bug must not hide the plain facts
            log.exception("explainer failed")
            return {"text": explainer.template(t), "source": "template"}

    return r
