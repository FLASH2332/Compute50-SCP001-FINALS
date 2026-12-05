# Clip library

Short clips for the camera demo (benchmark design 2.3). Each clip has a `<clip>.json` with the output of the models, run as they are, offline, by `vision/process_clips.py`. Nothing is run live and nothing is tuned.

Rebuild: `uv sync --group vision`, then `uv run python -m vision.fetch_clips --models` and `uv run python -m vision.process_clips`.

| Kind | Source | Licence | In git |
|---|---|---|---|
| normal | UVH-26 (IISc, Bengaluru CCTV) | CC BY 4.0 | yes, resized to 720 px |
| pothole | RDD2022 India (via Hugging Face `FelipeS09/urmind-rdd2022`) | CC BY 4.0 | yes, resized |
| crash | `justjuu/traffic-accident-cctv-object-detection` (Roboflow Universe set) | CC0 on the card; upstream licence and origin of the frames not verifiable from here | **no**: images are fetched locally, the console does not show them (`media_url` null); only the model output is committed |

To show the crash frames after checking their licence, set `redistribute: true` for `crash` in `sources.yaml`, rerun `process_clips`, and remove the crash lines in `.gitignore`.

Models (details and revisions in `sources.yaml`): crash classifier `tiya1012/vit-accident-image` (Apache-2.0), pothole detector `vinothvikas1987/pothole-detection-yolov8` (Apache-2.0), vehicle counts UVH-26 YOLOv11-S (Apache-2.0; cite arXiv:2511.02563). We claim no accuracy for them. On the 12 clips the crash classifier misses `crash-02` and flags `normal-04`; the pothole detector finds a pothole in one of four RDD2022 frames. Still images carry no motion, so `stopped_vehicles` is null for them (unknown, not zero).

Every clip shown on screen is "a clip from <source>, not filmed here". The camera observations it drives are tagged SYNTHETIC.
