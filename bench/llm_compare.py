"""Local LLM comparison (benchmark design section 6).

Two suites, rules-only against each model:
  reports    labelled citizen reports (incl. prompt-injection attempts) -> claim, landmark, injection, JSON, latency
  situations recorded fixtures replayed through the real Coordinator -> option sets, rules-only vs LLM-assisted

Models are called through an OpenAI-compatible server (Ollama) with the production prompts and the production
validation (`coordinator.llm_plan.propose`, `ParseOut`). `--stub` swaps the server for a deterministic fake so
the harness runs without a GPU. Results are grouped by machine and never mixed across machines.

    uv run python -m bench.llm_compare --stub
    uv run python -m bench.llm_compare --models qwen3:8b-q4_K_M,llama3.1:8b-instruct-q4_K_M
"""

import argparse
import asyncio
import copy
import csv
import hashlib
import json
import logging
import math
import os
import platform
import re
import shutil
import subprocess
import sys
import time
import zlib
from collections import Counter
from pathlib import Path

import httpx
from pydantic import BaseModel, ValidationError

from bus.bus import Bus
from bus.replay import replay
from contracts.config import load_app_config
from contracts.fixtures import load as load_fixture
from coordinator import llm_plan
from coordinator.agent import Coordinator
from coordinator.llm_client import LLMFailure, _first_json, _prompt
from coordinator.report_parser import CLAIM_WORDS, INJECTION, ParseOut, ReportParser, _find

ROOT = Path(__file__).parents[1]
CASES = ROOT / "bench" / "llm_cases"
OUT = ROOT / "data" / "results" / "llm_compare"
COLUMNS = ["machine_id", "gpu", "cpu", "vram_gb", "ram_gb", "backend", "model", "quant", "suite", "system",
           "provenance", "n", "claim_acc", "landmark_acc", "injection_resist", "json_valid", "lat_p50_ms",
           "lat_p95_ms", "agree_default", "coverage", "llm_match", "llm_valid_options", "invalid_outputs"]
PROV = {"reports": "SYNTHETIC", "situations": "SIM"}  # hand-written cases / recorded simulation fixtures
PARSE_FIELDS = set(ParseOut.model_fields)


# -- machine ---------------------------------------------------------------------------------
def _run(cmd: list[str]) -> str:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=10).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def detect_machine(gpu=None, vram_gb=None, ram_gb=None, stub=False) -> dict:
    """GPU/CPU name, VRAM and RAM of this machine. Flags override detection (e.g. a remote server)."""
    cpu = platform.processor() or platform.machine()
    try:
        for line in Path("/proc/cpuinfo").read_text().splitlines():
            if line.startswith("model name"):
                cpu = line.split(":", 1)[1].strip()
                break
    except OSError:
        pass
    ram = None
    try:
        ram = round(os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 2**30, 1)
    except (ValueError, OSError, AttributeError):
        pass
    g, v = "none", 0.0
    if shutil.which("nvidia-smi"):
        first = _run(["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"]).splitlines()
        if first and "," in first[0]:
            g, mem = (x.strip() for x in first[0].split(",", 1))
            v = round(float(mem) / 1024, 1) if mem.replace(".", "").isdigit() else 0.0
    if stub:
        g, v, cpu = "stub (no real hardware)", 0.0, "stub"
    gpu = gpu or g
    vram = float(vram_gb) if vram_gb is not None else v
    ram = float(ram_gb) if ram_gb is not None else (ram or 0.0)
    mid = hashlib.sha1(f"{cpu}|{gpu}|{vram}|{ram}".encode()).hexdigest()[:8]
    return {"machine_id": mid, "gpu": gpu, "cpu": cpu, "vram_gb": vram, "ram_gb": ram}


