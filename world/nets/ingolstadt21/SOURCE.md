# ingolstadt21

- What: 21 signalised junctions in Ingolstadt, one hour of afternoon demand (16:00 to 17:00, trips only), SUMO 1.9 network.
- Taken from RESCO (Ault and Sharon, NeurIPS 2021 datasets track): https://github.com/Pi-Star-Lab/RESCO
  folder `resco_benchmark/environments/ingolstadt21/`, commit `f1ed9a174f8de41fc9d8689373b836bc882570dc`.
- Licence: the folder's own LICENSE is **GPL-3.0** (this is the InTAS Ingolstadt scenario, as redistributed by RESCO); the RESCO repository is GPL-3.0.
- Not committed: our repository has no stated licence, so GPL obligations would be unclear; the files are in `.gitignore`.
  Fetch them (pinned commit, SHA-256 checked) with `uv run python -m world.nets.fetch ingolstadt21`.
- Files made from it (also not committed): `generated/` (detectors, vtypes, profiles, net info) by `world/net_loader.py`.
