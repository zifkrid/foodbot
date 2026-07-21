from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

import app.main as app_main
import app.utils.process_lock as process_lock_module
from app.utils.process_lock import ProcessLock, ProcessLockError


_OWNER_SCRIPT = """
import sys
from pathlib import Path

from app.utils.process_lock import ProcessLock

lock = ProcessLock(Path(sys.argv[1]))
lock.acquire()
print("acquired", flush=True)
sys.stdin.readline()
lock.release()
"""

_CONTENDER_SCRIPT = """
import sys
from pathlib import Path

from app.utils.process_lock import ProcessLock, ProcessLockError

lock = ProcessLock(Path(sys.argv[1]))
try:
    lock.acquire()
except ProcessLockError:
    print("blocked")
else:
    print("acquired")
    lock.release()
"""

_CRASH_SCRIPT = """
import os
import sys
from pathlib import Path

from app.utils.process_lock import ProcessLock

lock = ProcessLock(Path(sys.argv[1]))
lock.acquire()
os._exit(0)
"""

_FORK_CHILD_EXIT_SCRIPT = """
import os
import sys
from pathlib import Path

from app.utils.process_lock import ProcessLock

lock = ProcessLock(Path(sys.argv[1]))
lock.acquire()
child_pid = os.fork()
if child_pid == 0:
    raise SystemExit(0)

os.waitpid(child_pid, 0)
print("child-exited", flush=True)
sys.stdin.readline()
lock.release()
"""

_FORK_PARENT_CRASH_SCRIPT = """
import os
import sys
import time
from pathlib import Path

from app.utils.process_lock import ProcessLock

lock = ProcessLock(Path(sys.argv[1]))
lock.acquire()
child_pid = os.fork()
if child_pid == 0:
    Path(sys.argv[2]).write_text("alive", encoding="utf-8")
    time.sleep(3)
    os._exit(0)

while not Path(sys.argv[2]).exists():
    time.sleep(0.01)
os._exit(0)
"""

_RACING_OWNER_SCRIPT = """
import sys
import time
from pathlib import Path

from app.utils.process_lock import ProcessLock, ProcessLockError

gate = Path(sys.argv[2])
while not gate.exists():
    time.sleep(0.01)

lock = ProcessLock(Path(sys.argv[1]))
try:
    lock.acquire()
except ProcessLockError:
    Path(sys.argv[4]).write_text("blocked", encoding="utf-8")
else:
    Path(sys.argv[4]).write_text("acquired", encoding="utf-8")
    release_gate = Path(sys.argv[3])
    while not release_gate.exists():
        time.sleep(0.01)
    lock.release()
"""


def _run_script(script: str, lock_path: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-c", script, str(lock_path)],
        check=True,
        capture_output=True,
        text=True,
        timeout=10,
    )


