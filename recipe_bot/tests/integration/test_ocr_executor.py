import asyncio
import subprocess
import sys
import time
from pathlib import Path

import pytest

from app.services.ocr_executor import OCRExecutor, OCRTimeout, OCRUnavailable
from app.services.upload_policy import UploadRejected


def _slow_text(_paths: list[Path]) -> str:
    time.sleep(0.35)
    return "recipe"


def _oversized_text(_paths: list[Path]) -> str:
    return "x" * 11


def _late_marker(paths: list[Path]) -> str:
    time.sleep(0.35)
    paths[0].write_text("worker survived", encoding="utf-8")
    return "late"


def _grandchild_late_marker(paths: list[Path]) -> str:
    marker, ready = paths
    subprocess.Popen(
        [
            sys.executable,
            "-c",
            (
                "import pathlib,time; "
                f"pathlib.Path({str(ready)!r}).write_text('ready', encoding='utf-8'); "
                "time.sleep(1.5); "
                f"pathlib.Path({str(marker)!r}).write_text('grandchild survived', encoding='utf-8')"
            ),
        ]
    )
    time.sleep(3)
    return "late"


def _reject_text(_paths: list[Path]) -> str:
    raise UploadRejected("OCR character limit exceeded.")


@pytest.mark.asyncio
async def test_slow_native_ocr_does_not_block_event_loop() -> None:
    executor = OCRExecutor(max_workers=1, worker=_slow_text)
    heartbeat = 0

    async def beat() -> None:
        nonlocal heartbeat
        while heartbeat < 4:
            await asyncio.sleep(0.03)
            heartbeat += 1

    loop = asyncio.get_running_loop()
    text, _ = await asyncio.gather(
        executor.extract([], deadline=loop.time() + 2),
        beat(),
    )

    assert text == "recipe"
    assert heartbeat == 4


@pytest.mark.asyncio
async def test_timeout_terminates_native_worker(tmp_path: Path) -> None:
    marker = tmp_path / "late.txt"
    executor = OCRExecutor(max_workers=1, worker=_late_marker)
    loop = asyncio.get_running_loop()

    with pytest.raises(OCRTimeout):
        await executor.extract([marker], deadline=loop.time() + 0.08)

    await asyncio.sleep(0.45)
    assert not marker.exists()


@pytest.mark.asyncio
async def test_timeout_terminates_worker_process_tree(tmp_path: Path) -> None:
    marker = tmp_path / "grandchild-late.txt"
    ready = tmp_path / "grandchild-ready.txt"
    executor = OCRExecutor(max_workers=1, worker=_grandchild_late_marker)
    loop = asyncio.get_running_loop()

    with pytest.raises(OCRTimeout):
        await executor.extract([marker, ready], deadline=loop.time() + 1.0)

    assert ready.exists(), "test setup failed: grandchild did not start before timeout"
    await asyncio.sleep(1.2)
    assert not marker.exists()


@pytest.mark.asyncio
async def test_ocr_character_limit_is_enforced() -> None:
    executor = OCRExecutor(max_workers=1, max_chars=10, worker=_oversized_text)
    loop = asyncio.get_running_loop()

    with pytest.raises(UploadRejected, match="character"):
        await executor.extract([], deadline=loop.time() + 2)


@pytest.mark.asyncio
async def test_worker_start_failure_is_reported_as_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    executor = OCRExecutor(max_workers=1, worker=_slow_text)
    real_context = executor._context

    class FailedProcess:
        def start(self) -> None:
            raise OSError("process creation denied")

        def is_alive(self) -> bool:
            return False

        def join(self, _timeout: float) -> None:
            raise AssertionError("can only join a started process")

        def close(self) -> None:
            return None

    class FailedContext:
        def Pipe(self, *, duplex: bool):
            return real_context.Pipe(duplex=duplex)

        def Process(self, **_kwargs):
            return FailedProcess()

    monkeypatch.setattr(executor, "_context", FailedContext())
    loop = asyncio.get_running_loop()

    with pytest.raises(Exception) as error:
        await executor.extract([], deadline=loop.time() + 2)

    assert type(error.value) is OCRUnavailable


@pytest.mark.asyncio
async def test_worker_resource_rejection_keeps_public_domain_error() -> None:
    executor = OCRExecutor(max_workers=1, worker=_reject_text)
    loop = asyncio.get_running_loop()

    with pytest.raises(UploadRejected, match="character"):
        await executor.extract([], deadline=loop.time() + 2)


@pytest.mark.asyncio
async def test_process_concurrency_is_bounded() -> None:
    executor = OCRExecutor(max_workers=1, worker=_slow_text)
    loop = asyncio.get_running_loop()
    started = loop.time()

    await asyncio.gather(
        executor.extract([], deadline=started + 5),
        executor.extract([], deadline=started + 5),
    )

    assert loop.time() - started >= 0.65
