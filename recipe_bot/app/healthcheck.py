import os
from pathlib import Path


READY_MARKER = Path(os.getenv("HEALTHCHECK_MARKER", "/tmp/foodbot-ready"))


def is_healthy(marker: Path = READY_MARKER, pid: int = 1) -> bool:
    if not marker.is_file():
        return False
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def main() -> int:
    return 0 if is_healthy() else 1


if __name__ == "__main__":
    raise SystemExit(main())
