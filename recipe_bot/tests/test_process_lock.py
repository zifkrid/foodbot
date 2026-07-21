from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

import app.main as app_main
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
    print("blocked", flush=True)
else:
    print("acquired", flush=True)
    time.sleep(1)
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
    gate = tmp_path / "start"
    command = [sys.executable, "-c", _RACING_OWNER_SCRIPT, str(lock_path), str(gate)]
    workers = [
        subprocess.Popen(command, stdout=subprocess.PIPE, text=True) for _ in range(2)
    ]
    try:
        gate.touch()
        results = [worker.communicate(timeout=10)[0].strip() for worker in workers]
    finally:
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
