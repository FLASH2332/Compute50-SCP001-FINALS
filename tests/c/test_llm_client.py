import asyncio
import json
import logging
import time

import httpx
import pytest
from pydantic import BaseModel

from coordinator.llm_client import LLMClient, LLMFailure


class Out(BaseModel):
    answer: str


def provider(name, kind="openai_compat"):
    return {"name": name, "kind": kind, "base_url": f"https://{name}.test/v1" if kind != "anthropic" else f"https://{name}.test",
            "model": f"{name}-model", "api_key_env": f"{name.upper()}_KEY"}


def make(tmp_path, transport, mode="live", names=("a", "b"), env=None, sleeps=None, **llm):
    cfg = {"paths": {"llm_cache": str(tmp_path)},
           "llm": {"deadline_s": 6, "attempt_timeout_s": 4, "retries_per_model": 1, "backoff_base_s": 0.25,
                   "backoff_max_s": 2, "providers": [provider(n) for n in names], **llm}}
    env = env if env is not None else {f"{n.upper()}_KEY": f"sk-secret-{n}" for n in names}

    async def fake_sleep(d):
        if sleeps is not None:
            sleeps.append(d)

    return LLMClient(cfg, mode, transport=httpx.MockTransport(transport), sleep=fake_sleep, env=env)


def ok(answer="hi", fence=False):
    text = json.dumps({"answer": answer})
    if fence:
        text = f"Sure! ```json\n{text}\n``` hope that helps"
    return httpx.Response(200, json={"choices": [{"message": {"content": text}}]})


async def test_off_mode_fails_fast(tmp_path):
    c = make(tmp_path, lambda r: pytest.fail("no network"), mode="off")
    with pytest.raises(LLMFailure) as e:
        await c.structured("plan", {}, Out, 6)
    assert e.value.reason == "off"


async def test_retries_429_then_succeeds(tmp_path):
    calls, sleeps = [], []

    def h(req):
        calls.append(req.url.host)
        return httpx.Response(429) if len(calls) == 1 else ok(fence=True)

    out = await make(tmp_path, h, sleeps=sleeps).structured("plan", {"x": 1}, Out, 6)
    assert out.answer == "hi" and calls == ["a.test", "a.test"]
    assert len(sleeps) == 1 and 0 <= sleeps[0] <= 0.25


async def test_honours_retry_after(tmp_path):
    n, sleeps = [], []

    def h(req):
        n.append(1)
        return httpx.Response(429, headers={"retry-after": "1"}) if len(n) == 1 else ok()

    await make(tmp_path, h, sleeps=sleeps).structured("plan", {}, Out, 6)
    assert sleeps == [1.0]


async def test_5xx_exhausts_then_falls_back_in_order(tmp_path):
    order = []

    def h(req):
        order.append(req.url.host)
        return httpx.Response(503) if req.url.host != "c.test" else ok("third")

    out = await make(tmp_path, h, names=("a", "b", "c")).structured("plan", {}, Out, 6)
    assert out.answer == "third"
    assert order == ["a.test", "a.test", "b.test", "b.test", "c.test"]


async def test_400_not_retried(tmp_path):
    order = []

    def h(req):
        order.append(req.url.host)
        return httpx.Response(400) if req.url.host == "a.test" else ok()

    await make(tmp_path, h).structured("plan", {}, Out, 6)
    assert order == ["a.test", "b.test"]


async def test_invalid_json_moves_to_next_provider(tmp_path):
    order = []

    def h(req):
        order.append(req.url.host)
        if req.url.host == "a.test":
            return httpx.Response(200, json={"choices": [{"message": {"content": "no json here"}}]})
        return ok("from b")

    out = await make(tmp_path, h).structured("plan", {}, Out, 6)
    assert out.answer == "from b" and order == ["a.test", "b.test"]  # invalid output is never retried


async def test_all_invalid_reports_invalid(tmp_path):
    c = make(tmp_path, lambda r: httpx.Response(200, json={"choices": [{"message": {"content": '{"nope": 1}'}}]}))
    with pytest.raises(LLMFailure) as e:
        await c.structured("plan", {}, Out, 6)
    assert e.value.reason == "invalid"


async def test_deadline_stops_chain(tmp_path):
    async def hang(req):
        await asyncio.sleep(10)

    t0 = time.monotonic()
    with pytest.raises(LLMFailure) as e:
        await make(tmp_path, hang).structured("plan", {}, Out, 0.3)
    assert e.value.reason == "timeout" and time.monotonic() - t0 < 0.5


async def test_missing_key_provider_skipped(tmp_path):
    order = []

    def h(req):
        order.append(req.url.host)
        return ok()

    await make(tmp_path, h, env={"B_KEY": "k"}).structured("plan", {}, Out, 6)
    assert order == ["b.test"]
    with pytest.raises(LLMFailure) as e:
        await make(tmp_path, h, env={}).structured("plan", {}, Out, 6)
    assert e.value.reason == "all_failed"


async def test_no_key_or_prompt_in_logs(tmp_path, caplog):
    caplog.set_level(logging.DEBUG)
    h = lambda r: httpx.Response(500) if r.url.host == "a.test" else ok()  # noqa: E731
    await make(tmp_path, h).structured("parse_report", {"text": "SECRET-REPORT-TEXT"}, Out, 6)
    logs = caplog.text
    assert "b-model" in logs and "a-model" in logs  # which model answered / failed
    assert "sk-secret" not in logs and "SECRET-REPORT-TEXT" not in logs


async def test_cache_written_in_live_and_read_in_cache_mode(tmp_path):
    await make(tmp_path, lambda r: ok("cached")).structured("plan", {"k": [1, 2]}, Out, 6)
    assert list(tmp_path.glob("plan/*.json"))
    out = await make(tmp_path, lambda r: pytest.fail("no network"), mode="cache").structured("plan", {"k": [1, 2]}, Out, 6)
    assert out.answer == "cached"
    with pytest.raises(LLMFailure) as e:
        await make(tmp_path, lambda r: pytest.fail("no network"), mode="cache").structured("plan", {"k": 3}, Out, 6)
    assert e.value.reason == "cache_miss"


async def test_anthropic_adapter_request_shape(tmp_path):
    seen = {}

    def h(req):
        seen.update(url=str(req.url), headers=req.headers, body=json.loads(req.content))
        return httpx.Response(200, json={"content": [{"type": "text", "text": '{"answer": "claude"}'}]})

    cfg = {"paths": {"llm_cache": str(tmp_path)},
           "llm": {"attempt_timeout_s": 4, "retries_per_model": 1, "backoff_base_s": 0.25, "backoff_max_s": 2,
                   "providers": [provider("anth", "anthropic")]}}
    c = LLMClient(cfg, "live", transport=httpx.MockTransport(h), env={"ANTH_KEY": "k1"})
    out = await c.structured("plan", {"q": 1}, Out, 6)
    assert out.answer == "claude"
    assert seen["url"] == "https://anth.test/v1/messages"
    assert seen["headers"]["x-api-key"] == "k1" and seen["headers"]["anthropic-version"] == "2023-06-01"
    assert seen["body"]["model"] == "anth-model" and seen["body"]["max_tokens"] > 0
    assert json.loads(seen["body"]["messages"][0]["content"]) == {"q": 1}
