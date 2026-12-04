"""Normal speed per segment, hour and weekday, from seeded simulation runs (all SIM data).

    uv run python -m data.history        # rewrites data/profiles.csv.gz

The demand has no day-of-week pattern and only four times of day, so every weekday gets the
same values and hours that were not simulated borrow a profile (`assumed` is true for them).
"""

import csv
import gzip
import io
from typing import NamedTuple

from world.bridge import World
from world.network import CONFIG, PROFILES, ROOT, load_network_info
from world.sensors import Sensors

SETTINGS = CONFIG["history"]
PROFILE_FILE = ROOT / "data" / "profiles.csv.gz"
COLUMNS = ("segment_id", "hour", "weekday", "mean_speed_mps", "std_speed_mps", "samples",
           "source_profile", "assumed", "provenance")


class Profile(NamedTuple):
    mean_speed_mps: float
    std_speed_mps: float
    samples: int  # 0: no vehicle seen, mean is the free speed
    source_profile: str
    assumed: bool


def _hour_profile(hour):
    for name, hours in SETTINGS["profile_hours"].items():
        if hour in hours:
            return name
    return SETTINGS["other_hours"]


def _speeds(profile, seeds, seconds, warmup_s):
    """segment id -> [count, sum, sum of squares] of the speeds road.state reported."""
    found = {}

    def collect(message):
        if message.type != "road.state" or message.ts_sim <= PROFILES[profile] + warmup_s:
            return
        for segment, state in message.segments.items():
            if state.speed_mps is not None:
                entry = found.setdefault(segment, [0, 0.0, 0.0])
                entry[0] += 1
                entry[1] += state.speed_mps
                entry[2] += state.speed_mps ** 2

    for seed in seeds:
        world = World(publish=lambda message: None)
        # every vehicle is a probe, so segments without detectors are measured too
        Sensors(publish=collect, seed=seed, probe_share=1.0).attach(world)
        try:
            world.start(seed=seed, scenario=profile)
            for _ in range(seconds):
                world.step()
        finally:
            world.close()
    return found


def build_profiles(seeds=None, seconds=None, warmup_s=None):
    """(segment id, hour, weekday) -> Profile for every segment."""
    seeds = SETTINGS["seeds"] if seeds is None else seeds
    seconds = SETTINGS["seconds"] if seconds is None else seconds
    warmup_s = SETTINGS["warmup_s"] if warmup_s is None else warmup_s
    segments = load_network_info().segments
    measured = {name: _speeds(name, seeds, seconds, warmup_s) for name in PROFILES}
    profiles = {}
    for hour in range(24):
        name = _hour_profile(hour)
        start = PROFILES[name]
        simulated = start < (hour + 1) * 3600 and start + seconds > hour * 3600
        for segment, info in segments.items():
            count, total, squares = measured[name].get(segment, (0, 0.0, 0.0))
            mean = total / count if count else info.free_speed_mps
            std = max(0.0, squares / count - mean**2) ** 0.5 if count else 0.0
            profile = Profile(mean, std, count, name, not simulated)
            for weekday in range(7):
                profiles[segment, hour, weekday] = profile
    return profiles


def write_profiles(profiles, path=PROFILE_FILE):
    # mtime=0 so the same data gives the same file
    with gzip.GzipFile(path, "wb", mtime=0) as raw, io.TextIOWrapper(raw, "utf-8", newline="") as text:
        writer = csv.writer(text)
        writer.writerow(COLUMNS)
        for key in sorted(profiles):
            p = profiles[key]
            writer.writerow([*key, f"{p.mean_speed_mps:.3f}", f"{p.std_speed_mps:.3f}", p.samples,
                             p.source_profile, int(p.assumed), "SIM"])


def load_profiles(path=PROFILE_FILE):
    with gzip.open(path, "rt", encoding="utf-8", newline="") as handle:
        return {
            (r["segment_id"], int(r["hour"]), int(r["weekday"])): Profile(
                float(r["mean_speed_mps"]), float(r["std_speed_mps"]), int(r["samples"]),
                r["source_profile"], r["assumed"] == "1",
            )
            for r in csv.DictReader(handle)
        }


if __name__ == "__main__":
    built = build_profiles()
    write_profiles(built)
    print(f"{len(built)} rows -> {PROFILE_FILE}")
