import asyncio
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from api import routes, trace, ws
from api.snapshot import LiveState


def create_app(bus, trace_store, desk, explainer, report_parser, cfg, controls) -> FastAPI:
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
    dist = Path("ui/dist")
    if dist.exists():  # mounted last so /api and /ws win
        app.mount("/", StaticFiles(directory=dist, html=True), name="ui")
    return app
