"""The clip library: data/clips/<kind>/<clip>.json written by vision/process_clips.py."""

import json
from pathlib import Path

CLIPS = Path(__file__).resolve().parent.parent / "data" / "clips"
KINDS = ("crash", "normal", "pothole")


def load(folder=CLIPS):
    """Every clip's record, sorted by id. Each gets `media_path` (None when the file is absent)
    and `display` (False when its licence is not clearly verified: the console must not show it)."""
    folder = Path(folder)
    out = []
    for path in sorted(folder.glob("*/*.json")):
        if path.parent.name not in KINDS:
            continue
        record = json.loads(path.read_text(encoding="utf-8"))
        media = path.parent / record["file"]
        record["media_path"] = media if media.exists() else None
        record["display"] = bool(record.get("redistribute")) and media.exists()
        out.append(record)
    return sorted(out, key=lambda r: r["clip_id"])
