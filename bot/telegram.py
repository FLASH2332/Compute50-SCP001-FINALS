"""Telegram long-poll bot: each text message becomes an obs.report. Chat ids are hashed, never stored."""

import asyncio
import logging
import os
import time

import httpx

from contracts.messages import ObsReport
from coordinator.report_parser import hash_sender

log = logging.getLogger("bot.telegram")
logging.getLogger("httpx").setLevel(logging.WARNING)  # the token is in the request URL; httpx logs URLs at INFO


class TelegramBot:
    def __init__(self, bus, cfg, transport=None):
        self.bus, self.transport = bus, transport
        self.cfg = cfg["bot"]
        self.salt_env = cfg["reports"]["salt_env"]
        self.offset, self.ts_sim = 0, 0.0

    def _tick(self, msg):
        self.ts_sim = msg.ts_sim  # report timestamps follow the simulation clock

    async def run(self):
        token = os.environ.get(self.cfg["token_env"])
        if not token:
            log.info("telegram bot not started: no token")
            return
        self.bus.subscribe("road.state", self._tick, "bot")
        base = f"https://api.telegram.org/bot{token}"
        async with httpx.AsyncClient(transport=self.transport, timeout=10) as http:
            while True:
                try:
                    await self._poll(http, base)
                except httpx.HTTPError as e:  # class name only: the message can contain the token URL
                    log.warning("telegram poll failed: %s", type(e).__name__)
                await asyncio.sleep(self.cfg["poll_s"])

    async def _poll(self, http, base):
        r = await http.get(f"{base}/getUpdates", params={"offset": self.offset, "timeout": 0})
        r.raise_for_status()
        salt = os.environ.get(self.salt_env, "")
        for u in r.json().get("result", []):
            self.offset = u["update_id"] + 1
            m = u.get("message") or {}
            text, chat = m.get("text"), (m.get("chat") or {}).get("id")
            if not text or chat is None:
                continue
            rid = f"tg-{u['update_id']}"
            self.bus.publish(ObsReport(source="bot", ts_sim=self.ts_sim, ts_wall=time.time(), provenance="REAL",
                                       report_id=rid, raw_text=text, reporter_hash=hash_sender(str(chat), salt),
                                       channel="telegram"))
            await http.post(f"{base}/sendMessage", json={"chat_id": chat, "text": f"Report received (#{rid})"})
