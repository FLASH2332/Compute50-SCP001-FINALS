"""SUMO settings shared by the live simulation and its look-ahead copies."""

# Needed on both the run that saves state and the run that loads it, so a
# loaded copy follows the live run. Load into a new SUMO process, not in place.
STATE_ARGS = ("--save-state.rng", "--save-state.precision=8")
