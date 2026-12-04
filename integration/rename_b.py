"""Moves Person B's `contracts` package aside so it can live beside Person C's.

    uv run python integration/rename_b.py

Run it in a checkout of B's code before merging C, and again on later B pushes. It changes
import lines and one fixtures path only; no assertion or behaviour.

    contracts/                  -> decision_contracts/
    fixtures/s*.jsonl           -> fixtures/b/
    tests/contracts/test_contracts.py -> tests/decision_contracts/
"""

import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CODE = ("brains", "guard", "demo_b", "tests/b", "tests/decision_contracts", "decision_contracts")
IMPORT = re.compile(r"^(\s*(?:from|import)\s+)contracts(?=[\s.])", re.MULTILINE)
FIXTURES = ('parent.parent.parent / "fixtures"', 'parent.parent.parent / "fixtures" / "b"')


def git(*args):
    subprocess.run(["git", *args], cwd=ROOT, check=True)


def move(source, target):
    (ROOT / target).parent.mkdir(parents=True, exist_ok=True)
    git("mv", source, target)


def main():
    move("contracts", "decision_contracts")
    for fixture in sorted((ROOT / "fixtures").glob("s*.jsonl")):
        move(f"fixtures/{fixture.name}", f"fixtures/b/{fixture.name}")
    move("tests/contracts/test_contracts.py", "tests/decision_contracts/test_contracts.py")
    for folder in CODE:
        for path in sorted((ROOT / folder).rglob("*.py")):
            old = path.read_bytes().decode("utf-8")
            new = IMPORT.sub(r"\1decision_contracts", old).replace(*FIXTURES)
            if new != old:
                path.write_bytes(new.encode("utf-8"))
    git("add", *CODE)


if __name__ == "__main__":
    main()
