"""Turns raw samples of one segment into a road.state entry."""

from world.messages import SegmentState
from world.network import CONFIG

_LOS = CONFIG["sensors"]["los_min_speed_ratio"]


def level_of_service(speed_ratio):
    """A to F from speed / free speed."""
    return next((grade for grade, floor in _LOS.items() if speed_ratio >= floor), "F")


class Window:
    """Samples of one detected segment between two road.state messages."""

    def __init__(self):
        self.vehicles = 0
        self.speed_sum = 0.0
        self.occupancy_sum = 0.0
        self.samples = 0
        self.queue = 0
        self.passed = set()

    def add(self, lanes, passed):
        """`lanes`: (vehicle count, mean speed, occupancy percent, halting count) per detector."""
        for count, speed, _, _ in lanes:
            if count:
                self.vehicles += count
                self.speed_sum += count * speed
        self.occupancy_sum += sum(lane[2] for lane in lanes) / len(lanes) / 100
        self.queue = sum(lane[3] for lane in lanes)
        self.passed.update(passed)
        self.samples += 1

    def state(self, now, free_speed, detector_km, speed_noise=0.0):
        speed = self.speed_sum / self.vehicles if self.vehicles else free_speed
        speed = max(0.0, speed + speed_noise)
        return SegmentState(
            speed_mps=speed,
            density=self.vehicles / self.samples / detector_km,
            queue_veh=self.queue,
            occupancy=min(1.0, self.occupancy_sum / self.samples),  # sublane can exceed 100%
            flow_veh_h=len(self.passed) * 3600 / self.samples,
            los=level_of_service(speed / free_speed),
            quality=1.0,
            last_update=now,
        )
