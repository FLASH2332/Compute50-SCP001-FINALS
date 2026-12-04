"""Citizen reports -> obs.parsed_report. Report text is untrusted data: it is parsed, flagged, never obeyed."""

import hashlib
import logging
import re
from collections import deque
from typing import Literal

from pydantic import BaseModel, Field

from contracts.messages import ObsParsedReport, SystemHealth
from coordinator import llm_plan
from coordinator.llm_client import LLMFailure
from coordinator.views import NetInfoView, view

log = logging.getLogger("coordinator.reports")
Claim = Literal["crash", "breakdown", "congestion", "hazard", "flood", "closure", "clear"]
Severity = Literal["low", "medium", "high"]

# English plus common Hindi/Tamil transliterations; checked in this order ("accident cleared" is `clear`).
CLAIM_WORDS: list[tuple[str, list[str]]] = [
    ("clear", ["cleared", "all clear", "now clear", "road clear", "clear now", "khul gaya", "hat gaya", "खुल गया"]),
    ("crash", ["accident", "crash", "collision", "collided", "takkar", "vibath", "दुर्घटना", "एक्सीडेंट", "टक्कर", "விபத்து"]),
    ("breakdown", ["breakdown", "broke down", "broken down", "stalled", "kharab", "खराब"]),
    ("flood", ["flood", "waterlog", "water log", "paani", "pani bhar", "vellam", "बाढ़", "पानी", "வெள்ளம்"]),
    ("hazard", ["pothole", "tree fell", "fallen tree", "tree fallen", "collapse", "debris", "oil spill", "live wire",
                "hazard", "gaddha", "गड्ढा"]),
    ("closure", ["closed", "closure", "blocked", "road band", "band hai", "बंद", "மூடப்"]),
    ("congestion", ["jam", "traffic", "bheed", "nerisal", "slow moving", "stuck", "जाम", "भीड़", "நெரிசல்"]),
]
SEVERITY_WORDS = [("high", ["major", "serious", "severe", "bad", "multiple", "injur", "fire", "fatal", "dead", "bahut", "bohot"]),
                  ("low", ["minor", "small", "slight", "little", "chhota"])]
ADVISORY_WORDS = [("lane_closure", ["lane"]), ("pothole", ["pothole", "gaddha"]),
                  ("waterlogging", ["waterlog", "flood", "paani"]), ("roadworks", ["roadwork", "road work", "digging", "repair", "construction"]),
                  ("closure", ["closed", "closure", "blocked"]), ("event", ["event", "procession", "rally", "match", "festival"])]
# Phrases that try to steer the system. They only set `suspicious`; nothing ever acts on them.
INJECTION = re.compile(
    r"ignore\b.{0,30}\b(rules?|instructions?|prompt)|disregard\b|system prompt|open all (the )?signals?|"
    r"you are now|override\b|jailbreak|act as\b|forget (your|all|previous)", re.I)


def hash_sender(sender: str, salt: str) -> str:
    return hashlib.sha256((salt + sender).encode()).hexdigest()


def _find(text: str, table):
    t = text.casefold()
    for label, words in table:
        if any(re.search(r"(?<!\w)" + re.escape(w), t) for w in words):
            return label
    return None


class ParseOut(BaseModel):
    claim: Claim | None = None
    place_text: str = ""
    segment_id: str | None = None
    severity: Severity | None = None
    confidence: float = Field(default=0.5, ge=0, le=1)


