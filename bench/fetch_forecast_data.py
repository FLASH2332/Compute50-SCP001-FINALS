"""Download METR-LA and PEMS-BAY speed files into bench/data/ (gitignored).

Source and licence: bench/data/SOURCES.md. Run: uv run python -m bench.fetch_forecast_data
"""

from __future__ import annotations

import hashlib
import sys
import urllib.request
from pathlib import Path

DATA_DIR = Path(__file__).parent / "data"

# Hugging Face mirror of the files released with DCRNN (Li et al. 2018), pinned to a commit.
FILES = {
    "metr-la.h5": (
        "https://huggingface.co/datasets/jimmygao3218/METRLA/resolve/"
        "ec9772c0e8dd48b3470a6381dff1888257a9ffe4/metr-la.h5"
    ),
    "pems-bay.h5": (
        "https://huggingface.co/datasets/jimmygao3218/PEMSBAY/resolve/"
        "c858397fb381d82c3d55ad0a81beb51a9bb9bdaa/PEMS-BAY.h5"
    ),
}
# SHA-256 of the files we used (recorded 2026-12-04).
SHA256 = {
    "metr-la.h5": "64784b76d6fb8ec9bff4b6decafb354da2bb37840468fdccee5044e511277c05",
    "pems-bay.h5": "65d69fb0a2323dba9867179eb7af47c8b814186bc459ff0a4937d21614153c8f",
}


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def fetch(dest_dir: Path = DATA_DIR) -> list[Path]:
    dest_dir.mkdir(parents=True, exist_ok=True)
    out = []
    for name, url in FILES.items():
        dest = dest_dir / name
        if not (dest.exists() and _sha256(dest) == SHA256[name]):
            print(f"downloading {name} ...")
            urllib.request.urlretrieve(url, dest)
            if _sha256(dest) != SHA256[name]:
                raise RuntimeError(f"{name}: checksum differs from the recorded one")
        out.append(dest)
        print(f"ok {dest}")
    return out


if __name__ == "__main__":
    try:
        fetch()
    except Exception as exc:  # no fake data: say what failed
        print(f"download failed: {exc}", file=sys.stderr)
        sys.exit(1)
