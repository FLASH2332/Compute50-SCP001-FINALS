"""B2: Normal speed profiles per (segment_id, hour)."""

from __future__ import annotations

import csv
import gzip
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

DEFAULT_PROFILES_PATH = Path(__file__).resolve().parent.parent / "data" / "profiles.csv.gz"


@dataclass(frozen=True)
class SpeedProfile:
    mean_mps: float
    std_mps: float
    samples: int = 1
    assumed: bool = False


class SpeedProfileStore:
    """Stores historical (mean, std) speed profiles by (segment_id, hour)."""

    def __init__(self) -> None:
        self._profiles: dict[tuple[str, int], SpeedProfile] = {}

    def set_profile(
        self,
        segment_id: str,
        hour: int,
        mean_mps: float,
        std_mps: float,
        samples: int = 1,
        assumed: bool = False,
    ) -> None:
        self._profiles[(segment_id, hour % 24)] = SpeedProfile(
            mean_mps=mean_mps,
            std_mps=max(0.5, std_mps),
            samples=samples,
            assumed=assumed,
        )

    def get(self, segment_id: str, hour: int) -> SpeedProfile | None:
        return self._profiles.get((segment_id, hour % 24))

    def z_score(self, segment_id: str, hour: int, speed_mps: float) -> float | None:
        prof = self.get(segment_id, hour)
        if prof is None or prof.samples == 0:
            return None
        return (speed_mps - prof.mean_mps) / prof.std_mps

    def load_from_person_a_csv(self, path: str | Path | None = None) -> int:
        """Load Person A's `data/profiles.csv.gz` (deduped across identical weekdays)."""
        if path is None:
            path = DEFAULT_PROFILES_PATH
        loaded = 0
        with gzip.open(Path(path), "rt", encoding="utf-8", newline="") as handle:
            for row in csv.DictReader(handle):
                if int(row.get("weekday", 0)) != 0:
                    continue
                self.set_profile(
                    segment_id=row["segment_id"],
                    hour=int(row["hour"]),
                    mean_mps=float(row["mean_speed_mps"]),
                    std_mps=float(row["std_speed_mps"]),
                    samples=int(row["samples"]),
                    assumed=row.get("assumed", "0") == "1",
                )
                loaded += 1
        return loaded

    @classmethod
    def from_person_a_default(cls) -> "SpeedProfileStore":
        """A new store holding Person A's default profiles (empty if the file is missing).

        The 2 s CSV parse happens once per process; each call returns an independent copy.
        """
        store = cls()
        store._profiles = dict(_load_default_profiles())
        return store


@lru_cache(maxsize=1)
def _load_default_profiles() -> dict[tuple[str, int], SpeedProfile]:
    if not DEFAULT_PROFILES_PATH.exists():
        return {}
    store = SpeedProfileStore()
    store.load_from_person_a_csv(DEFAULT_PROFILES_PATH)
    return store._profiles
