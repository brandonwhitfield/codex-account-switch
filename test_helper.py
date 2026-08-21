import importlib.machinery
import importlib.util
import builtins
import json
import os
import stat
import sys
import tempfile
import types
from pathlib import Path


def load_helper(path: Path):
    loader = importlib.machinery.SourceFileLoader("account_switcher", str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    sys.modules[loader.name] = module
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
    desktop = helper.ProcessIdentity(
        pid=123,
        uid=os.getuid(),
        start_time=456,
        executable="/usr/lib/chatgpt/ChatGPT",
        command_name="ChatGPT",
        state="S",
    )
    helper.codex_processes = lambda: [desktop]
    blocked = helper.switch_account(second_id, terminate=False, relaunch=True)
    assert blocked["status"] == "codex_running"
    terminated = []
    original_terminate = helper.terminate_codex_processes
    helper.terminate_codex_processes = lambda identities: terminated.extend(identities)
    try:
        switched = helper.switch_account(second_id, terminate=True, relaunch=True)
    finally:
        helper.terminate_codex_processes = original_terminate
    assert switched["status"] == "ok"
    assert terminated == [desktop]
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

    # Rich-text labels are rejected before they can reach QML.
    for unsafe_label in (
        '<img src="https://example.invalid/pixel">',
        "Work & Personal",
        "<b>Work</b>",
    ):
        try:
            helper.clean_label(unsafe_label)
        except helper.SwitcherError:
            pass
        else:
            raise AssertionError(f"unsafe label accepted: {unsafe_label}")

    poisoned_index = {
        "version": 1,
        "accounts": [{"id": first_id, "label": '<img src="https://example.invalid/pixel">'}],
    }
    helper.atomic_write(helper.INDEX, json.dumps(poisoned_index).encode())
    try:
        helper.load_index()
    except helper.SwitcherError:
        pass
    else:
        raise AssertionError("rich-text label loaded from the account index")


# Only the desktop executable qualifies; CLI and agent processes never do.
desktop = helper.ProcessIdentity(100, os.getuid(), 10, "/usr/lib/chatgpt/ChatGPT", "ChatGPT", "S")
codex_cli = helper.ProcessIdentity(101, os.getuid(), 11, "/usr/lib/chatgpt/resources/codex", "codex", "S")
unrelated = helper.ProcessIdentity(102, os.getuid(), 12, "/usr/bin/codex-helper", "codex-helper", "S")
other_user = helper.ProcessIdentity(103, os.getuid() + 1, 13, "/usr/lib/chatgpt/ChatGPT", "ChatGPT", "S")
assert helper.is_codex_desktop(desktop)
assert not helper.is_codex_desktop(codex_cli)
assert not helper.is_codex_desktop(unrelated)
assert not helper.is_codex_desktop(other_user)

# PID reuse is detected after pidfd_open and never signaled.
original_pidfd_open = helper.os.pidfd_open
original_pidfd_signal = helper.signal.pidfd_send_signal
original_read_identity = helper.read_process_identity
signals = []
replacement = helper.ProcessIdentity(100, os.getuid(), 99, "/usr/bin/unrelated", "unrelated", "S")
dummy_pidfd = os.open("/dev/null", os.O_RDONLY)
helper.os.pidfd_open = lambda pid, flags: dummy_pidfd
helper.signal.pidfd_send_signal = lambda pidfd, sig: signals.append((pidfd, sig))
helper.read_process_identity = lambda pid: replacement
try:
    helper.terminate_codex_processes([desktop])
finally:
    helper.os.pidfd_open = original_pidfd_open
    helper.signal.pidfd_send_signal = original_pidfd_signal
    helper.read_process_identity = original_read_identity
assert signals == []

# A still-matching desktop identity is signaled through pidfd, then rechecked.
signals = []
dummy_pidfd = os.open("/dev/null", os.O_RDONLY)
identities = iter([desktop, None])
helper.os.pidfd_open = lambda pid, flags: dummy_pidfd
helper.signal.pidfd_send_signal = lambda pidfd, sig: signals.append((pidfd, sig))
helper.read_process_identity = lambda pid: next(identities)
try:
    helper.terminate_codex_processes([desktop])
finally:
    helper.os.pidfd_open = original_pidfd_open
    helper.signal.pidfd_send_signal = original_pidfd_signal
    helper.read_process_identity = original_read_identity
assert signals == [(dummy_pidfd, helper.signal.SIGTERM)], signals


with tempfile.TemporaryDirectory() as temporary:
    security_root = Path(temporary)
    victim_directory = security_root / "victim-directory"
    victim_directory.mkdir(mode=0o755)
    linked_root = security_root / "linked-root"
    linked_root.symlink_to(victim_directory, target_is_directory=True)
    helper.ROOT = linked_root
    helper.PROFILES = linked_root / "profiles"
    helper.INDEX = linked_root / "accounts.json"
    helper.LOCK = linked_root / ".lock"
    try:
        helper.secure_directories()
    except helper.SwitcherError:
        pass
    else:
        raise AssertionError("symlinked storage root accepted")
    assert stat.S_IMODE(victim_directory.stat().st_mode) == 0o755

with tempfile.TemporaryDirectory() as temporary:
    security_root = Path(temporary) / "state"
    security_root.mkdir(mode=0o700)
    victim_directory = Path(temporary) / "victim-directory"
    victim_directory.mkdir(mode=0o755)
    helper.ROOT = security_root
    helper.PROFILES = security_root / "profiles"
    helper.INDEX = security_root / "accounts.json"
    helper.LOCK = security_root / ".lock"
    helper.PROFILES.symlink_to(victim_directory, target_is_directory=True)
    try:
        helper.secure_directories()
    except helper.SwitcherError:
        pass
    else:
        raise AssertionError("symlinked profiles directory accepted")
    assert stat.S_IMODE(victim_directory.stat().st_mode) == 0o755

with tempfile.TemporaryDirectory() as temporary:
    security_root = Path(temporary) / "state"
    helper.ROOT = security_root
    helper.PROFILES = security_root / "profiles"
    helper.INDEX = security_root / "accounts.json"
    helper.LOCK = security_root / ".lock"
    helper.secure_directories()

    victim_file = Path(temporary) / "victim-file"
    victim_file.write_text("do not touch", encoding="utf-8")
    victim_mode = stat.S_IMODE(victim_file.stat().st_mode)
    helper.LOCK.symlink_to(victim_file)
    try:
        helper.open_lock_file()
    except helper.SwitcherError:
        pass
    else:
        raise AssertionError("symlinked lock file accepted")
    assert victim_file.read_text(encoding="utf-8") == "do not touch"
    assert stat.S_IMODE(victim_file.stat().st_mode) == victim_mode

    profile = helper.PROFILES / f"{first_id}.json"
    profile.symlink_to(victim_file)
    try:
        helper.atomic_write(profile, b"replacement")
    except helper.SwitcherError:
        pass
    else:
        raise AssertionError("symlinked credential target accepted")
    assert victim_file.read_text(encoding="utf-8") == "do not touch"

with tempfile.TemporaryDirectory() as temporary:
    victim_directory = Path(temporary) / "victim-codex-home"
    victim_directory.mkdir(mode=0o755)
    victim_auth = victim_directory / "auth.json"
    victim_auth.write_text("do not replace", encoding="utf-8")
    linked_codex_home = Path(temporary) / "linked-codex-home"
    linked_codex_home.symlink_to(victim_directory, target_is_directory=True)
    helper.CODEX_HOME = linked_codex_home
    helper.AUTH_FILE = linked_codex_home / "auth.json"
    try:
        helper.atomic_write(helper.AUTH_FILE, b"replacement")
    except helper.SwitcherError:
        pass
    else:
        raise AssertionError("symlinked Codex credential directory accepted")
    assert victim_auth.read_text(encoding="utf-8") == "do not replace"


qml = (Path(__file__).parent / "Panel.qml").read_text(encoding="utf-8")
assert "meta: root.activeLabel" not in qml
assert 'tooltipText: "Codex: " + root.activeLabel' not in qml
assert "component PlainAccountButton" in qml
assert qml.count("textFormat: Text.PlainText") >= 3

print("helper integration tests: ok")
