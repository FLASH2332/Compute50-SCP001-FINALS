"""One module per action family."""

from world.actions.base import Refused
from world.actions.dispatch import Dispatch
from world.actions.diversion import Diversion
from world.actions.lanes import LaneClosure, LaneReversal
from world.actions.signals import GreenCorridor, SignalRetime
from world.actions.speed import Sign, SpeedLimit

KINDS = {
    "SIGNAL_RETIME": SignalRetime,
    "GREEN_CORRIDOR": GreenCorridor,
    "DIVERSION": Diversion,
    "VMS_TEMPLATE": Sign,
    "VMS_FREETEXT": Sign,
    "SPEED_ADVISORY": SpeedLimit,
    "VSL": SpeedLimit,
    "LANE_CLOSURE": LaneClosure,
    "LANE_REVERSAL": LaneReversal,
    "DISPATCH_RECOMMEND": Dispatch,
}

__all__ = ["KINDS", "Refused"]
