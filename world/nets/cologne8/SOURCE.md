# cologne8

- What: 8 signalised junctions in Cologne, one hour of morning demand (07:00 to 08:00, trips only), SUMO 1.9 network.
- Taken from RESCO (Ault and Sharon, NeurIPS 2021 datasets track): https://github.com/Pi-Star-Lab/RESCO
  folder `resco_benchmark/environments/cologne8/`, commit `f1ed9a174f8de41fc9d8689373b836bc882570dc`.
- Licence: the folder's own LICENSE is **CC BY-NC-SA 3.0** (non-commercial, share-alike, attribution); the RESCO repository is GPL-3.0.
  Cologne data is derived from the TAPAS Cologne scenario via RESCO; credit RESCO and the original authors.
- Not committed: our repository has no licence that fits both, so the files are in `.gitignore`.
  Fetch them (pinned commit, SHA-256 checked) with `uv run python -m world.nets.fetch cologne8`.
- Files made from it (also not committed): `generated/` (detectors, vtypes, profiles, net info) by `world/net_loader.py`.
