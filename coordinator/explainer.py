"""Plain-words explanation of one decision thread. The template is always available; the LLM may only
paraphrase it, and its text is accepted only if every number and id in it already appears in the trace."""

import asyncio
import json
import logging
import re

from pydantic import BaseModel

log = logging.getLogger("coordinator.explainer")
DEADLINE_S = 6
NUM = re.compile(r"\d+(?:\.\d+)?")
VERBS = {"approve": "approved it", "approve_safe": "approved only the safe part", "reject": "rejected it",
         "revert": "reverted it"}


class ExplainOut(BaseModel):
    text: str


def _n(x) -> str:
    return f"{x:g}" if isinstance(x, (int, float)) else str(x)


def _norm(s: str) -> str:
    return f"{float(s):g}"


def _grounded(text: str, trace: dict) -> bool:
    if not text.strip():
        return False
    corpus = json.dumps(trace, default=str, ensure_ascii=False)
    nums = {_norm(n) for n in NUM.findall(corpus)}
    if any(_norm(n) not in nums for n in NUM.findall(text)):
        return False
    for tok in re.findall(r"[\w#.\-/]+", text):
        tok = tok.strip(".-/")
        idlike = (re.fullmatch(r"R\d{2}", tok) or "#" in tok or "_" in tok
                  or (re.search(r"\d", tok) and re.search(r"[A-Za-z]", tok)))
        if idlike and tok not in corpus:
            return False
    return True


class Explainer:
    def __init__(self, llm):
        self.llm = llm

    def template(self, t: dict) -> str:
        out = []
        inc = t.get("incident")
        if inc:
            out.append(f"{(inc.get('kind') or 'incident').capitalize()} on segment {inc.get('segment_id')} "
                       f"({inc.get('status')}, confidence {_n(inc.get('confidence'))}).")
        opts = t.get("options") or []
        by_id = {o["option_id"]: o for o in opts}
        choice = t.get("choice") or {}
        guarded = t.get("guarded") or {}
        g_actions = guarded.get("actions") or []
        failed = {c["rule_id"]: c.get("detail", "") for ga in g_actions for c in ga.get("checks") or []
                  if not c.get("passed")}

        chosen = by_id.get(choice.get("chosen_option_id"))
        if chosen:
            score = (chosen.get("score") or {}).get("total")
            s = f'The system chose "{chosen["label"]}" ({chosen.get("origin")}'
            s += f", score {_n(score)})" if score is not None else ")"
            delay = (chosen.get("eval") or {}).get("delay_s")
            out.append(s + (f", expected delay {_n(delay)} s." if delay is not None else "."))
        else:
            out.append("No action was chosen." if opts or choice else "No action was proposed for this thread.")

        covered = set()
        for o in opts:
            blocked = o.get("blocked_by") or (choice.get("scores") or {}).get(o["option_id"], {}).get("blocked_by") or []
            if blocked:
                covered |= {a["action_id"] for a in o.get("actions") or []}
                why = "; ".join(f"{r}: {failed[r]}" if failed.get(r) else r for r in blocked)
                out.append(f'Option "{o["label"]}" was blocked by {why}.')
        for ga in g_actions:
            a = ga["action"]
            if ga.get("tier") == "BLOCKED" and a["action_id"] not in covered:
                rules = "; ".join(f"{c['rule_id']}: {c.get('detail', '')}" for c in ga.get("checks") or [] if not c.get("passed"))
                out.append(f"The guard blocked action {a['action_id']} ({a['kind']}): {rules or 'a safety rule failed'}.")

        responses = t.get("responses") or []
        commands = t.get("commands") or []
        for r in responses:
            line = f"Operator {r.get('operator_id')} {VERBS.get(r.get('response'), r.get('response'))}"
            out.append(line + (f": {r['reason']}." if r.get("reason") else "."))
        if not responses:
            if any("timeout" in str(c.get("authorised_by", "")) for c in commands):
                out.append("The approval timed out, so only the safe part ran.")
            else:
                if commands:
                    out.append("The automatic actions were applied.")
                run = {c["action"]["action_id"] for c in commands}
                if any(ga.get("tier") in ("APPROVE", "HUMAN_ONLY") and ga["action"]["action_id"] not in run
                       for ga in g_actions):
                    out.append(f"Waiting for operator approval (timeout {_n(guarded.get('timeout_s'))} s).")
        outcome = t.get("outcome")
        out.append(f"Measured result: {outcome.get('verdict')}." if outcome else "The result is not yet measured.")
        return " ".join(out)

    async def explain(self, trace: dict) -> dict:
        draft = self.template(trace)
        try:
            out = await asyncio.wait_for(self.llm.structured("explain", {"draft": draft}, ExplainOut, DEADLINE_S),
                                         DEADLINE_S)
        except Exception as e:  # LLMFailure or anything else: the template is always a valid answer
            log.info("explanation uses template: %s", getattr(e, "reason", type(e).__name__))
            return {"text": draft, "source": "template"}
        if _grounded(out.text, trace):
            return {"text": out.text, "source": "llm"}
        log.info("llm explanation discarded: not grounded in trace")
        return {"text": draft, "source": "template"}
