import os
import sys

import yaml

import run
from contracts.config import load_app_config
from coordinator.trace import TraceStore


# Stubs with the constructor signatures pinned in spec section 8.
class StubLLM:
    def __init__(self, cfg, mode, transport=None):
        self.mode = mode


class StubCoordinator:
    started = False

    def __init__(self, bus, cfg, llm):
        pass

    def start(self):
        StubCoordinator.started = True


class StubParser:
    def __init__(self, bus, cfg, llm):
        pass

    def start(self):
        pass

    def parse_advisory(self, text):
        return {}


class StubExplainer:
    def __init__(self, llm):
        pass


class StubBot:
    def __init__(self, bus, cfg, transport=None):
        pass

    async def run(self):
        pass


STUBS = {"Coordinator": StubCoordinator, "ReportParser": StubParser, "Explainer": StubExplainer,
         "LLMClient": StubLLM, "TelegramBot": StubBot}


def tmp_config(tmp_path):
    cfg = load_app_config()
    cfg["paths"]["log_dir"] = str(tmp_path / "logs")
    cfg["paths"]["trace_db"] = str(tmp_path / "trace.sqlite")
    p = tmp_path / "app.yaml"
    p.write_text(yaml.safe_dump(cfg))
    return str(p)


def args(tmp_path, *extra):
    return ["--world=fake", "--brains=fake", "--llm=off", "--scenario=S02", "--speed=0", "--no-ui",
            "--exit-after-replay", f"--config={tmp_config(tmp_path)}", *extra]


def test_run_fake_s02_headless(tmp_path):
    assert run.main(args(tmp_path), factories=STUBS) == 0
    logs = list((tmp_path / "logs").glob("*.jsonl"))
    assert len(logs) == 1 and len(logs[0].read_text().splitlines()) >= 18  # net.info + 17 fixture lines
    t = TraceStore(tmp_path / "trace.sqlite").get("inc-S02-1")
    assert t["outcome"]["verdict"] == "improved" and StubCoordinator.started


def test_brains_real_missing_exits_clearly(tmp_path, monkeypatch, capsys):
    monkeypatch.setitem(sys.modules, "brains", None)  # makes `import brains` fail even once B has merged
    code = run.main(args(tmp_path, "--brains=real"), factories=STUBS)
    assert code != 0 and "brains" in capsys.readouterr().err


def test_env_file_loaded_without_overriding_env(tmp_path, monkeypatch):
    env = tmp_path / ".env"
    env.write_text("# comment\nRUN_TEST_A=from_file\nRUN_TEST_B='quoted'\nRUN_TEST_C = spaced\n")
    monkeypatch.setenv("RUN_TEST_A", "from_env")
    for k in ("RUN_TEST_B", "RUN_TEST_C"):
        monkeypatch.delenv(k, raising=False)
    run.load_env(env)
    assert os.environ["RUN_TEST_A"] == "from_env"
    assert os.environ["RUN_TEST_B"] == "quoted" and os.environ["RUN_TEST_C"] == "spaced"
    monkeypatch.delenv("RUN_TEST_B")
    monkeypatch.delenv("RUN_TEST_C")
    run.load_env(tmp_path / "missing.env")  # absent file is fine
