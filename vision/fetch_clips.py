"""Download the clip media and the model weights named in data/clips/sources.yaml.

    uv run --group vision python -m vision.fetch_clips [--models] [--no-clips]

Images are resized to at most 720 px on the long side and saved as JPEG.
"""

import argparse
import io
import json
import sys
import urllib.parse
import urllib.request
from pathlib import Path

import yaml
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
CLIPS = ROOT / "data" / "clips"
WEIGHTS = ROOT / "vision" / "weights"
MAX_SIDE = 720
HF = "https://huggingface.co"


def sources():
    return yaml.safe_load((CLIPS / "sources.yaml").read_text(encoding="utf-8"))


def _get(url):
    request = urllib.request.Request(url, headers={"User-Agent": "traffic-demo-clip-fetcher/1.0"})  # Wikimedia refuses Python's default
    with urllib.request.urlopen(request, timeout=120) as response:
        return response.read()


def clip_url(spec, kind):
    """The address of one clip's original image."""
    if spec["fetch"] == "url":
        return f"{kind['media_base']}/{urllib.parse.quote(spec['path'])}"
    rows = json.loads(_get(
        f"{kind['media_base']}/rows?dataset={spec['dataset']}&config=default&split={spec['split']}"
        f"&offset={spec['row']}&length=1"))
    return rows["rows"][0]["row"]["image"]["src"]


def save_image(data, path):
    image = Image.open(io.BytesIO(data)).convert("RGB")
    image.thumbnail((MAX_SIDE, MAX_SIDE))
    image.save(path, "JPEG", quality=88)


def fetch_clips():
    spec = sources()
    for clip in spec["clips"]:
        path = CLIPS / clip["kind"] / f"{clip['clip_id']}.jpg"
        if path.exists():
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        save_image(_get(clip_url(clip, spec["kinds"][clip["kind"]])), path)
        print("fetched", path.relative_to(ROOT))


def fetch_models():
    WEIGHTS.mkdir(parents=True, exist_ok=True)
    spec = sources()["models"]
    files = {
        WEIGHTS / "UVH-26-MV-YOLOv11-S.pt":
            f"{HF}/iisc-aim/UVH-26/resolve/{spec['vehicles']['revision']}/weights/YOLOv11-S/UVH-26-MV-YOLOv11-S.pt",
        WEIGHTS / "pothole_best.pt":
            f"{HF}/vinothvikas1987/pothole-detection-yolov8/resolve/{spec['pothole']['revision']}/best.pt",
    }
    for name in ("config.json", "preprocessor_config.json", "pytorch_model.bin"):
        files[WEIGHTS / "vit-accident" / name] = (
            f"{HF}/tiya1012/vit-accident-image/resolve/{spec['crash']['revision']}/{name}")
    for path, url in files.items():
        if path.exists():
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(_get(url))
        print("fetched", path.relative_to(ROOT))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--models", action="store_true", help="also download the model weights")
    parser.add_argument("--no-clips", action="store_true")
    args = parser.parse_args(argv)
    if args.models:
        fetch_models()
    if not args.no_clips:
        fetch_clips()
    return 0


if __name__ == "__main__":
    sys.exit(main())
