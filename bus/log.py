from pathlib import Path


class JsonlLog:
    """One message per line, flushed per line so a crash loses nothing."""

    def __init__(self, path: Path | str):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._f = self.path.open("a", encoding="utf-8")

    def append(self, msg) -> None:
        self._f.write(msg.model_dump_json() + "\n")
        self._f.flush()

    def close(self) -> None:
        self._f.close()