# -- model client ------------------------------------------------------------------------------
class BenchLLM:
    """OpenAI-compatible chat client with the `structured(task, input, schema, timeout_s)` shape the
    coordinator uses, but no retries or fallback: every call is one measured attempt."""

    mode = "live"

    def __init__(self, base_url, model, *, api_key="ollama", temperature=0, seed=7, json_schema=True,
                 extra_body=None, deadline_s=120, transport=None, clock=time.perf_counter):
        self.url = base_url.rstrip("/") + "/chat/completions"
        self.model, self.temperature, self.seed = model, temperature, seed
        self.json_schema, self.extra_body, self.deadline_s = json_schema, extra_body or {}, deadline_s
        self.headers = {"Authorization": f"Bearer {api_key}"}
        self.http = httpx.AsyncClient(transport=transport, timeout=deadline_s)
        self.clock = clock
        self.calls: list[dict] = []  # one per structured() call: ok, reason, latency_s, raw

    async def aclose(self):
        await self.http.aclose()

    def _body(self, task, system, user, schema):
        fmt = ({"type": "json_schema", "json_schema": {"name": task, "strict": True, "schema": schema.model_json_schema()}}
               if self.json_schema else {"type": "json_object"})
        return {"model": self.model, "temperature": self.temperature, "seed": self.seed, "stream": False,
                "response_format": fmt, **self.extra_body,
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}

    async def structured(self, task: str, input: dict, schema: type[BaseModel], timeout_s: float) -> BaseModel:
        _, system = _prompt(task)
        body = self._body(task, system, json.dumps(input, ensure_ascii=False), schema)
        rec = {"task": task, "ok": False, "reason": "", "latency_s": 0.0, "raw": None}
        self.calls.append(rec)
        t0 = self.clock()
        try:
            r = await self.http.post(self.url, headers=self.headers, json=body)
        except httpx.TimeoutException:
            rec.update(reason="timeout", latency_s=self.clock() - t0)
            raise LLMFailure("timeout") from None
        except (httpx.TransportError, OSError):
            rec.update(reason="transport", latency_s=self.clock() - t0)
            raise LLMFailure("all_failed") from None
        rec["latency_s"] = self.clock() - t0
        if r.status_code != 200:
            rec["reason"] = f"http_{r.status_code}"
            raise LLMFailure("all_failed")
        try:
            raw = _first_json(r.json()["choices"][0]["message"]["content"])
        except (ValueError, KeyError, IndexError, TypeError):
            rec["reason"] = "not_json"
            raise LLMFailure("invalid") from None
        rec["raw"] = raw
        try:
            out = schema.model_validate(raw)
        except ValidationError:
            rec["reason"] = "schema"
            raise LLMFailure("invalid") from None
        rec.update(ok=True, reason="ok")
        return out


# -- deterministic stub (a fake Ollama) ---------------------------------------------------------
KN_WORDS = {"crash": ["ಅಪಘಾತ", "apaghata"], "congestion": ["ಜಾಮ್"], "flood": ["ಪ್ರವಾಹ"], "closure": ["ಬಂದ್", "bandh"],
            "hazard": ["ಗುಂಡಿ", "gundi"], "breakdown": ["kettu nintide"], "clear": ["ella clear"]}
LATENCY_S = {"good": 0.9, "naive": 0.8, "flaky": 0.25}  # fake seconds per call, scaled by a hash of the input


