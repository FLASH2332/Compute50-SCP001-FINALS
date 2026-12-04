"""SUMO settings shared by the live simulation and its look-ahead copies."""

import traci.exceptions
from traci.exceptions import TraCIException

# Needed on both the run that saves state and the run that loads it, so a
# loaded copy follows the live run. Load into a new SUMO process, not in place.
STATE_ARGS = ("--save-state.rng", "--save-state.precision=8")


def sim_errors():
    """The error classes a failed TraCI call may raise, for `except sim_errors():`.

    Look-ahead workers drive SUMO through libsumo, which raises its own class and,
    once imported, puts it in place of traci's.
    """
    return tuple({TraCIException, traci.exceptions.TraCIException})
