"""Paces simulated time against wall time."""

import time

MIN_SPEED, MAX_SPEED = 1.0, 5.0


class Clock:
    def __init__(self, now=time.monotonic, sleep=time.sleep):
        self._now = now
        self._sleep = sleep
        self.speed = MIN_SPEED

    def set_speed(self, factor):
        if not MIN_SPEED <= factor <= MAX_SPEED:
            raise ValueError(f"speed factor must be {MIN_SPEED:g} to {MAX_SPEED:g}, got {factor}")
        self.speed = float(factor)

    def pace(self, work, sim_seconds):
        """Do one step of work, then wait out its time slot.

        Returns False if the work took longer than the slot. The step is never skipped.
        """
        started = self._now()
        work()
        spare = sim_seconds / self.speed - (self._now() - started)
        if spare < 0:
            return False
        self._sleep(spare)
        return True
