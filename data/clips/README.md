# Clip library

Short clips for the camera demo (benchmark design 2.3). Each clip has a `<clip>.json` with the output of the models, run as they are, offline, by `vision/process_clips.py`. Nothing is run live and nothing is tuned.

Rebuild: `uv sync --group vision`, then `uv run python -m vision.fetch_clips --models` and `uv run python -m vision.process_clips`.

| Kind | Source | Licence | In git |
|---|---|---|---|
| normal | UVH-26 (IISc, Bengaluru CCTV) | CC BY 4.0 | yes, resized to 720 px |
| pothole | RDD2022 India (via Hugging Face `FelipeS09/urmind-rdd2022`) | CC BY 4.0 | yes, resized |
| crash | Wikimedia Commons, one author per file (credit in each clip's json and in `sources.yaml`) | CC BY 2.0, CC BY-SA 3.0, CC BY-SA 4.0 (per file, read on its Commons page) | yes, resized to 720 px. BY-SA files stay under BY-SA when shared |

The crash photos replaced the earlier CCTV frames (2026-12-05), whose upstream licence could not be verified. They are street-level photos, not CCTV views, so the crash classifier (trained on CCTV frames) scores them low: crash-01 0.08, crash-02 0.05, crash-03 0.78, crash-04 0.89. Only crash-04 reaches the 0.8 that makes video mode create a crash; the others show the model saying no crash. No threshold was tuned.

Models (details and revisions in `sources.yaml`): crash classifier `tiya1012/vit-accident-image` (Apache-2.0), pothole detector `vinothvikas1987/pothole-detection-yolov8` (Apache-2.0), vehicle counts UVH-26 YOLOv11-S (Apache-2.0; cite arXiv:2511.02563). We claim no accuracy for them. With the earlier CCTV frames the crash classifier missed one of four and flagged `normal-04`; with the current photos see above; the pothole detector finds a pothole in one of four RDD2022 frames. Still images carry no motion, so `stopped_vehicles` is null for them (unknown, not zero).

Every clip shown on screen is "a clip from <source>, not filmed here". The camera observations it drives are tagged SYNTHETIC.
