import asyncio
from collections.abc import Awaitable
import json
import math
import os
from pathlib import Path
import tempfile
import time

from sqlalchemy.engine import make_url

from app.config import settings
from app.db.database import DatabaseRevisionError, assert_database_revision


HealthPayload = dict[str, str]


def write_heartbeat(path: Path, *, now: float | None = None) -> None:
    """Atomically publish event-loop readiness without exposing runtime details."""
    heartbeat_path = Path(path)
    heartbeat_path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{heartbeat_path.name}.",
        suffix=".tmp",
        dir=heartbeat_path.parent,
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            json.dump(
                {"version": 1, "timestamp": time.time() if now is None else now},
                stream,
                separators=(",", ":"),
                sort_keys=True,
            )
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, heartbeat_path)
    finally:
        temporary.unlink(missing_ok=True)


def _database_missing(database_url: str) -> bool:
    url = make_url(database_url)
    if url.get_backend_name() != "sqlite" or url.database == ":memory:":
        return False
    return not url.database or not Path(url.database).resolve().is_file()


def check_health(
    database_url: str,
    heartbeat_path: Path,
    max_age_seconds: float,
    *,
    now: float | None = None,
) -> HealthPayload:
    """Return a redacted readiness result without mutating database state."""
    if _database_missing(database_url):
        return {"status": "error", "reason": "database_missing"}
    try:
        assert_database_revision(database_url)
    except DatabaseRevisionError:
        return {"status": "error", "reason": "schema_not_at_head"}
    except Exception:
        return {"status": "error", "reason": "database_unavailable"}

    try:
        payload = json.loads(Path(heartbeat_path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"status": "error", "reason": "heartbeat_missing"}
    except (OSError, UnicodeError, json.JSONDecodeError):
        return {"status": "error", "reason": "heartbeat_invalid"}

    timestamp = payload.get("timestamp") if isinstance(payload, dict) else None
    if (
        isinstance(timestamp, bool)
        or not isinstance(timestamp, (int, float))
        or not math.isfinite(timestamp)
    ):
        return {"status": "error", "reason": "heartbeat_invalid"}
    current_time = time.time() if now is None else now
    if timestamp > current_time:
        return {"status": "error", "reason": "heartbeat_in_future"}
    if current_time - timestamp > max_age_seconds:
        return {"status": "error", "reason": "heartbeat_stale"}
    return {"status": "ok", "reason": "ready"}


async def _publish_heartbeats(path: Path, interval_seconds: float) -> None:
    while True:
        write_heartbeat(path)
        await asyncio.sleep(interval_seconds)


async def supervise_with_heartbeat(
    polling: Awaitable[None],
    heartbeat_path: Path,
    interval_seconds: float,
) -> None:
    """Stop polling if heartbeat publication fails and clear readiness on exit."""
    polling_task = asyncio.ensure_future(polling)
    heartbeat_task = asyncio.create_task(
        _publish_heartbeats(heartbeat_path, interval_seconds)
    )
    tasks = (polling_task, heartbeat_task)
    try:
        done, _pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        if heartbeat_task in done:
            heartbeat_task.result()
        if polling_task in done:
            polling_task.result()
    finally:
        for task in tasks:
            if not task.done():
                task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        Path(heartbeat_path).unlink(missing_ok=True)


def main() -> int:
    result = check_health(
        settings.database_url,
        settings.heartbeat_path,
        settings.heartbeat_max_age_seconds,
    )
    print(json.dumps(result, separators=(",", ":"), sort_keys=True))
    return 0 if result["status"] == "ok" else 1


if __name__ == "__main__":
    raise SystemExit(main())
