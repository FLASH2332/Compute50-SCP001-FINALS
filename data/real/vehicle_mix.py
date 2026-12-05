"""Vehicle mix from UVH-26 (IISc AIM, Bengaluru Safe City CCTV, CC BY 4.0).

uv run python -m data.real.vehicle_mix DIR     downloads the majority-vote annotation files into DIR
                                               (new, empty folder, not in git), counts boxes, writes
                                               data/real/uvh26_vehicle_mix.json

Dataset: https://huggingface.co/datasets/iisc-aim/UVH-26 (arXiv:2511.02563).
Frames are Bengaluru-wide, 06:00-18:00 IST, February 2025; not Silk Board-specific.
"""

import json
import sys
import urllib.request
from collections import Counter
from pathlib import Path

HERE = Path(__file__).parent
OUT = HERE / "uvh26_vehicle_mix.json"
BASE = "https://huggingface.co/datasets/iisc-aim/UVH-26/resolve/main/"
FILES = ["UVH-26-Train/UVH-26-MV-Train.json", "UVH-26-Val/UVH-26-MV-Val.json"]

# UVH-26 class -> our vehicle type. None = left out and the shares renormalised.
MAPPING = {
    "Two-wheeler": "two_wheeler",
    "Three-wheeler": "auto",
    "Hatchback": "car", "Sedan": "car", "SUV": "car", "MUV": "car",
    "Van": "car", "Tempo-traveller": "car",   # 4-5.5 m passenger-size vans
    "Bus": "bus", "Mini-bus": "bus",
    "Truck": "truck", "LCV": "truck",
    "Bicycle": None,   # not simulated
    "Others": None,    # agricultural / unconventional
}
TYPES = ["two_wheeler", "auto", "car", "bus", "truck"]


def download(folder):
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    for name in FILES:
        target = folder / Path(name).name
        if not target.exists():
            urllib.request.urlretrieve(BASE + name, target)
        yield target


def count(paths):
    counts, images = Counter(), 0
    for path in paths:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        names = {c["id"]: c["name"] for c in data["categories"]}
        images += len(data["images"])
        counts.update(names[a["category_id"]] for a in data["annotations"])
    return counts, images


def shares(counts):
    kept = Counter()
    for name, n in counts.items():
        if MAPPING[name]:
            kept[MAPPING[name]] += n
    total = sum(kept.values())
    return {t: round(kept[t] / total, 4) for t in TYPES}


def main(folder):
    counts, images = count(download(folder))
    result = {
        "provenance": "REAL",
        "source": "UVH-26 majority-vote annotations (train + val), https://huggingface.co/datasets/iisc-aim/UVH-26",
        "scope": "Bengaluru-wide Safe City CCTV, Feb 2025, 06:00-18:00; not Silk Board-specific. Boxes, not unique vehicles.",
        "credit": "UVH-26, AIM @ IISc (Sharma et al., arXiv:2511.02563), CC BY 4.0",
        "images": images,
        "class_counts": dict(counts.most_common()),
        "mapping": MAPPING,
        "shares": shares(counts),
    }
    OUT.write_text(json.dumps(result, indent=1) + "\n", encoding="utf-8")
    print(json.dumps(result["shares"]))


if __name__ == "__main__":
    main(sys.argv[1])
