"""Counts near misses from SUMO's SSM device (time to collision, post-encroachment time)."""

from world.messages import SegmentConflicts


class ConflictTracker:
    def __init__(self, ttc_threshold_s):
        self._threshold = ttc_threshold_s
        self._active = set()
        self._found = {}  # segment id -> [count, min ttc, min pet]

    def sample(self, conn, edges):
        """`edges`: vehicle id -> segment it is on, for every vehicle this step."""
        pairs = {}
        for vehicle, segment in edges.items():
            ttc = conn.vehicle.getParameter(vehicle, "device.ssm.minTTC")
            if ttc and float(ttc) < self._threshold:
                # Both vehicles of an encounter report the same value.
                pairs.setdefault((segment, ttc), []).append(vehicle)
        active = set()
        for (segment, ttc), vehicles in pairs.items():
            found = self._found.setdefault(segment, [0, None, None])
            if not self._active.intersection(vehicles):
                found[0] += 1
            found[1] = min(float(ttc), found[1] if found[1] is not None else float(ttc))
            for vehicle in vehicles:
                pet = conn.vehicle.getParameter(vehicle, "device.ssm.minPET")
                if pet:
                    found[2] = min(float(pet), found[2] if found[2] is not None else float(pet))
            active.update(vehicles)
        self._active = active

    def drain(self):
        report = [
            SegmentConflicts(segment_id=s, conflict_count=c, ttc_min_s=ttc, pet_min_s=pet)
            for s, (c, ttc, pet) in sorted(self._found.items())
            if c
        ]
        self._found = {}
        return report
