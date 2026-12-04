"""`python -m integration.run` itself.

A look-ahead worker is a new process that first imports the module the parent was started with,
and only then libsumo. Whatever that import loads must not stop libsumo from loading
(Python's sqlite3 does, on Windows).
"""

import subprocess
import sys

from world.network import ROOT


def test_look_ahead_workers_of_the_entry_point_can_load_libsumo():
    done = subprocess.run([sys.executable, "-c", "import integration.run; import libsumo"],
                          cwd=ROOT, capture_output=True, text=True, timeout=300)
    assert done.returncode == 0, done.stderr[-600:]
