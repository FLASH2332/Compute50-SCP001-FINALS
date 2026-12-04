"""Demo director: storyboard steps, seeded reset, replay of recorded logs. Wired into the server by the merger."""

import re
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request

from api.routes import _body, llm_mode


def router(controls, cfg) -> APIRouter:
    r = APIRouter(prefix="/api/demo")
    fixtures, log_dir = Path(cfg["paths"]["fixtures"]), Path(cfg["paths"]["log_dir"])

    def fixture_ok(name) -> bool:
        return isinstance(name, str) and bool(re.fullmatch(r"[A-Za-z0-9_-]+", name)) \
            and (fixtures / f"{name}.jsonl").is_file()

    def logs() -> list[str]:
        return sorted(p.name for p in log_dir.glob("*.jsonl")) if log_dir.is_dir() else []

    async def run(call, *args):
        try:
            await call(*args)
        except NotImplementedError:
            raise HTTPException(501, "needs the fake world")

    @r.get("/steps")
    async def steps():
        out = []
        for s in cfg["demo"]["steps"]:
            sc = s.get("scenario")
            ok = fixture_ok(sc)
            reason = None if ok else ("nothing to run on screen" if sc is None else f"no fixture for {sc}")
            out.append({**s, "enabled": ok, **({} if ok else {"reason": reason})})
        return out

    @r.post("/step/{step_id}")
    async def step(step_id: str):
        s = next((s for s in cfg["demo"]["steps"] if s["id"] == step_id), None)
        if s is None:
            raise HTTPException(404, "unknown step")
        if not fixture_ok(s.get("scenario")):
            raise HTTPException(409, "step has no fixture")
        await run(controls.reset, s["scenario"])
        return {"status": "started", "step": step_id, "scenario": s["scenario"]}

    @r.post("/reset")
    async def reset(request: Request):
        name = (await _body(request, {"scenario"})).get("scenario")
        if name is not None:
            if not (isinstance(name, str) and re.fullmatch(r"[A-Za-z0-9_-]+", name)):
                raise HTTPException(400, "bad scenario name")
            if not fixture_ok(name):
                raise HTTPException(404, "unknown scenario")
        await run(controls.reset, name)
        return {"status": "reset", "scenario": name}

    @r.get("/logs")
    async def log_names():
        return logs()

    @r.post("/replay-log")
    async def replay_log(request: Request):
        name = (await _body(request, {"name"})).get("name")
        if not (isinstance(name, str) and name in logs()):  # a listed name cannot hold a path separator
            raise HTTPException(400, "unknown log")
        await run(controls.replay_log, name)
        return {"status": "replaying", "name": name}

    @r.get("/status")
    async def status():
        cache = Path(cfg["paths"]["llm_cache"]) / "plan"
        return {"scenario": controls.scenario, "llm_mode": llm_mode(cfg), "world": controls.world,
                "brains": controls.brains,
                "offline_ready": fixture_ok("S02") and fixture_ok("S23") and any(cache.glob("*.json"))}

    return r
