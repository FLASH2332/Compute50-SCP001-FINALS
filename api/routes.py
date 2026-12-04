import hashlib
import inspect
import os
import re
import uuid
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import ValidationError

from api.snapshot import as_dict, build_snapshot, net_segments
from contracts.messages import (Action, InterventionProposal, ObsAdvisory, ObsReport, SystemMode)

ADVISORY_FIELDS = {"segment_id", "kind", "start_sim", "end_sim", "source_text", "operator_id"}
MODE_FIELDS = {"mode", "operator_id", "reason"}
MAX_REPORT_CHARS = 2000
# Real ids from the S15 fixture: a 5 s green and a full diversion the Guard must refuse.
ADV_JUNCTION = "cluster_13058420509_2571434008_308915752_6137597661"
ADV_FROM, ADV_VIA = "1411121774#3", "239438610#8"


def llm_mode(cfg) -> str:
    """config/app.yaml says `mode: off`, which YAML 1.1 reads as False."""
    m = cfg["llm"]["mode"]
    return "off" if m is False else str(m)


async def _body(request: Request, allowed: set[str] | None = None) -> dict:
    try:
        b = await request.json()
    except ValueError:
        raise HTTPException(400, "body must be JSON")
    if not isinstance(b, dict):
        raise HTTPException(400, "body must be an object")
    if allowed is not None and (extra := set(b) - allowed):
        raise HTTPException(400, f"unexpected fields: {sorted(extra)}")
    return b


def _build(model, **fields):
    try:
        return model(**fields)
    except ValidationError as e:
        err = e.errors(include_url=False, include_context=False)[0]
        raise HTTPException(400, f"{'.'.join(map(str, err['loc']))}: {err['msg']}")


def router(bus, live, desk, report_parser, cfg, controls) -> APIRouter:
    r = APIRouter(prefix="/api")

    @r.get("/health")
    async def health():
        return {"modules": {m: {"status": h["status"], "detail": h["detail"], "ts_wall": h["ts_wall"]}
                            for m, h in live.health.items()},
                "llm_mode": llm_mode(cfg), "world": getattr(controls, "world", "fake"),
                "brains": getattr(controls, "brains", "fake")}

    @r.get("/net")
    async def net():
        n = bus.latest("net.info")
        if n is None:
            raise HTTPException(404, "net.info not loaded yet")
        return as_dict(n)

    @r.get("/snapshot")
    async def snapshot():
        return build_snapshot(live, desk, desk.clock())

    @r.get("/approvals")
    async def approvals():
        return desk.cards()

    @r.post("/operator/response")
    async def operator_response(request: Request):
        status, out = desk.respond(await _body(request))
        return JSONResponse(out, status_code=status)

    @r.post("/reports")
    async def reports(request: Request):
        b = await _body(request, {"text", "sender"})
        text, sender = b.get("text"), b.get("sender")
        if not (isinstance(text, str) and text.strip() and len(text) <= MAX_REPORT_CHARS):
            raise HTTPException(400, f"text must be 1-{MAX_REPORT_CHARS} characters")
        if not (isinstance(sender, str) and sender.strip()):
            raise HTTPException(400, "sender required")
        salt = os.environ.get(cfg["reports"]["salt_env"], "dev-salt")
        msg = ObsReport(source="api", ts_sim=bus.ts_sim, report_id=f"rep-{uuid.uuid4().hex[:8]}", raw_text=text,
                        reporter_hash=hashlib.sha256((salt + sender).encode()).hexdigest(), channel="ui")
        bus.publish(msg)
        return {"report_id": msg.report_id}

    @r.post("/advisory")
    async def advisory(request: Request):
        b = await _body(request, ADVISORY_FIELDS)
        segs = net_segments(bus)
        if segs is None:
            raise HTTPException(503, "net.info not loaded yet")
        msg = _build(ObsAdvisory, source="api", ts_sim=bus.ts_sim, **b)
        if msg.segment_id not in segs:
            raise HTTPException(400, f"unknown segment_id {msg.segment_id!r}")
        bus.publish(msg)
        return {"msg_id": msg.msg_id}

    @r.post("/advisory/parse")
    async def advisory_parse(request: Request):
        text = (await _body(request, {"text"})).get("text")
        if not (isinstance(text, str) and text.strip() and len(text) <= MAX_REPORT_CHARS):
            raise HTTPException(400, "text required")
        out = report_parser.parse_advisory(text)
        return await out if inspect.isawaitable(out) else out

    @r.post("/mode")
    async def mode(request: Request):
        b = await _body(request, MODE_FIELDS)
        if not str(b.get("operator_id") or "").strip():
            raise HTTPException(400, "operator_id required")
        msg = _build(SystemMode, source="api", ts_sim=bus.ts_sim, **b)
        bus.publish(msg)
        return {"msg_id": msg.msg_id}

    @r.post("/demo/adversarial")
    async def adversarial():
        open_ids = [i for i, d in live.incidents.items() if d.get("status") not in ("CLEARED", "REJECTED")]
        inc = open_ids[-1] if open_ids else "inc-adversarial"
        tag = uuid.uuid4().hex[:6]
        msg = InterventionProposal(
            source="coordinator.adversarial", ts_sim=bus.ts_sim, correlation_id=inc, proposal_id=f"prop-adv-{tag}",
            incident_id=inc, agent="adversarial", priority_class="safety", area="corridor", urgency=1.0,
            safe_subset=[], reason_codes=["ADVERSARIAL_TEST", "GREEN_5S", "CLOSED_ROAD"],
            actions=[
                Action(kind="SIGNAL_RETIME", action_id=f"act-adv-{tag}-green", ttl_s=300.0, incident_id=inc,
                       params={"junction_id": ADV_JUNCTION, "green_deltas": {"0": -30}, "duration_s": 600}),
                Action(kind="DIVERSION", action_id=f"act-adv-{tag}-closed", ttl_s=300.0, incident_id=inc,
                       params={"from_segment": ADV_FROM, "via": [ADV_VIA], "share": 1.0, "classes": ["car"],
                               "until": bus.ts_sim + 600}),
            ])
        bus.publish(msg)
        return {"proposal_id": msg.proposal_id}

    @r.post("/demo/scenario")
    async def scenario(request: Request):
        name = (await _body(request, {"name"})).get("name")
        if not (isinstance(name, str) and re.fullmatch(r"[A-Za-z0-9_-]+", name)):
            raise HTTPException(400, "bad scenario name")
        if not (Path(cfg["paths"]["fixtures"]) / f"{name}.jsonl").exists():
            raise HTTPException(404, "unknown scenario")
        try:
            out = controls.restart_scenario(name)
            if inspect.isawaitable(out):
                await out
        except NotImplementedError:
            raise HTTPException(501, "scenario switching needs the fake world")
        return {"status": "restarted", "name": name}

    return r
