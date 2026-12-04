"""Load fixture JSONL. C's own types parse strictly; other topics stay loose until A/B add models."""

import json
from pathlib import Path

from pydantic import ConfigDict

from contracts import messages
from contracts.messages import Envelope


class Foreign(Envelope):
    model_config = ConfigDict(extra="allow", frozen=True)


_C_TYPES = {
    cls.model_fields["type"].default: cls
    for cls in vars(messages).values()
    if isinstance(cls, type) and issubclass(cls, Envelope) and cls is not Envelope
}


def load(path: str | Path) -> list[Envelope]:
    out = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if line.strip():
            d = json.loads(line)
            out.append(_C_TYPES.get(d.get("type"), Foreign).model_validate(d))
    return out
