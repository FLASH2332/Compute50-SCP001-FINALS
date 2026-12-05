"""Download the RESCO networks into world/nets/<name>/ (not committed: see SOURCE.md).

    uv run python -m world.nets.fetch [cologne8 ingolstadt21]

Files come from a pinned commit of github.com/Pi-Star-Lab/RESCO and are checked against the hashes below.
"""

import hashlib
import sys
import urllib.request
from pathlib import Path

COMMIT = "f1ed9a174f8de41fc9d8689373b836bc882570dc"
BASE = f"https://raw.githubusercontent.com/Pi-Star-Lab/RESCO/{COMMIT}/resco_benchmark/environments"
HERE = Path(__file__).resolve().parent
SHA256 = {
    "cologne8": {
        "cologne8.net.xml": "687c7d04f63a377fa06b2d62f1b96fa2d612d384664013f6a4bb9a3c7d03dcec",
        "cologne8.rou.xml": "4c0c85a7f8f89d7aeba18a5a07a35ea0720f0d459de05415ee9f877ab102e9ae",
    },
    "ingolstadt21": {
        "ingolstadt21.net.xml": "2de80a82b39167f084370cfcc20492ae565119a59710af520639c248360a154d",
        "ingolstadt21.rou.xml": "ccefbff6dcab00c552ddb9aef1f19f5818bbc19c5a57d793f873f121f86e2bb9",
    },
}
EXTRA = ("LICENSE", "{name}.sumocfg")  # kept next to the data: the licence and the time window


def fetch(name):
    """Make sure world/nets/<name>/ holds the network; returns the folder. Files that are already right are kept."""
    folder = HERE / name
    folder.mkdir(exist_ok=True)
    for file, digest in SHA256[name].items():
        path = folder / file
        if path.exists() and hashlib.sha256(path.read_bytes()).hexdigest() == digest:
            continue
        data = _get(f"{BASE}/{name}/{file}")
        if hashlib.sha256(data).hexdigest() != digest:
            raise RuntimeError(f"{file}: hash differs from the pinned commit {COMMIT[:8]}")
        path.write_bytes(data)
    for file in EXTRA:
        file = file.format(name=name)
        if not (folder / file).exists():
            (folder / file).write_bytes(_get(f"{BASE}/{name}/{file}"))
    return folder


def _get(url):
    with urllib.request.urlopen(url, timeout=60) as response:
        return response.read()


if __name__ == "__main__":
    for network in sys.argv[1:] or SHA256:
        print(fetch(network))
