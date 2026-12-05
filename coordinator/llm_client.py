"""Provider-neutral structured LLM calls: timeout per attempt, overall deadline, bounded retries,
ordered fallback, optional disk cache. Never logs keys, prompts or report text."""

import asyncio
import hashlib
import json
import logging
import os
import random
import re
from pathlib import Path

import httpx
from pydantic import BaseModel, ValidationError

log = logging.getLogger("coordinator.llm")
logging.getLogger("httpx").setLevel(logging.WARNING)  # httpx logs request URLs at INFO
PROMPTS = Path(__file__).parent / "prompts"
RETRY_STATUS = {429, 500, 502, 503, 504, 529}


class LLMFailure(Exception):
    """reason: off | cache_miss | timeout | all_failed | invalid"""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def _prompt(task: str) -> tuple[str, str]:
    """(version, text). The first line of prompts/<task>.md is `<!-- version: N -->`."""
    f = PROMPTS / f"{task}.md"
    text = f.read_text(encoding="utf-8") if f.exists() else ""
    m = re.match(r"<!--\s*version:\s*(\S+?)\s*-->", text)
    return (m.group(1) if m else "0"), text


def _first_json(text: str) -> dict:
    """First JSON object in a reply that may carry prose or code fences around it."""
    dec = json.JSONDecoder()
    for m in re.finditer(r"\{", text):
        try:
            obj, _ = dec.raw_decode(text, m.start())
        except ValueError:
            continue
        if isinstance(obj, dict):
            return obj
    raise ValueError("no json object")


class _Skip(Exception):
    """This provider is done (non-retryable or exhausted); try the next one."""


class LLMClient:
    def __init__(self, cfg, mode, transport=None, sleep=asyncio.sleep, env=os.environ):
        self.cfg = cfg["llm"]
        self.mode = mode
        self.cache_dir = Path(cfg["paths"]["llm_cache"])
        self.transport, self.sleep, self.env = transport, sleep, env

    def _cache_path(self, task: str, input: dict) -> Path:
        version, _ = _prompt(task)
        canon = json.dumps(input, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        key = hashlib.sha256(f"{task}|{version}|{canon}".encode()).hexdigest()[:16]
        return self.cache_dir / task / f"{key}.json"  # model is not in the key: any provider's reply replays

    async def structured(self, task: str, input: dict, schema: type[BaseModel], timeout_s: float) -> BaseModel:
        if self.mode == "off":
            raise LLMFailure("off")
        path = self._cache_path(task, input)
        if self.mode == "cache":
            try:
                return schema.model_validate(json.loads(path.read_text(encoding="utf-8"))["output"])
            except (OSError, ValueError, KeyError):  # pydantic ValidationError is a ValueError
                raise LLMFailure("cache_miss") from None
        out, model = await self._chain(task, input, schema, timeout_s)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"task": task, "model": model, "output": out.model_dump(mode="json")},
                                   ensure_ascii=False, indent=1), encoding="utf-8")
        return out

    async def _chain(self, task, input, schema, timeout_s):
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout_s
        _, system = _prompt(task)
        user = json.dumps(input, ensure_ascii=False)
        reasons = set()
        async with httpx.AsyncClient(transport=self.transport) as http:
            for p in self.cfg.get("providers") or []:
                key = self.env.get(p.get("api_key_env", ""))
                if not key and p.get("keyless"):  # local servers (Ollama) need no key; send a placeholder
                    key = "none"
                if not key:
                    log.info("llm skip provider=%s reason=no_key", p["name"])
                    continue
                try:
                    out = await self._provider(http, p, key, system, user, schema, deadline)
                    log.info("llm answered provider=%s model=%s task=%s", p["name"], p["model"], task)
                    return out, p["model"]
                except _Skip as e:
                    reasons.add(str(e))
                    log.warning("llm fallback provider=%s model=%s reason=%s", p["name"], p["model"], e)
                if loop.time() >= deadline:
                    break
        if loop.time() >= deadline or "timeout" in reasons:
            raise LLMFailure("timeout")
        raise LLMFailure("invalid" if reasons == {"invalid"} else "all_failed")

    async def _provider(self, http, p, key, system, user, schema, deadline):
        loop = asyncio.get_running_loop()
        c = self.cfg
        url, headers, body = self._request(p, key, system, user)
        for attempt in range(c["retries_per_model"] + 1):
            remaining = deadline - loop.time()
            if remaining <= 0:
                raise _Skip("timeout")
            retry_after = None
            try:
                r = await asyncio.wait_for(http.post(url, headers=headers, json=body),
                                           min(c["attempt_timeout_s"], remaining))
            except (httpx.TransportError, asyncio.TimeoutError, OSError) as e:
                err = type(e).__name__  # class only: messages can carry URLs
            else:
                if r.status_code == 200:
                    return self._parse(p, r, schema)
                err = f"http_{r.status_code}"
                if r.status_code not in RETRY_STATUS:
                    raise _Skip(err)
                try:
                    retry_after = float(r.headers["retry-after"])
                except (KeyError, ValueError):
                    pass
            if attempt == c["retries_per_model"]:
                raise _Skip(err)
            # explicit retry-after wins (no jitter); otherwise exponential backoff with full jitter
            delay = retry_after if retry_after is not None else random.uniform(
                0, min(c["backoff_max_s"], c["backoff_base_s"] * 2 ** attempt))
            if delay >= deadline - loop.time():
                raise _Skip("timeout")
            log.info("llm retry provider=%s reason=%s delay=%.2f", p["name"], err, delay)
            await self.sleep(delay)
        raise _Skip("all_failed")  # unreachable; keeps the type checker honest

    @staticmethod
    def _request(p, key, system, user):
        base = p["base_url"].rstrip("/")
        if p["kind"] == "anthropic":
            return (f"{base}/v1/messages",
                    {"x-api-key": key, "anthropic-version": "2023-06-01"},
                    {"model": p["model"], "max_tokens": 1024, "temperature": 0, "system": system,
                     "messages": [{"role": "user", "content": user}]})
        return (f"{base}/chat/completions", {"Authorization": f"Bearer {key}"},
                {"model": p["model"], "temperature": 0,
                 "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]})

    @staticmethod
    def _parse(p, r, schema):
        try:
            j = r.json()
            text = j["content"][0]["text"] if p["kind"] == "anthropic" else j["choices"][0]["message"]["content"]
            return schema.model_validate(_first_json(text))
        except (ValueError, KeyError, IndexError, TypeError, ValidationError):
            raise _Skip("invalid") from None
