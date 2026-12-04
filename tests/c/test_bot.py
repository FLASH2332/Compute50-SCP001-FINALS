import asyncio
import copy
import json
import logging
from pathlib import Path

import httpx

from bot.telegram import TelegramBot
from contracts.config import load_app_config
from coordinator.report_parser import hash_sender

CFG = load_app_config(Path(__file__).parents[2] / "config" / "app.yaml")
CFG = copy.deepcopy(CFG)
CFG["bot"]["poll_s"] = 0.01
TOKEN, CHAT = "123:SECRET-TOKEN", 987654321


class FakeBus:
    def __init__(self):
        self.published, self.subs = [], []

    def publish(self, msg):
        self.published.append(msg)
        return True

    def subscribe(self, pattern, handler, name):
        self.subs.append((pattern, handler, name))


def telegram(sent, updates):
    def handler(req):
        if req.url.path.endswith("/getUpdates"):
            offset = int(req.url.params.get("offset", 0))
            return httpx.Response(200, json={"ok": True, "result": [u for u in updates if u["update_id"] >= offset]})
        sent.append((req.url.path, json.loads(req.content)))
        return httpx.Response(200, json={"ok": True})

    return httpx.MockTransport(handler)


UPDATES = [{"update_id": 7, "message": {"chat": {"id": CHAT}, "text": "accident at silk board"}},
           {"update_id": 8, "message": {"chat": {"id": CHAT}, "sticker": {}}}]  # no text: ignored


async def test_bot_publishes_report_with_hashed_sender(monkeypatch, caplog):
    caplog.set_level(logging.DEBUG)
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", TOKEN)
    monkeypatch.setenv("REPORT_SALT", "pepper")
    sent, bus = [], FakeBus()
    task = asyncio.create_task(TelegramBot(bus, CFG, transport=telegram(sent, UPDATES)).run())
    for _ in range(100):
        if sent:
            break
        await asyncio.sleep(0.02)
    task.cancel()
    [m] = bus.published  # polled again after the first batch: the offset keeps it from re-publishing
    assert m.type == "obs.report" and m.source == "bot" and m.channel == "telegram"
    assert m.raw_text == "accident at silk board" and m.report_id == "tg-7"
    assert m.reporter_hash == hash_sender(str(CHAT), "pepper") and str(CHAT) not in m.model_dump_json()
    assert sent == [(f"/bot{TOKEN}/sendMessage", {"chat_id": CHAT, "text": "Report received (#tg-7)"})]
    assert TOKEN not in caplog.text and "silk board" not in caplog.text


async def test_bot_not_started_without_token(monkeypatch):
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    bus = FakeBus()
    await asyncio.wait_for(TelegramBot(bus, CFG, transport=telegram([], UPDATES)).run(), 1)  # returns at once
    assert bus.published == []


async def test_bot_survives_network_error(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", TOKEN)
    calls = []

    def flaky(req):
        calls.append(1)
        raise httpx.ConnectError("down")

    bot = TelegramBot(FakeBus(), CFG, transport=httpx.MockTransport(flaky))
    task = asyncio.create_task(bot.run())
    await asyncio.sleep(0.1)
    assert not task.done() and len(calls) >= 2
    task.cancel()
