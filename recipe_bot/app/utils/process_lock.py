import atexit
import os
import time
import weakref
from pathlib import Path


_ACTIVE_LOCKS: weakref.WeakSet["ProcessLock"] = weakref.WeakSet()


def _close_inherited_locks_after_fork() -> None:
    for lock in list(_ACTIVE_LOCKS):
        lock._close_inherited_after_fork()


if hasattr(os, "register_at_fork"):
    os.register_at_fork(after_in_child=_close_inherited_locks_after_fork)


class ProcessLockError(RuntimeError):
    pass


class ProcessLock:
    """A process-scoped, non-blocking lock backed by an OS file lock.

    Windows locks the first byte with ``msvcrt.locking``. Linux and other
    POSIX deployments use ``fcntl.flock``. Both operating systems release the
    lock when the owning process closes the file descriptor or exits, including
    an abrupt exit. The metadata file is deliberately not unlinked on release:
    its pathname can outlive an owner, but ownership cannot.
    """

    def __init__(self, path: Path, stale_after_seconds: int = 24 * 60 * 60):
        self.path = path
        # Retained for source compatibility. Lock age never determines ownership.
        self.stale_after_seconds = stale_after_seconds
        self._fd: int | None = None

    def acquire(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(str(self.path), os.O_CREAT | os.O_RDWR)
        try:
            try:
                acquired = self._try_lock(fd)
            except OSError as exc:
                raise self._contention_error() from exc
            if not acquired:
                raise self._contention_error()
            self._write_owner_details(fd)
        except BaseException:
            os.close(fd)
            raise

        self._fd = fd
        _ACTIVE_LOCKS.add(self)
        atexit.register(self.release)

    def release(self) -> None:
        fd = self._fd
        if fd is None:
            return

        self._fd = None
        _ACTIVE_LOCKS.discard(self)
        atexit.unregister(self.release)
        try:
            self._unlock(fd)
        finally:
            os.close(fd)

    def _close_inherited_after_fork(self) -> None:
        fd = self._fd
        if fd is None:
            return

        self._fd = None
        _ACTIVE_LOCKS.discard(self)
        atexit.unregister(self.release)
        os.close(fd)

    @staticmethod
    def _try_lock(fd: int) -> bool:
        os.lseek(fd, 0, os.SEEK_SET)
        if os.name == "nt":
            import msvcrt

            try:
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            except OSError:
                return False
            return True
        if os.name == "posix":
            import fcntl

            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return False
            return True
        raise RuntimeError(f"Unsupported process-lock platform: {os.name}")

    @staticmethod
    def _unlock(fd: int) -> None:
        os.lseek(fd, 0, os.SEEK_SET)
        if os.name == "nt":
            import msvcrt

            msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
            return
        if os.name == "posix":
            import fcntl

            fcntl.flock(fd, fcntl.LOCK_UN)
            return
        raise RuntimeError(f"Unsupported process-lock platform: {os.name}")

    def _write_owner_details(self, fd: int) -> None:
        details = f"pid={os.getpid()} started_at={int(time.time())}\n".encode()
        os.lseek(fd, 0, os.SEEK_SET)
        os.ftruncate(fd, 0)
        os.write(fd, details)
        os.fsync(fd)

    def _read_details(self) -> str:
        try:
            return self.path.read_text(encoding="utf-8", errors="ignore").strip()
        except OSError:
            return ""

    def _contention_error(self) -> ProcessLockError:
        details = self._read_details()
        message = f"Бот уже запущен. Lock-файл: {self.path}."
        if details:
            message = f"{message} {details}"
        return ProcessLockError(message)
