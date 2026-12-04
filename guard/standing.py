"""Standing approvals store (up to 2h, revocable, scoped, audited)."""

from __future__ import annotations

from dataclasses import dataclass, field
from uuid import uuid4

from decision_contracts.messages import Action, ActionKind, IncidentKind


@dataclass
class StandingApproval:
    standing_id: str
    operator_id: str
    action_kind: ActionKind
    incident_kinds: set[IncidentKind] | None  # None = any
    areas: set[str] | None  # segment/junction IDs; None = any
    created_at_wall: float
    expires_at_wall: float
    revoked: bool = False
    uses: list[dict[str, object]] = field(default_factory=list)

    def is_active(self, now_wall: float) -> bool:
        return not self.revoked and now_wall < self.expires_at_wall

    def matches(
        self,
        action: Action,
        incident_kind: IncidentKind | None,
        now_wall: float,
    ) -> bool:
        if not self.is_active(now_wall):
            return False
        if action.kind != self.action_kind:
            return False
        if self.incident_kinds is not None and incident_kind not in self.incident_kinds:
            return False
        if self.areas is not None:
            targets = _action_targets(action)
            if not targets or not targets.issubset(self.areas):
                return False
        return True


def _action_targets(action: Action) -> set[str]:
    targets: set[str] = set()
    p = action.params
    for key in ("junction_id", "segment_id", "from_segment", "sign_id"):
        val = p.get(key)
        if isinstance(val, str):
            targets.add(val)
    for key in ("junction_ids", "segments", "via_route"):
        val = p.get(key)
        if isinstance(val, list):
            targets.update(str(v) for v in val)
    return targets


class StandingApprovalStore:
    """Manages standing approvals with max 2h duration and full usage log."""

    def __init__(self, max_duration_s: float = 7200.0) -> None:
        self.max_duration_s = max_duration_s
        self._items: dict[str, StandingApproval] = {}

    def grant(
        self,
        operator_id: str,
        action_kind: ActionKind,
        now_wall: float,
        duration_s: float,
        incident_kinds: set[IncidentKind] | None = None,
        areas: set[str] | None = None,
    ) -> StandingApproval:
        if duration_s <= 0 or duration_s > self.max_duration_s:
            raise ValueError(
                f"Standing approval duration must be in (0, {self.max_duration_s}]"
            )
        sa = StandingApproval(
            standing_id=f"sa-{uuid4().hex[:8]}",
            operator_id=operator_id,
            action_kind=action_kind,
            incident_kinds=incident_kinds,
            areas=areas,
            created_at_wall=now_wall,
            expires_at_wall=now_wall + duration_s,
        )
        self._items[sa.standing_id] = sa
        return sa

    def revoke(self, standing_id: str) -> bool:
        sa = self._items.get(standing_id)
        if sa is None:
            return False
        sa.revoked = True
        return True

    def find_match(
        self,
        action: Action,
        incident_kind: IncidentKind | None,
        now_wall: float,
    ) -> StandingApproval | None:
        for sa in self._items.values():
            if sa.matches(action, incident_kind, now_wall):
                return sa
        return None

    def record_use(
        self, standing_id: str, action_id: str, decision_id: str, now_wall: float
    ) -> None:
        sa = self._items.get(standing_id)
        if sa is not None:
            sa.uses.append(
                {
                    "action_id": action_id,
                    "decision_id": decision_id,
                    "ts_wall": now_wall,
                }
            )
