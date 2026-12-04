"""B5: InfoAgent proposing template VMS, speed advisories, and dispatch recommendations."""

from __future__ import annotations

import time
from uuid import uuid4

from decision_contracts.messages import (
    Action,
    ActionKind,
    InterventionProposal,
    Provenance,
)


class InfoAgent:
    """Proposes traveller information and human-only dispatch recommendations."""

    def propose(
        self,
        incident_id: str,
        segment_id: str,
        sign_id: str | None,
        now_sim: float,
        correlation_id: str,
        speed_kmh: int = 40,
        recommend_dispatch: bool = False,
        service: str = "police_ambulance",
    ) -> InterventionProposal:
        actions: list[Action] = []
        safe_subset: list[str] = []

        if sign_id:
            vms_id = f"act-vms-{uuid4().hex[:8]}"
            actions.append(
                Action(
                    action_id=vms_id,
                    kind=ActionKind.VMS_TEMPLATE,
                    incident_id=incident_id,
                    ttl_s=300.0,
                    params={
                        "sign_id": sign_id,
                        "template_id": "RAIN_SLOW",
                        "slots": {"speed_kmh": str(speed_kmh)},
                    },
                )
            )
            safe_subset.append(vms_id)

        adv_id = f"act-adv-{uuid4().hex[:8]}"
        actions.append(
            Action(
                action_id=adv_id,
                kind=ActionKind.SPEED_ADVISORY,
                incident_id=incident_id,
                ttl_s=300.0,
                params={"segments": [segment_id], "speed_kmh": speed_kmh},
            )
        )
        safe_subset.append(adv_id)

        if recommend_dispatch:
            actions.append(
                Action(
                    action_id=f"act-dsp-{uuid4().hex[:8]}",
                    kind=ActionKind.DISPATCH_RECOMMEND,
                    incident_id=incident_id,
                    ttl_s=600.0,
                    params={
                        "service": service,
                        "location": segment_id,
                        "note": f"Incident {incident_id} on {segment_id}",
                    },
                )
            )

        return InterventionProposal(
            source="info",
            ts_sim=now_sim,
            ts_wall=time.time(),
            correlation_id=correlation_id,
            provenance=Provenance.SIM,
            proposal_id=f"prop-{uuid4().hex[:8]}",
            incident_id=incident_id,
            agent="info",
            actions=actions,
            reason_codes=["TRAVELLER_INFO"],
            urgency=0.5,
            safe_subset=safe_subset,
        )
