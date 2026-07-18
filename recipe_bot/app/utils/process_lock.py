import atexit
import os
import time
from pathlib import Path


class ProcessLockError(RuntimeError):
    pass


class ProcessLock:
    def __init__(self, path: Path, stale_after_seconds: int = 24 * 60 * 60):
        self.path = path
        self.stale_after_seconds = stale_after_seconds
        self._fd: int | None = None

    def acquire(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if self.path.exists() and self._is_stale():
            self.path.unlink(missing_ok=True)
        try:
            self._fd = os.open(str(self.path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError as exc:
            details = self.path.read_text(encoding="utf-8", errors="ignore").strip()
            raise ProcessLockError(
                "Бот уже запущен или lock-файл остался после аварийного завершения. "
                f"Остановите второй процесс или удалите {self.path}. {details}"
            ) from exc
        os.write(self._fd, f"pid={os.getpid()} started_at={int(time.time())}\n".encode("utf-8"))
        atexit.register(self.release)

    def release(self) -> None:
        if self._fd is not None:
            os.close(self._fd)
            self._fd = None
        self.path.unlink(missing_ok=True)

    def _is_stale(self) -> bool:
        try:
            return time.time() - self.path.stat().st_mtime > self.stale_after_seconds
        except OSError:
            return False
