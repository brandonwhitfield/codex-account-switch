import importlib.machinery
import importlib.util
import builtins
import json
import os
import stat
import tempfile
import types
from pathlib import Path


def load_helper(path: Path):
    loader = importlib.machinery.SourceFileLoader("account_switcher", str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


with tempfile.TemporaryDirectory() as temporary:
    root = Path(temporary)
    os.environ["CODEX_HOME"] = str(root / "codex")
    os.environ["XDG_DATA_HOME"] = str(root / "data")
    helper = load_helper(Path(__file__).parent / "bin" / "codex-account-switcher")
    helper.secure_directories()
    helper.CODEX_HOME.mkdir(mode=0o700)

    first = {"tokens": {"account_id": "account-one", "access_token": "secret-a"}}
    helper.atomic_write(helper.AUTH_FILE, json.dumps(first).encode())
    result = helper.save_current("Personal")
    assert result["status"] == "ok"

    # A rotated token for the same stable account updates instead of duplicating.
    first["tokens"]["access_token"] = "secret-b"
    helper.atomic_write(helper.AUTH_FILE, json.dumps(first).encode())
    helper.save_current("Personal refreshed")
    snapshot = helper.account_snapshot()
    assert len(snapshot["accounts"]) == 1
    assert snapshot["accounts"][0]["active"] is True
    assert snapshot["accounts"][0]["label"] == "Personal refreshed"

    second = {"tokens": {"account_id": "account-two", "access_token": "secret-c"}}
    helper.atomic_write(helper.AUTH_FILE, json.dumps(second).encode())
    helper.save_current("Work")
    snapshot = helper.account_snapshot()
    assert len(snapshot["accounts"]) == 2
    assert snapshot["activeLabel"] == "Work"

    # Switching preserves tokens refreshed while the active account was open.
    second["tokens"]["access_token"] = "secret-d"
    helper.atomic_write(helper.AUTH_FILE, json.dumps(second).encode())
    helper.codex_processes = lambda: []
    launches = []
    helper.launch_codex = lambda: launches.append(True)
    first_id = snapshot["accounts"][0]["id"]
    second_id = snapshot["accounts"][1]["id"]
    switched = helper.switch_account(first_id, terminate=False, relaunch=True)
    assert switched["status"] == "ok"
    assert launches == [True]
    assert helper.account_snapshot()["activeLabel"] == "Personal refreshed"
    refreshed_work = json.loads(helper.profile_path(second_id).read_text())
    assert refreshed_work["tokens"]["access_token"] == "secret-d"

    # A running app requires confirmation before any credential mutation.
    helper.codex_processes = lambda: [123]
    blocked = helper.switch_account(second_id, terminate=False, relaunch=True)
    assert blocked["status"] == "codex_running"
    terminated = []
    helper.terminate_codex_processes = lambda pids: terminated.extend(pids)
    switched = helper.switch_account(second_id, terminate=True, relaunch=True)
    assert switched["status"] == "ok"
    assert terminated == [123]
    assert launches == [True, True]

    # Isolated login updates a stale profile without touching active auth.
    active_before = helper.AUTH_FILE.read_bytes()
    original_input = builtins.input
    original_run = helper.subprocess.run
    helper.CODEX_BIN = Path(__file__)

    def fake_login(command, env, check):
        login_auth = Path(env["CODEX_HOME"]) / "auth.json"
        repaired = {"tokens": {"account_id": "account-one", "access_token": "secret-repaired"}}
        helper.atomic_write(login_auth, json.dumps(repaired).encode())
        return types.SimpleNamespace(returncode=0)

    builtins.input = lambda prompt="": "Personal repaired"
    helper.subprocess.run = fake_login
    try:
        repaired = helper.add_account_interactive()
    finally:
        builtins.input = original_input
        helper.subprocess.run = original_run
    assert repaired["status"] == "ok"
    assert helper.AUTH_FILE.read_bytes() == active_before
    assert helper.account_snapshot()["accounts"][0]["label"] == "Personal repaired"
    assert not list(helper.ROOT.glob("login-*"))

    assert stat.S_IMODE(helper.INDEX.stat().st_mode) == 0o600
    assert all(stat.S_IMODE(path.stat().st_mode) == 0o600 for path in helper.PROFILES.glob("*.json"))

print("helper integration tests: ok")
