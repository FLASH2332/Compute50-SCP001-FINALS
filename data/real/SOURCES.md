# Real data sources

Every file here is REAL in the provenance sense (copied or computed from a named public source). Fetch date 2026-12-04.

| File | Script | Source URL | Fetched | Licence | Credit |
|---|---|---|---|---|---|
| `weather_silkboard_2023_2025.json` (hourly precipitation, temperature, wind, 2023-01-01..2025-12-31) | `weather.py` | https://archive-api.open-meteo.com/v1/archive (latitude 12.9220, longitude 77.6225 = centre of the bbox in `config/world.yaml`; the API snapped to its grid cell at 12.8998, 77.6567, about 4 km away, ~10 km resolution reanalysis, not a rain gauge) | 2026-12-04 | CC BY 4.0 | Weather data by Open-Meteo.com (CC BY 4.0) |
| `weather_typical_day.json` (hour of day -> median rain mm/h, share of wet hours) | `weather.py --derive` | derived from the file above | 2026-12-04 | CC BY 4.0 | Weather data by Open-Meteo.com (CC BY 4.0) |
| `uvh26_vehicle_mix.json` (class counts, mapping, shares) | `vehicle_mix.py` | https://huggingface.co/datasets/iisc-aim/UVH-26 (`UVH-26-Train/UVH-26-MV-Train.json`, `UVH-26-Val/UVH-26-MV-Val.json`, majority-vote COCO annotations, revision 59f82c5) | 2026-12-04 | CC BY 4.0 | UVH-26, AIM @ IISc: Sharma et al., arXiv:2511.02563 |
| `bmtc_corridor.json` (stops in the bbox, route variants and trip times through it) | `bmtc.py` | https://github.com/Vonter/bmtc-gtfs (`gtfs/bmtc.zip`, commit 9932a4f, feed 2026-12-04) | 2026-12-04 | ODbL (the repository's LICENSE); data from the Namma BMTC 2.0 app | Contains information from BMTC via Vonter/bmtc-gtfs (ODbL) |

The ODbL is share-alike for a derived database: `bmtc_corridor.json` and `world/net/busstops.add.xml` / the bus entries in `world/net/demand_*.rou.xml.gz` are derived from it. Keep the credit if they are redistributed.
