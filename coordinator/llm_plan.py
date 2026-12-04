"""LLM option layer. The model only suggests extra options; every id, kind and number it returns is checked
here, and ids are assigned by us. It never executes anything and never replaces the rule options."""

import asyncio
import logging
import math
import re
from typing import Any

from pydantic import BaseModel

from contracts.messages import Action, PlanOption
from coordinator.llm_client import LLMFailure

log = logging.getLogger("coordinator.llm_plan")

# required params per action kind (spec section 8)
KINDS = {
    "SIGNAL_RETIME": ("junction_id", "green_deltas", "duration_s"),
    "GREEN_CORRIDOR": ("vehicle_id", "junction_ids", "max_hold_s"),
    "DIVERSION": ("from_segment", "via", "share"),
    "VMS_TEMPLATE": ("sign_id", "template_id"),
    "VMS_FREETEXT": ("sign_id", "text"),
    "SPEED_ADVISORY": ("segments", "speed_kmh"),
    "VSL": ("segments", "limit_kmh"),
    "LANE_CLOSURE": ("segment", "lane"),
    "LANE_REVERSAL": ("segment", "lane"),
    "DISPATCH_RECOMMEND": ("service", "location"),
}
JUNCTION_KEYS = ("junction_id", "junction_ids")
SEGMENT_KEYS = ("segment", "from_segment", "via", "segments")
MAX_LLM_OPTIONS = 2


class LlmAction(BaseModel):
    kind: str
    params: dict[str, Any]
    ttl_s: float = 300


class LlmOption(BaseModel):
    label: str
    actions: list[LlmAction]


class LlmPlanOut(BaseModel):
    options: list[LlmOption]


def wrap_data(text: str) -> str:
    """Untrusted report text goes into the context only inside <data>; it cannot close the tag itself."""
    return "<data>" + re.sub(r"</?\s*data\s*>", "[data]", text[:280], flags=re.I) + "</data>"


def _ids(v) -> list[str]:
    return [v] if isinstance(v, str) else [x for x in v if isinstance(x, str)] if isinstance(v, list) else []


def _finite(v) -> bool:
    if isinstance(v, float):
        return math.isfinite(v)
    if isinstance(v, dict):
        return all(_finite(x) for x in v.values())
    if isinstance(v, list):
        return all(_finite(x) for x in v)
    return True


def _action_ok(a: LlmAction, known: dict) -> bool:
    if a.kind not in KINDS or any(k not in a.params for k in KINDS[a.kind]) or not _finite(a.params):
        return False
    p = a.params
    return (all(i in known["junctions"] for k in JUNCTION_KEYS for i in _ids(p.get(k, [])))
            and all(i in known["segments"] for k in SEGMENT_KEYS for i in _ids(p.get(k, [])))
            and (p.get("sign_id") is None or p["sign_id"] in known["signs"])
            and (p.get("vehicle_id") is None or p["vehicle_id"] in known["vehicles"]))


async def propose(llm, context: dict, deadline_s: float, prefix: str = "", known: dict | None = None) -> list[PlanOption]:
    """Valid LLM options (origin="llm"), or [] on any failure. `known` = full id sets from net.info;
    without it the ids listed in the context are the only ones allowed."""
    known = known or {}
    known = {"segments": set(known.get("segments") or context.get("segments", [])),
             "junctions": set(known.get("junctions") or context.get("junctions", [])),
             "signs": set(context.get("signs", [])), "vehicles": set(context.get("vehicles", []))}
    try:
        out = await asyncio.wait_for(llm.structured("plan", context, LlmPlanOut, deadline_s), deadline_s)
    except LLMFailure as e:
        log.info("llm plan unavailable: %s", e.reason)
        return []
    except Exception as e:  # llm may be any object; a model problem must never stop the rules plan
        log.warning("llm plan failed: %s", type(e).__name__)
        return []
    incident = (context.get("incident") or {}).get("incident_id")
    options = []
    for o in out.options:
        if not o.actions or len(o.actions) > 6 or not all(_action_ok(a, known) for a in o.actions):
            log.info("llm option discarded")
            continue
        i = len(options) + 1
        options.append(PlanOption(
            option_id=f"{prefix}llm{i}", label=o.label[:80] or "LLM option", origin="llm", source_proposals=[],
            safe_subset=[],  # a timeout fallback must never auto-run model-invented actions
            actions=[Action(kind=a.kind, action_id=f"{prefix}llm{i}-a{j}", ttl_s=a.ttl_s, incident_id=incident,
                            params=a.params) for j, a in enumerate(o.actions, 1)]))
        if len(options) == MAX_LLM_OPTIONS:
            break
    return options
