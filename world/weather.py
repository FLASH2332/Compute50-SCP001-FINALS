"""Rain: what it is (obs.weather) and how it changes driving."""

import json
from pathlib import Path

from world.messages import ObsWeather
from world.network import CONFIG

SETTINGS = CONFIG["weather"]
# REAL: typical-day rain from Open-Meteo archive 2023-2025 (data/real/weather.py)
DEFAULT_PROFILE = Path(__file__).resolve().parent.parent / "data" / "real" / "weather_typical_day.json"


class WeatherUnavailable(Exception):
    pass


def load_history(cache_path, fetch):
    """hour of day -> rain mm/h, from an Open-Meteo style reply.

    `fetch()` returns the reply. A good reply is cached; if fetching fails the cache is used.
    """
    cache_path = Path(cache_path)
    try:
        reply = fetch()
        cache_path.write_text(json.dumps(reply), encoding="utf-8")
    except (OSError, ValueError) as error:
        if not cache_path.exists():
            raise WeatherUnavailable(f"no weather and no cache: {error}") from None
        reply = json.loads(cache_path.read_text(encoding="utf-8"))
    hourly = reply["hourly"]
    return {int(t[11:13]): float(mm or 0) for t, mm in zip(hourly["time"], hourly["precipitation"])}


def default_history():
    """hour of day -> rain mm/h of the typical real day, or None if the file is missing."""
    if not DEFAULT_PROFILE.exists():
        return None
    profile = json.loads(DEFAULT_PROFILE.read_text(encoding="utf-8"))
    return {int(hour): float(mm) for hour, mm in profile["rain_mm_h"].items()}


def condition(rain_mm_h):
    if rain_mm_h <= 0:
        return "clear"
    return "heavy_rain" if rain_mm_h >= SETTINGS["heavy_rain_mm_h"] else "rain"


class Weather:
    def __init__(self, publish, injector=None):
        self._publish = publish
        if injector:
            injector.on_event(self._on_event)
        self._clear()

    def attach(self, world):
        world.on_start(lambda _: self._clear())
        world.on_step(self.on_step)

    def set_rain(self, rain_mm_h, provenance="SYNTHETIC"):
        self.rain_mm_h, self._provenance, self._history = float(rain_mm_h), provenance, None

    def use_history(self, history):
        """Follow cached real observations by simulated hour of day."""
        self._history = dict(history)

    def copy_state(self):
        """What a look-ahead copy needs to carry on this weather."""
        return {"rain_mm_h": self.rain_mm_h, "provenance": self._provenance,
                "history": self._history, "dry": dict(self._dry)}

    def adopt_state(self, state, world):
        """Carry on the weather of `copy_state` (in a look-ahead copy) and re-apply it to every vehicle.

        A saved state keeps each driver's values only to a few decimals, so they are set again
        from the dry values. It also forgets `apparentDecel` (the braking others expect), which
        rain leaves at the dry `decel`.
        """
        self._clear()
        self.rain_mm_h, self._provenance = state["rain_mm_h"], state["provenance"]
        self._history = state["history"]
        self._dry = dict(state["dry"])
        self._applied = dict.fromkeys(self._dry, "carried")
        self._now = world.ts_sim
        self._drive(world.conn.vehicle)
        for vehicle in set(world.conn.vehicle.getIDList()) & set(self._dry):
            world.conn.vehicle.setApparentDecel(vehicle, self._dry[vehicle][1])

    def _on_event(self, ts_sim, event):
        if event["type"] == "rain":
            self.set_rain(event["rain_mm_h"])

    def _clear(self):
        # Default rain is the real typical day; set_rain() or a rain event replaces it.
        self.rain_mm_h, self._provenance, self._history = 0.0, "SYNTHETIC", default_history()
        self._now = 0.0
        self._sent = None  # (ts_sim, rain, provenance) last published
        self._dry = {}  # vehicle id -> its own driving values
        self._applied = {}  # vehicle id -> condition applied to it

    def on_step(self, world):
        now = world.ts_sim
        if now <= self._now:  # restored from a snapshot: re-apply from scratch
            self._applied, self._sent = {}, None
        self._now = now
        if self._history is not None:
            self.rain_mm_h = self._history.get(int(now // 3600) % 24, 0.0)
            self._provenance = "REAL"
        self._drive(world.conn.vehicle)
        self._announce(now)

    def _announce(self, now):
        current = (self.rain_mm_h, self._provenance)
        if self._sent and self._sent[1] == current and now - self._sent[0] < SETTINGS["publish_every_s"]:
            return
        self._sent = (now, current)
        name = condition(self.rain_mm_h)
        visibility = SETTINGS["clear_visibility_m"] if name == "clear" else SETTINGS[name]["visibility_m"]
        self._publish(ObsWeather(
            source="world", ts_sim=now, provenance=self._provenance,
            rain_mm_h=self.rain_mm_h, visibility_m=visibility, condition=name,
        ))

    def _drive(self, vehicles):
        """Apply the weather once to each vehicle, always starting from its dry values."""
        name = condition(self.rain_mm_h)
        if name == "clear" and not self._applied:
            return
        present = set(vehicles.getIDList())
        for store in (self._dry, self._applied):
            for gone in set(store) - present:
                del store[gone]
        for vehicle in sorted(present):
            if self._applied.get(vehicle, "clear") == name:
                continue
            if vehicle not in self._dry:
                self._dry[vehicle] = (
                    vehicles.getSpeedFactor(vehicle), vehicles.getDecel(vehicle),
                    vehicles.getTau(vehicle), vehicles.getMinGap(vehicle),
                )
            speed_factor, decel, tau, gap = self._dry[vehicle]
            if name != "clear":
                effect = SETTINGS[name]
                speed_factor *= effect["speed_factor"]
                decel *= effect["decel"]
                tau *= effect["tau"]
                gap *= effect["min_gap"]
            vehicles.setDecel(vehicle, decel)  # first: the first type setter gives the vehicle its own copy of the
            vehicles.setTau(vehicle, tau)      # type, and that copy resets the speed factor of a vehicle that
            vehicles.setMinGap(vehicle, gap)   # still shares its type (the scheduled buses)
            vehicles.setSpeedFactor(vehicle, speed_factor)
            if name == "clear":
                del self._applied[vehicle]
            else:
                self._applied[vehicle] = name
