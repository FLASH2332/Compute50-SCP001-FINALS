"""X1: Manual mode state manager (persists across restart, keeps active corridors on revert-all)."""

from __future__ import annotations

import json
import time
from pathlib import Path
from uuid import uuid4

from decision_contracts.messages import Action, ActionKind, Provenance, SystemMode


class ManualModeManager:
    """Manages auto/manual mode with persistence and safe revert-all."""

    def __init__(self, state_path: str | Path | None = None) -> None:
        self.state_path = Path(state_path) if state_path else None
        self.mode: str = "auto"
        self.operator_id: str = "system"
        self.reason: str = "initial"
        if self.state_path and self.state_path.exists():
            data = json.loads(self.state_path.read_text(encoding="utf-8"))
            self.mode = data.get("mode", "auto")
            self.operator_id = data.get("operator_id", "system")
            self.reason = data.get("reason", "")

    @property
    def is_manual(self) -> bool:
        return self.mode == "manual"

    def set_mode(
        self, mode: str, operator_id: str, reason: str, now_sim: float
    ) -> SystemMode:
        if mode not in ("auto", "manual"):
            raise ValueError(f"Invalid mode: {mode}")
        self.mode = mode
        self.operator_id = operator_id
        self.reason = reason
        if self.state_path:
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            self.state_path.write_text(
                json.dumps(
                    {
                        "mode": self.mode,
                        "operator_id": self.operator_id,
                        "reason": self.reason,
                    }
                ),
                encoding="utf-8",
            )
        return SystemMode(
            msg_id=str(uuid4()),
            source="api",
            ts_sim=now_sim,
            ts_wall=time.time(),
            correlation_id="system-mode",
            provenance=Provenance.REAL,
            mode=mode,  # type: ignore[arg-type]
            operator_id=operator_id,
            reason=reason,
        )

    @staticmethod
    def actions_to_revert_on_revert_all(active_actions: list[Action]) -> list[Action]:
        """Revert all active actions EXCEPT active emergency GREEN_CORRIDORs."""
        return [
            a for a in active_actions if a.kind != ActionKind.GREEN_CORRIDOR
        ]
