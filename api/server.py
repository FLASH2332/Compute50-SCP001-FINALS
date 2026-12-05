import asyncio
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from api import demo, live as live_api, playbook as playbook_api, routes, trace, video as video_api, ws
from api.snapshot import LiveState


def create_app(bus, trace_store, desk, explainer, report_parser, cfg, controls, playbook=None) -> FastAPI:
    live = LiveState(bus)
    live.attach()

    @asynccontextmanager
    async def lifespan(app):
        bus.bind_loop(asyncio.get_running_loop())  # lets other threads (tests, world) publish
        yield

    app = FastAPI(title="Traffic coordination console", lifespan=lifespan)
    app.include_router(routes.router(bus, live, desk, report_parser, cfg, controls))
    app.include_router(trace.router(trace_store, explainer))
    app.include_router(ws.router(bus, live, desk))
    app.include_router(demo.router(controls, cfg))
    app.include_router(live_api.router(controls, cfg))
    app.include_router(video_api.router(controls, cfg))
    if playbook is not None:
        app.include_router(playbook_api.router(playbook, bus))
    dist = Path("ui/dist")
    if dist.exists():  # mounted last so /api and /ws win
        app.mount("/", StaticFiles(directory=dist, html=True), name="ui")
    return app