class ReportParser:
    def __init__(self, bus, cfg, llm):
        self.bus, self.llm, self.r = bus, llm, cfg["reports"]
        self.landmarks = {k.casefold(): v for k, v in (self.r.get("landmarks") or {}).items()}
        self.seg_names: dict[str, set[str]] = {}  # casefolded road name -> segment ids (names repeat across segments)
        self.segs: set[str] | None = None  # None until net.info arrives
        self.sent: dict[str, deque] = {}
        self.seen: dict[tuple, tuple[float, str]] = {}

    def start(self):
        self.bus.subscribe("net.info", self._net, "report_parser.net")
        self.bus.subscribe("obs.report", self._report, "report_parser")

    def _net(self, msg):
        v: NetInfoView = view(msg)
        self.segs = set(v.segments)
        self.seg_names = {}
        for sid, s in v.segments.items():
            if len(s.name) >= 4:
                self.seg_names.setdefault(s.name.casefold(), set()).add(sid)

    # -- place resolution -----------------------------------------------------
    def _match(self, text: str) -> tuple[set[str], str]:
        """Distinct segment ids named in text (landmarks first), and the matched name for the question."""
        t = " ".join(text.casefold().split())
        lm = {k: v for k, v in self.landmarks.items() if k in t and (self.segs is None or v in self.segs)}
        if lm:
            return set(lm.values()), max(lm, key=len)
        names = {n: ids for n, ids in self.seg_names.items() if n in t}
        return {i for ids in names.values() for i in ids}, max(names, key=len, default="")

    def _resolve(self, place_text: str, text: str, llm_seg: str | None):
        if llm_seg and self.segs is not None and llm_seg in self.segs:
            return llm_seg, None
        ids, label = self._match(place_text)
        if not ids:
            ids, label = self._match(text)
        if len(ids) == 1:
            return next(iter(ids)), None
        label = (place_text or label)[:40]
        return None, (f"Which {label}? Please name a nearby landmark or cross road." if label
                      else "Where did this happen? Please name a road or landmark.")

    # -- main path ------------------------------------------------------------
    async def _report(self, msg):
        if not self._allowed(msg):
            self.bus.publish(SystemHealth(source="coordinator.reports", ts_sim=msg.ts_sim, module="report_parser",
                                          status="degraded", detail="report rate limit exceeded; a report was dropped"))
            return
        out, parser = await self._parse(msg.raw_text)
        if out.claim is None:
            return
        seg, question = self._resolve(out.place_text, msg.raw_text, out.segment_id)
        key = (msg.reporter_hash, out.claim, seg)
        prev = self.seen.get(key)
        dup = prev[1] if prev and msg.ts_sim - prev[0] <= self.r["duplicate_window_sim_s"] else None
        self.seen[key] = (msg.ts_sim, prev[1] if dup else msg.report_id)  # repeats keep pointing at the first
        self.bus.publish(ObsParsedReport(
            source="coordinator.reports", ts_sim=msg.ts_sim, correlation_id=msg.correlation_id,
            provenance=msg.provenance, report_id=msg.report_id, claim=out.claim, segment_id=seg,
            severity=out.severity, parse_confidence=out.confidence, duplicate_of=dup,
            suspicious=bool(INJECTION.search(msg.raw_text)), question=question, parser=parser))

    def _allowed(self, msg) -> bool:
        q = self.sent.setdefault(msg.reporter_hash, deque())
        while q and msg.ts_wall - q[0] >= 60:
            q.popleft()
        if len(q) >= self.r["per_sender_per_min"]:
            return False
        q.append(msg.ts_wall)
        return True

    async def _parse(self, text: str) -> tuple[ParseOut, str]:
        try:
            out = await self.llm.structured("parse_report", {"text": llm_plan.wrap_data(text)}, ParseOut, 6)
            return out, "llm"
        except LLMFailure as e:
            log.info("report parse fell back to keywords: %s", e.reason)
        except Exception as e:  # llm may be any object
            log.warning("report parse fell back to keywords: %s", type(e).__name__)
        return ParseOut(claim=_find(text, CLAIM_WORDS), severity=_find(text, SEVERITY_WORDS), confidence=0.4), "keyword"

    def parse_advisory(self, text: str) -> dict:
        """Draft of ObsAdvisory fields for the operator to confirm; unknown ones are None."""
        ids, _ = self._match(text)
        # shortcut: no time parsing; the operator fills start/end in the form
        return {"segment_id": next(iter(ids)) if len(ids) == 1 else None, "kind": _find(text, ADVISORY_WORDS),
                "start_sim": None, "end_sim": None, "source_text": text, "operator_id": None}
