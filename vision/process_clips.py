"""Run the models, as they are, over the clip library and write one `<clip>.json` beside each clip.

    uv run --group vision python -m vision.process_clips [clip_id ...]

Offline only: the demo reads the JSON, never runs a model. Nothing here is tuned or scored.
A model that cannot be loaded leaves its part of the output as null; if none loads, "model" is null.
Stopped vehicles need two frames, so for a still image they are null (unknown), not 0.
"""

import json
import logging
import os
import sys
from pathlib import Path

import yaml
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
CLIPS = ROOT / "data" / "clips"
WEIGHTS = ROOT / "vision" / "weights"
IMAGES = (".jpg", ".jpeg", ".png")
VIDEOS = (".mp4", ".avi", ".mov", ".webm")
FPS_USED = 1.0  # frames per second taken from a video
MAX_SECONDS = 15
VEHICLE_CONF = 0.25
POTHOLE_CONF = 0.4  # the model card's advice for few false alarms
POTHOLE_CLASS = 3
STOP_MOVE_PX = 3.0  # a vehicle whose box centre moved less than this between frames is stopped
ACCIDENT_LABEL = 1  # the config has no label names; index 1 chosen because index 0 scored our labelled normal and crash frames the wrong way round (see sources.yaml)
log = logging.getLogger("vision.process_clips")


class Models:
    """The three models, loaded on first use. A missing one is None."""

    def __init__(self, weights=WEIGHTS):
        self._weights = Path(weights)
        self._cache = {}

    def _load(self, name, make):
        if name not in self._cache:
            try:
                self._cache[name] = make()
            except Exception as error:  # a model that cannot load is reported, never faked
                log.warning("model %s not available: %s", name, error)
                self._cache[name] = None
        return self._cache[name]

    def crash(self):
        def make():
            import torch
            from transformers import AutoImageProcessor, AutoModelForImageClassification
            folder = self._weights / "vit-accident"
            processor = AutoImageProcessor.from_pretrained(folder)
            model = AutoModelForImageClassification.from_pretrained(folder).eval()

            def run(image):
                with torch.no_grad():
                    logits = model(**processor(images=image, return_tensors="pt")).logits
                return float(torch.softmax(logits, dim=-1)[0, ACCIDENT_LABEL])
            return run
        return self._load("crash", make)

    def _yolo(self, name, file):
        def make():
            os.environ.setdefault("YOLO_OFFLINE", "true")
            os.environ.setdefault("YOLO_AUTOINSTALL", "false")
            from ultralytics import YOLO
            return YOLO(str(self._weights / file))
        return self._load(name, make)

    def vehicles(self):
        return self._yolo("vehicles", "UVH-26-MV-YOLOv11-S.pt")

    def pothole(self):
        return self._yolo("pothole", "pothole_best.pt")


def frames_of(path):
    """[(frame number, PIL image)] of an image or of a video at FPS_USED."""
    if path.suffix.lower() in IMAGES:
        return [(0, Image.open(path).convert("RGB"))]
    import cv2
    video = cv2.VideoCapture(str(path))
    fps = video.get(cv2.CAP_PROP_FPS) or 25.0
    step = max(1, round(fps / FPS_USED))
    out, number = [], 0
    while len(out) < MAX_SECONDS * FPS_USED:
        video.set(cv2.CAP_PROP_POS_FRAMES, number)
        ok, frame = video.read()
        if not ok:
            break
        out.append((number, Image.fromarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))))
        number += step
    video.release()
    return out


def detect_vehicles(model, image):
    """({class: count}, [(cx, cy)]) for one frame."""
    result = model.predict(image, conf=VEHICLE_CONF, verbose=False)[0]
    counts, centres = {}, []
    for box in result.boxes:
        name = result.names[int(box.cls)]
        counts[name] = counts.get(name, 0) + 1
        x1, y1, x2, y2 = (float(v) for v in box.xyxy[0])
        centres.append(((x1 + x2) / 2, (y1 + y2) / 2))
    return counts, centres


