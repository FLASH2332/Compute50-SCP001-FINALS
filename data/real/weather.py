"""Fetch Open-Meteo archive weather for Silk Board and derive the default rain profile.

uv run python -m data.real.weather            (needs internet)
uv run python -m data.real.weather --derive   (rebuild the profile from the saved file)

Weather data by Open-Meteo.com (CC BY 4.0). Hourly, ~10 km reanalysis grid, not a gauge.
"""

import argparse
import json
import statistics
import time
import urllib.error
import urllib.request
from pathlib import Path

from world.network import CONFIG

HERE = Path(__file__).parent
RAW = HERE / "weather_silkboard_2023_2025.json"
PROFILE = HERE / "weather_typical_day.json"
START, END = "2023-01-01", "2025-12-31"
URL = ("https://archive-api.open-meteo.com/v1/archive?latitude={lat:.4f}&longitude={lon:.4f}"
       f"&start_date={START}&end_date={END}&hourly=precipitation,temperature_2m,wind_speed_10m"
       "&timezone=Asia%2FKolkata")


def centre():
    west, south, east, north = CONFIG["area"]["bbox"]
    return (south + north) / 2, (west + east) / 2


def fetch():
    lat, lon = centre()
    for wait in (0, 30, 60, 120):  # the free API answers 429 when shared addresses are busy
        time.sleep(wait)
        try:
            with urllib.request.urlopen(URL.format(lat=lat, lon=lon), timeout=60) as reply:
                return json.load(reply)
        except urllib.error.HTTPError as error:
            if error.code != 429:
                raise
    raise OSError("Open-Meteo kept answering 429")


def derive(reply):
    """Typical day: per hour of day the median rain (mm/h) over all days, plus how often it rains."""
    hourly = reply["hourly"]
    by_hour = {h: [] for h in range(24)}
    for stamp, mm in zip(hourly["time"], hourly["precipitation"]):
        by_hour[int(stamp[11:13])].append(float(mm or 0))
    return {
        "provenance": "REAL",
        "source": f"Open-Meteo archive, Silk Board centre of bbox, {START}..{END}",
        "credit": "Weather data by Open-Meteo.com (CC BY 4.0)",
        "note": "median over all days: the typical hour is dry; wet_share is the fraction of hours with rain >= 0.1 mm",
        "rain_mm_h": {str(h): statistics.median(v or [0.0]) for h, v in by_hour.items()},
        "wet_share": {str(h): round(sum(x >= 0.1 for x in v) / max(len(v), 1), 3) for h, v in by_hour.items()},
        "hours_total": sum(len(v) for v in by_hour.values()),
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--derive", action="store_true", help="skip the download")
    if not parser.parse_args().derive:
        RAW.write_text(json.dumps(fetch(), separators=(",", ":")), encoding="utf-8")
    reply = json.loads(RAW.read_text(encoding="utf-8"))
    PROFILE.write_text(json.dumps(derive(reply), indent=1) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
