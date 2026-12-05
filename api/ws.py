import asyncio
import itertools

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from api.snapshot import as_dict, build_snapshot

_ids = itertools.count()


def router(bus, live, desk) -> APIRouter:
    r = APIRouter()

    @r.websocket("/ws")
    async def stream(ws: WebSocket):
        await ws.accept()
        name = f"ws-{next(_ids)}"
        out: asyncio.Queue = asyncio.Queue(maxsize=256)
        ready = asyncio.Event()  # msg frames wait until the snapshot is on the wire

        async def on_msg(msg):
            await ready.wait()
            d = as_dict(msg)
            await out.put({"kind": "msg", "server_ts_wall": desk.clock(), "topic": d["type"], "data": d})

        def on_cards():
            try:
                out.put_nowait({"kind": "approvals", "server_ts_wall": desk.clock(), "data": desk.cards()})
            except asyncio.QueueFull:
                pass  # a later change or a reconnect snapshot repairs it

        def on_reset():
            while not out.empty():  # frames of the old run
                out.get_nowait()
            data = build_snapshot(live, desk, desk.clock())
            out.put_nowait({"kind": "snapshot", "reset": True, "server_ts_wall": data["server_ts_wall"], "data": data})

        async def listen():
            try:
                while True:
                    await ws.receive_text()
            except WebSocketDisconnect:
                pass

        async def pump():
            ready.set()
            while True:
                await ws.send_json(await out.get())

        # No await between building the snapshot and subscribing, so nothing is missed.
        snapshot = build_snapshot(live, desk, desk.clock())
        bus.subscribe("*", on_msg, name)
        desk.listeners.append(on_cards)
        live.on_reset.append(on_reset)
        tasks = []
        try:
            await ws.send_json({"kind": "snapshot", "server_ts_wall": snapshot["server_ts_wall"], "data": snapshot})
            tasks = [asyncio.create_task(listen()), asyncio.create_task(pump())]
            await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        except Exception:  # client vanished mid-send
            pass
        finally:
            for t in tasks:
                t.cancel()
            bus.unsubscribe(name)
            desk.listeners.remove(on_cards)
            live.on_reset.remove(on_reset)

    return r