def test_old_lock_held_by_live_process_remains_owned(tmp_path: Path) -> None:
    lock_path = tmp_path / "bot.lock"
    owner = subprocess.Popen(
        [sys.executable, "-c", _OWNER_SCRIPT, str(lock_path)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        assert owner.stdout is not None
        assert owner.stdout.readline().strip() == "acquired"
        old = time.time() - (25 * 60 * 60)
        os.utime(lock_path, (old, old))

        contender = _run_script(_CONTENDER_SCRIPT, lock_path)

        assert contender.stdout.strip() == "blocked"
    finally:
        if owner.stdin is not None:
            owner.stdin.close()
        owner.wait(timeout=10)


def test_lock_left_by_dead_process_can_be_recovered(tmp_path: Path) -> None:
    lock_path = tmp_path / "bot.lock"
    _run_script(_CRASH_SCRIPT, lock_path)
    assert lock_path.exists()

    successor = ProcessLock(lock_path)
    successor.acquire()
    successor.release()


def test_fork_child_cleanup_closes_inherited_fd_without_unlocking(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    lock = ProcessLock(tmp_path / "bot.lock")
    lock._fd = 123
    unlocked: list[int] = []
    closed: list[int] = []

    monkeypatch.setattr(lock, "_unlock", unlocked.append)
    monkeypatch.setattr(process_lock_module.os, "close", closed.append)

    lock._close_inherited_after_fork()

    assert lock._fd is None
    assert closed == [123]
    assert unlocked == []


@pytest.mark.skipif(os.name != "posix", reason="requires real POSIX fork semantics")
def test_normal_fork_child_exit_does_not_unlock_parent(tmp_path: Path) -> None:
    lock_path = tmp_path / "bot.lock"
    owner = subprocess.Popen(
        [sys.executable, "-c", _FORK_CHILD_EXIT_SCRIPT, str(lock_path)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        assert owner.stdout is not None
        assert owner.stdout.readline().strip() == "child-exited"

        contender = _run_script(_CONTENDER_SCRIPT, lock_path)

        assert contender.stdout.strip() == "blocked"
    finally:
        if owner.stdin is not None:
            owner.stdin.close()
        owner.wait(timeout=10)


@pytest.mark.skipif(os.name != "posix", reason="requires real POSIX fork semantics")
def test_fork_child_does_not_keep_dead_parent_lock_alive(tmp_path: Path) -> None:
    lock_path = tmp_path / "bot.lock"
    child_alive_path = tmp_path / "child-alive"
    owner = subprocess.Popen(
        [
            sys.executable,
            "-c",
            _FORK_PARENT_CRASH_SCRIPT,
            str(lock_path),
            str(child_alive_path),
        ]
    )
    owner.wait(timeout=10)

    started = time.monotonic()
    successor = ProcessLock(lock_path)
    successor.acquire()
    elapsed = time.monotonic() - started
    successor.release()

    assert elapsed < 0.75


def test_acquire_locks_empty_file_before_writing_metadata(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    lock_path = tmp_path / "bot.lock"
    lock = ProcessLock(lock_path)
    sizes_seen_while_locking: list[int] = []

    def observe_empty_file(fd: int) -> bool:
        sizes_seen_while_locking.append(os.fstat(fd).st_size)
        return True

    monkeypatch.setattr(lock, "_try_lock", observe_empty_file)
    monkeypatch.setattr(lock, "_unlock", lambda _fd: None)

    lock.acquire()
    lock.release()

    assert sizes_seen_while_locking == [0]
    assert lock_path.read_text(encoding="utf-8").startswith("pid=")


@pytest.mark.skipif(os.name != "nt", reason="targets the Windows lock path")
def test_windows_lock_attempt_oserror_becomes_process_lock_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    lock = ProcessLock(tmp_path / "bot.lock")

    def fail_lock(_fd: int) -> bool:
        raise OSError("simulated Windows contention")

    monkeypatch.setattr(lock, "_try_lock", fail_lock)

    with pytest.raises(ProcessLockError) as exc_info:
        lock.acquire()

    assert isinstance(exc_info.value.__cause__, OSError)


def test_same_instance_cannot_acquire_twice(tmp_path: Path) -> None:
    lock_path = tmp_path / "bot.lock"
    lock = ProcessLock(lock_path)
    contender = ProcessLock(lock_path)

    lock.acquire()
    try:
        with pytest.raises(ProcessLockError):
            lock.acquire()
        with pytest.raises(ProcessLockError):
            contender.acquire()
    finally:
        lock.release()


def test_release_unregisters_its_atexit_callback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    lock = ProcessLock(tmp_path / "bot.lock")
    registered: list[object] = []
    unregistered: list[object] = []

    monkeypatch.setattr(process_lock_module.atexit, "register", registered.append)
    monkeypatch.setattr(process_lock_module.atexit, "unregister", unregistered.append)
    monkeypatch.setattr(lock, "_try_lock", lambda _fd: True)
    monkeypatch.setattr(lock, "_unlock", lambda _fd: None)

    lock.acquire()
    lock.release()

    assert registered == [lock.release]
    assert unregistered == [lock.release]


def test_former_owner_cannot_delete_successor_lock(tmp_path: Path) -> None:
    lock_path = tmp_path / "bot.lock"
    former_owner = ProcessLock(lock_path)
    successor = ProcessLock(lock_path)
    contender = ProcessLock(lock_path)

    former_owner.acquire()
    former_owner.release()
    successor.acquire()
    former_owner.release()

    with pytest.raises(ProcessLockError):
        contender.acquire()
    successor.release()


def test_simultaneous_processes_have_exactly_one_owner(tmp_path: Path) -> None:
    lock_path = tmp_path / "bot.lock"
    start_gate = tmp_path / "start"
    release_gate = tmp_path / "release"
    result_paths = [tmp_path / f"result-{index}" for index in range(2)]
    commands = [
        [
            sys.executable,
            "-c",
            _RACING_OWNER_SCRIPT,
            str(lock_path),
            str(start_gate),
            str(release_gate),
            str(result_path),
        ]
        for result_path in result_paths
    ]
    workers = [subprocess.Popen(command) for command in commands]
    try:
        start_gate.touch()
        deadline = time.monotonic() + 10
        while not all(result_path.exists() for result_path in result_paths):
            if time.monotonic() >= deadline:
                pytest.fail("timed out waiting for both racing lock results")
            time.sleep(0.01)
        results = [
            result_path.read_text(encoding="utf-8") for result_path in result_paths
        ]
        release_gate.touch()
        for worker in workers:
            worker.wait(timeout=10)
    finally:
        release_gate.touch(exist_ok=True)
        for worker in workers:
            if worker.poll() is None:
                worker.kill()
                worker.wait(timeout=10)

    assert sorted(results) == ["acquired", "blocked"]


def test_startup_releases_lock_when_polling_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    lock_path = tmp_path / "bot.lock"

    async def fail_polling() -> None:
        raise RuntimeError("polling failed")

    monkeypatch.setattr(app_main, "main", fail_polling)

    with pytest.raises(RuntimeError, match="polling failed"):
        app_main.run(lock_path)

    successor = ProcessLock(lock_path)
    successor.acquire()
    successor.release()
