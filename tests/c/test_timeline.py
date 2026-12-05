"""The server's timeline text and the console's copy of it (ui/src/core/describe.ts) agree."""

import re
from pathlib import Path

from api import snapshot

DESCRIBE_TS = Path(__file__).parents[2] / "ui" / "src" / "core" / "describe.ts"


def _eval(delay_s):
    return {"type": "eval.result", "option_id": "o", "status": "ok", "delay_s": delay_s}


def test_delay_is_shown_to_at_most_one_decimal():
    assert snapshot.describe(_eval(49085.43743878928)) == "Option o evaluated: ok, delay 49085.4 s"
    assert snapshot.describe(_eval(95.0)) == "Option o evaluated: ok, delay 95 s"


def test_missing_delay_is_still_described():
    assert snapshot.describe(_eval(None)) == "Option o evaluated: ok, delay None s"


def test_console_hides_the_same_topics_as_the_server():
    found = re.search(r"NOISY = new Set\(\[(.*?)\]\)", DESCRIBE_TS.read_text(encoding="utf-8"), re.S)
    assert set(re.findall(r"'([^']+)'", found.group(1))) == snapshot._SKIP_TIMELINE