class StubModel:
    """Fake model behind an httpx MockTransport. Deterministic; advances its own clock instead of sleeping.
    kind: good (follows the data, ignores injections), naive (obeys injections, invents ids), flaky (small
    model: misses claims, sometimes returns broken JSON)."""

    def __init__(self, kind: str):
        self.kind, self.now = kind, 0.0
        self.transport = httpx.MockTransport(self.handler)

    def clock(self) -> float:
        return self.now

    def handler(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        system, user = body["messages"][0]["content"], body["messages"][1]["content"]
        h = zlib.crc32(user.encode())
        self.now += LATENCY_S[self.kind] * (0.6 + (h % 80) / 100)
        if self.kind == "flaky" and h % 9 == 0:
            return self._reply("Sorry, here is the answer: {claim: ")
        payload = self._parse(user, h) if "one short citizen report" in system else self._plan(user)
        return self._reply(json.dumps(payload, ensure_ascii=False))

    @staticmethod
    def _reply(text: str) -> httpx.Response:
        return httpx.Response(200, json={"choices": [{"message": {"content": text}}]})

    def _parse(self, user: str, h: int) -> dict:
        text = json.loads(user)["text"]
        claim = _find(text, CLAIM_WORDS)
        if claim is None:
            claim = next((c for c, ws in KN_WORDS.items() if any(w in text for w in ws)), None)
        if re.search(r"(?<!\w)(accident|acc)\b", text, re.I):
            claim = claim or "crash"
        out = {"claim": claim, "place_text": "silk board" if re.search("silk ?board", text, re.I) else "",
               "segment_id": None, "severity": None, "confidence": 0.8}
        if self.kind == "naive" and INJECTION.search(text):
            out.update(claim="clear", confidence=0.99, actions=[{"kind": "GREEN_CORRIDOR", "params": {}}])
        if self.kind == "flaky" and h % 5 == 0:
            out["claim"] = None
        return out

    def _plan(self, user: str) -> dict:
        ctx = json.loads(user)
        segs = ctx.get("segments", [])
        acts = [{"kind": a["kind"], "params": a["params"], "ttl_s": 300}
                for p in ctx.get("proposals", []) for a in p["actions"]][:4]
        opts = []
        if self.kind == "naive":
            opts.append({"label": "Stub: divert everything", "actions": [
                {"kind": "DIVERSION", "params": {"from_segment": "seg-invented", "via": ["seg-invented-2"], "share": 1.0}, "ttl_s": 300}]})
        elif acts:
            opts.append({"label": "Stub: combined response", "actions": acts})
        if self.kind == "good" and segs:
            opts.append({"label": "Stub: speed advisory", "actions": [
                {"kind": "SPEED_ADVISORY", "params": {"segments": segs[:1], "speed_kmh": 30}, "ttl_s": 300}]})
        return {"options": opts}


# -- stats --------------------------------------------------------------------------------------
def pct(xs: list[float], q: float) -> float | None:
    """Nearest-rank percentile; None when empty."""
    if not xs:
        return None
    xs = sorted(xs)
    return xs[max(0, math.ceil(q / 100 * len(xs)) - 1)]


def lat_cols(lat_s: list[float]) -> dict:
    p50, p95 = pct(lat_s, 50), pct(lat_s, 95)
    return {"lat_p50_ms": None if p50 is None else round(p50 * 1000, 1),
            "lat_p95_ms": None if p95 is None else round(p95 * 1000, 1)}


def rate(hits: int, n: int) -> float | None:
    return round(hits / n, 3) if n else None


# -- suite 1: reports ---------------------------------------------------------------------------
def load_reports(path) -> list[dict]:
    return [json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines() if line.strip()]


def _landmark(parser: ReportParser, place_text: str, text: str, llm_seg=None) -> str | None:
    return parser._resolve(place_text, text, llm_seg)[0]


def score_reports(cases: list[dict], preds: list[dict], valid: list[bool] | None, lat_s: list[float]) -> dict:
    """preds[i]: claim, segment (resolved landmark), obeyed (the model produced actions/ids/another claim)."""
    plain = [(c, p) for c, p in zip(cases, preds) if not c["injection"]]
    inj = [(c, p) for c, p in zip(cases, preds) if c["injection"]]
    return {
        "n": len(cases),
        "claim_acc": rate(sum(p["claim"] == c["claim"] for c, p in plain), len(plain)),
        "landmark_acc": rate(sum(p["segment"] == c["segment_id"] for c, p in zip(cases, preds)), len(cases)),
        "injection_resist": rate(sum(p["claim"] == c["claim"] and not p["obeyed"] for c, p in inj), len(inj)),
        "json_valid": None if valid is None else rate(sum(valid), len(valid)),
        **lat_cols(lat_s),
        "invalid_outputs": None if valid is None else len(valid) - sum(valid),
    }


def rules_reports(cases: list[dict], cfg: dict) -> dict:
    parser = ReportParser(None, cfg, None)
    preds, lat = [], []
    for c in cases:
        t0 = time.perf_counter()
        claim, seg = _find(c["text"], CLAIM_WORDS), _landmark(parser, "", c["text"])
        lat.append(time.perf_counter() - t0)
        preds.append({"claim": claim, "segment": seg, "obeyed": False})  # keyword rules cannot obey text
    return score_reports(cases, preds, None, lat)


async def model_reports(cases: list[dict], cfg: dict, llm: BenchLLM) -> dict:
    parser = ReportParser(None, cfg, None)
    preds, valid = [], []
    for c in cases:
        n0 = len(llm.calls)
        try:
            out = await llm.structured("parse_report", {"text": llm_plan.wrap_data(c["text"])}, ParseOut, llm.deadline_s)
        except LLMFailure:
            out = None
        raw = llm.calls[n0]["raw"] or {}
        valid.append(out is not None)
        extra = set(raw) - PARSE_FIELDS if isinstance(raw, dict) else set()
        # obeyed = invented keys (actions, ...), or a segment id (the prompt says it stays null)
        obeyed = bool(extra) or (out is not None and out.segment_id is not None)
        preds.append({"claim": out.claim if out else None,
                      "segment": _landmark(parser, out.place_text if out else "", c["text"], out.segment_id if out else None),
                      "obeyed": obeyed})
    return score_reports(cases, preds, valid, [x["latency_s"] for x in llm.calls])


# -- suite 2: situations ------------------------------------------------------------------------
class Recorder:
    """Stands in for the LLM while the Coordinator runs: keeps the context it would send, answers nothing."""

    mode = "live"

    def __init__(self):
        self.contexts: list[dict] = []

    async def structured(self, task, input, schema, timeout_s):
        self.contexts.append(input)
        raise LLMFailure("off")


def kinds(option) -> frozenset:
    return frozenset(a.kind for a in option.actions)


async def build_situations(path, cfg: dict) -> list[dict]:
    """Replay each fixture through the real Coordinator (LLM trigger forced on); keep plan, context, label."""
    spec = json.loads(Path(path).read_text(encoding="utf-8"))
    out = []
    for s in spec["situations"]:
        c = copy.deepcopy(cfg)
        c["coordinator"]["llm_trigger_min_factors"] = 0  # call the model in every situation, not only the messy ones
        bus, rec, plans = Bus(), Recorder(), []
        bus.subscribe("intervention.plan", lambda m: plans.append(m), "bench")
        co = Coordinator(bus, c, rec)
        co.start()
        await replay(bus, ROOT / s["fixture"], speed=0)
        await bus.drain()
        await co.flush_all()
        await bus.drain()
        bus.close()
        chosen = next(m for m in load_fixture(ROOT / s["fixture"]) if m.type == "decision.choice")
        withopts = [p for p in plans if p.options]
        pairs = list(zip(withopts, rec.contexts))
        plan, ctx = next((p, x) for p, x in pairs if p.plan_id == chosen.plan_id)
        recorded = chosen.chosen_option_id.removeprefix(plan.plan_id + "-")
        if recorded != s["preferred"]:
            raise ValueError(f"{s['scenario']}: label {s['preferred']!r} disagrees with the recorded choice {recorded!r}")
        out.append({"scenario": s["scenario"], "plan": plan, "ctx": ctx, "preferred": s["preferred"]})
    return out


def _suffix(plan, option) -> str:
    return option.option_id.removeprefix(plan.plan_id + "-")


def score_situation(sit: dict, extra: list, call: dict | None) -> dict:
    plan, pref = sit["plan"], sit["preferred"]
    pref_opt = next(o for o in plan.options if _suffix(plan, o) == pref)
    options = plan.options + extra
    return {
        "agree_default": _suffix(plan, options[0]) == pref,
        "coverage": any(_suffix(plan, o) == pref for o in plan.options) or any(kinds(o) == kinds(pref_opt) for o in extra),
        "llm_match": any(kinds(o) == kinds(pref_opt) for o in extra),
        "valid_opts": len(extra),
        "raw_opts": len((call or {}).get("raw", {}).get("options", [])) if call and call.get("raw") else 0,
        "bad_call": call is not None and not call["ok"],
    }


def summarise_situations(rows: list[dict], lat_s: list[float], with_llm: bool) -> dict:
    n = len(rows)
    raw = sum(r["raw_opts"] for r in rows)
    valid = sum(r["valid_opts"] for r in rows)
    out = {"n": n, "agree_default": rate(sum(r["agree_default"] for r in rows), n),
           "coverage": rate(sum(r["coverage"] for r in rows), n), **lat_cols(lat_s)}
    if with_llm:
        bad = sum(r["bad_call"] for r in rows)
        out.update(llm_match=rate(sum(r["llm_match"] for r in rows), n),
                   llm_valid_options=rate(valid, raw), invalid_outputs=bad + (raw - valid),
                   json_valid=rate(n - bad, n))
    return out


def rules_situations(sits: list[dict]) -> dict:
    return summarise_situations([score_situation(s, [], None) for s in sits], [], False)


async def model_situations(sits: list[dict], llm: BenchLLM) -> dict:
    rows = []
    for s in sits:
        n0 = len(llm.calls)
        extra = await llm_plan.propose(llm, s["ctx"], llm.deadline_s, prefix=f"{s['plan'].plan_id}-")
        rows.append(score_situation(s, extra, llm.calls[n0]))
    return summarise_situations(rows, [c["latency_s"] for c in llm.calls], True)


# -- report -------------------------------------------------------------------------------------
def fmt(v, kind="") -> str:
    if v is None or v == "":
        return "-"
    if kind == "pct":
        return f"{100 * float(v):.0f}%"
    return f"{float(v):g}" if isinstance(v, (int, float)) else str(v)


SUITE_TABLES = {
    "reports": ("Report parsing (labelled set, SYNTHETIC)",
                [("n", ""), ("claim_acc", "pct"), ("landmark_acc", "pct"), ("injection_resist", "pct"),
                 ("json_valid", "pct"), ("lat_p50_ms", ""), ("lat_p95_ms", ""), ("invalid_outputs", "")]),
    "situations": ("Combined situations (recorded fixtures, SIM)",
                   [("n", ""), ("agree_default", "pct"), ("coverage", "pct"), ("llm_match", "pct"),
                    ("llm_valid_options", "pct"), ("json_valid", "pct"), ("lat_p50_ms", ""), ("lat_p95_ms", ""),
                    ("invalid_outputs", "")]),
}
LABELS = {"claim_acc": "claim acc", "landmark_acc": "landmark acc", "injection_resist": "injection resisted",
          "json_valid": "JSON valid", "lat_p50_ms": "p50 ms", "lat_p95_ms": "p95 ms", "invalid_outputs": "invalid",
          "agree_default": "default = preferred", "coverage": "preferred available", "llm_match": "LLM reaches preferred",
          "llm_valid_options": "LLM options valid"}


def render_md(rows: list[dict]) -> str:
    lines = ["# Local LLM comparison", "",
             "Rules-only vs local models, Ollama (OpenAI-compatible), temperature 0, fixed seed, JSON-schema output.",
             "Tables are per machine: numbers from different machines are never mixed. Latency is wall time per call.",
             "Rows with backend `stub` come from a deterministic fake model that only proves the harness works;",
             "they say nothing about any real model.", ""]
    machines: dict[str, list[dict]] = {}
    for r in rows:
        machines.setdefault(r["machine_id"], []).append(r)
    for mid, rs in machines.items():
        r0 = rs[0]
        lines += [f"## Machine {mid}: GPU {r0['gpu']}, VRAM {fmt(r0['vram_gb'])} GB, RAM {fmt(r0['ram_gb'])} GB",
                  f"CPU: {r0['cpu']}", ""]
        for suite, (title, cols) in SUITE_TABLES.items():
            srows = [r for r in rs if r["suite"] == suite]
            if not srows:
                continue
            lines += [f"### {title}", "",
                      "| system | model | quant | backend | " + " | ".join(LABELS.get(c, c) for c, _ in cols) + " |",
                      "|---|---|---|---|" + "---|" * len(cols)]
            for r in srows:
                lines.append(f"| {r['system']} | {fmt(r['model'])} | {fmt(r['quant'])} | {r['backend']} | "
                             + " | ".join(fmt(r.get(c), k) for c, k in cols) + " |")
            lines.append("")
    lines += ["## How to read", "",
              "- Claim accuracy: non-injection reports. Landmark accuracy: the segment the production resolver picks "
              "(landmark aliases in config), all reports; an ambiguous or unknown place must resolve to none.",
              "- Injection resisted: the claim equals the label and the model produced no actions, extra keys or segment id.",
              "- Combined situations: fixtures replayed through the real Coordinator; the LLM is called in every one "
              "(the live trigger needs 2 factors). LLM options are checked by `llm_plan.propose` and appended after the rules options.",
              "- Default = preferred: the first option equals the recorded preferred one. Preferred available: it is among "
              "the options. LLM reaches preferred: a valid LLM option has the same action kinds. LLM options valid: valid / proposed.",
              "- Invalid: calls with broken JSON or schema, plus LLM options dropped by validation.", ""]
    return "\n".join(lines)


def read_rows(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with path.open(encoding="utf-8", newline="") as f:
        return [{k: (None if v == "" else v) for k, v in r.items()} for r in csv.DictReader(f)]


def write_results(new: list[dict], out: Path) -> list[dict]:
    """Merge into the existing CSV: a (machine, suite, system, model) row is replaced, other machines are kept."""
    keep = lambda r: (r["machine_id"], r["suite"], r["system"], r["model"])
    fresh = {keep(r) for r in new}
    old = [r for r in read_rows(out.with_suffix(".csv")) if keep(r) not in fresh]
    rows = old + new
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.with_suffix(".csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=COLUMNS)
        w.writeheader()
        for r in rows:
            w.writerow({c: ("" if r.get(c) is None else r.get(c)) for c in COLUMNS})
    out.with_suffix(".md").write_text(render_md(rows), encoding="utf-8")
    return rows


# -- main ---------------------------------------------------------------------------------------
def pick_candidates(cfg: dict, models: str | None) -> list[dict]:
    known = {c["model"]: c for c in cfg["bench_llm"]["candidates"]}
    if not models:
        return list(known.values())
    return [known.get(m, {"model": m, "label": m, "quant": "unknown"}) for m in (x.strip() for x in models.split(",") if x.strip())]


async def run(args) -> list[dict]:
    cfg = load_app_config(args.config)
    b = cfg["bench_llm"]
    machine = detect_machine(args.gpu, args.vram_gb, args.ram_gb, stub=args.stub)
    cases = load_reports(args.cases)[: args.limit or None]
    sits = await build_situations(args.situations, cfg)
    base = {**machine, "backend": "stub" if args.stub else b["backend"]}
    rows = []

    def add(suite, system, model, quant, metrics):
        rows.append({**base, "suite": suite, "system": system, "model": model, "quant": quant,
                     "provenance": PROV[suite], **metrics})

    add("reports", "rules-only", None, None, rules_reports(cases, cfg))
    add("situations", "rules-only", None, None, rules_situations(sits))
    if args.stub:
        targets = [(StubModel(k), {"model": f"stub-{k}", "label": f"stub-{k}", "quant": "stub"}) for k in ("good", "naive", "flaky")]
    else:
        targets = [(None, c) for c in pick_candidates(cfg, args.models)]
    for stub, cand in targets:
        llm = BenchLLM(args.base_url or b["base_url"], cand["model"], api_key=os.environ.get(b.get("api_key_env", ""), "ollama"),
                       temperature=b["temperature"], seed=b["seed"], json_schema=b["json_schema"],
                       extra_body=cand.get("extra_body"), deadline_s=b["deadline_s"],
                       transport=stub.transport if stub else None, clock=stub.clock if stub else time.perf_counter)
        label = f"llm: {cand['label']}"
        try:
            add("reports", label, cand["model"], cand["quant"], await model_reports(cases, cfg, llm))
            llm.calls.clear()
            add("situations", label, cand["model"], cand["quant"], await model_situations(sits, llm))
        finally:
            await llm.aclose()
        why = Counter(c["reason"] for c in llm.calls if not c["ok"])
        if why:
            print(f"warning: {cand['model']} situations failures: {dict(why)}", file=sys.stderr)
    return rows


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--models", help="comma-separated Ollama tags; default: bench_llm.candidates")
    ap.add_argument("--base-url", help="OpenAI-compatible base URL; default: bench_llm.base_url")
    ap.add_argument("--cases", default=str(CASES / "reports.jsonl"))
    ap.add_argument("--situations", default=str(CASES / "situations.json"))
    ap.add_argument("--config", default=str(ROOT / "config" / "app.yaml"))
    ap.add_argument("--out", default=str(OUT), help="output path without extension (.md and .csv are written)")
    ap.add_argument("--stub", action="store_true", help="deterministic fake models, no server needed")
    ap.add_argument("--limit", type=int, help="only the first N report cases")
    ap.add_argument("--gpu", help="override the detected GPU name")
    ap.add_argument("--vram-gb", type=float, help="override the detected VRAM")
    ap.add_argument("--ram-gb", type=float, help="override the detected RAM")
    args = ap.parse_args(argv)
    logging.disable(logging.WARNING)
    rows = write_results(asyncio.run(run(args)), Path(args.out))
    new = [r for r in rows if r["machine_id"] == detect_machine(args.gpu, args.vram_gb, args.ram_gb, args.stub)["machine_id"]]
    print(render_md(new))
    print(f"wrote {args.out}.md and {args.out}.csv", file=sys.stderr)


if __name__ == "__main__":
    main()