def detect_potholes(model, image):
    result = model.predict(image, conf=POTHOLE_CONF, verbose=False)[0]
    return [{"xyxy": [round(float(v), 1) for v in box.xyxy[0]], "conf": round(float(box.conf), 3)}
            for box in result.boxes if int(box.cls) == POTHOLE_CLASS]


def stopped_count(before, after):
    """Vehicles in `after` that did not move from some vehicle in `before`."""
    return sum(any(abs(x - u) + abs(y - v) < STOP_MOVE_PX for u, v in before) for x, y in after)


def process_clip(path, kind, models):
    """The model output for one clip, without its credit lines."""
    crash, vehicles = models.crash(), models.vehicles()
    pothole = models.pothole() if kind == "pothole" else None
    per_frame, last = [], None
    frames = frames_of(path)
    for number, image in frames:
        row = {"frame": number, "crash_probability": None, "counts_by_class": None,
               "stopped_vehicles": None, "pothole_boxes": None, "size": list(image.size)}
        if crash:
            row["crash_probability"] = round(crash(image), 4)
        if vehicles:
            row["counts_by_class"], centres = detect_vehicles(vehicles, image)
            if last is not None:
                row["stopped_vehicles"] = stopped_count(last, centres)
            last = centres
        if pothole:
            row["pothole_boxes"] = detect_potholes(pothole, image)
        per_frame.append(row)
    return {"frames": len(frames), "fps": FPS_USED if len(frames) > 1 else None,
            "per_frame": per_frame, "summary": summarise(per_frame)}


def summarise(per_frame):
    """What the camera agent and the console use: the most alarming frame."""
    probabilities = [r["crash_probability"] for r in per_frame if r["crash_probability"] is not None]
    counted = [r["counts_by_class"] for r in per_frame if r["counts_by_class"] is not None]
    stopped = [r["stopped_vehicles"] for r in per_frame if r["stopped_vehicles"] is not None]
    boxes = [b for r in per_frame for b in (r["pothole_boxes"] or [])]
    return {
        "crash_confidence": max(probabilities) if probabilities else None,
        "counts_by_class": max(counted, key=lambda c: sum(c.values())) if counted else None,
        "stopped_vehicles": max(stopped) if stopped else None,
        "pothole_boxes": len(boxes) if any(r["pothole_boxes"] is not None for r in per_frame) else None,
        "pothole_confidence": max((b["conf"] for b in boxes), default=0.0)
        if any(r["pothole_boxes"] is not None for r in per_frame) else None,
    }


def clip_files():
    return sorted(p for kind in ("crash", "normal", "pothole") for p in (CLIPS / kind).glob("*")
                  if p.suffix.lower() in IMAGES + VIDEOS)


def run(only=(), models=None):
    spec = yaml.safe_load((CLIPS / "sources.yaml").read_text(encoding="utf-8"))
    models = models or Models()
    for path in clip_files():
        clip_id, kind = path.stem, path.parent.name
        if only and clip_id not in only:
            continue
        clip = next((c for c in spec["clips"] if c["clip_id"] == clip_id), {})
        # a clip's own credit, source and licence (one author per file) win over its kind's
        info = {**spec["kinds"][kind], **{k: clip[k] for k in ("credit", "source", "licence") if k in clip}}
        out = process_clip(path, kind, models)
        used = {"crash": spec["models"]["crash"] if models.crash() else None,
                "vehicles": spec["models"]["vehicles"] if models.vehicles() else None,
                "pothole": spec["models"]["pothole"] if kind == "pothole" and models.pothole() else None}
        record = {
            "clip_id": clip_id, "kind": kind, "file": path.name,
            "credit": info["credit"], "source": info["source"], "licence": info["licence"],
            "redistribute": info["redistribute"],
            "model": used if any(used.values()) else None,
            **out,
        }
        path.with_suffix(".json").write_text(json.dumps(record, indent=1), encoding="utf-8")
        print(clip_id, record["summary"])


def main(argv=None):
    logging.basicConfig(level=logging.INFO)
    run(set((argv if argv is not None else sys.argv[1:])))
    return 0


if __name__ == "__main__":
    sys.exit(main())
