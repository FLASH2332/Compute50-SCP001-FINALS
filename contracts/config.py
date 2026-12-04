from pathlib import Path

import yaml


def load_app_config(path: str | Path = "config/app.yaml") -> dict:
    return yaml.safe_load(Path(path).read_text(encoding="utf-8"))
