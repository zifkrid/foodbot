from __future__ import annotations

import asyncio
import multiprocessing
from collections.abc import Callable
from multiprocessing.connection import Connection
from pathlib import Path

from app.services.upload_policy import UploadRejected


class OCRTimeout(TimeoutError):
    pass


class OCRUnavailable(RuntimeError):
    pass


OCRWorker = Callable[[list[Path]], str]


def _default_worker(paths: list[Path], pdf_dpi: int, max_chars: int) -> str:
    from app.services.ocr_service import OCRService

    return OCRService(pdf_dpi=pdf_dpi, max_chars=max_chars).extract_texts(paths)


def _run_worker(
    connection: Connection,
    worker: OCRWorker | None,
    paths: list[Path],
    pdf_dpi: int,
    max_chars: int,
) -> None:
    try:
        text = worker(paths) if worker is not None else _default_worker(paths, pdf_dpi, max_chars)
        connection.send(("ok", text))
    except BaseException as exc:
        connection.send(("error", type(exc).__name__, str(exc)))
    finally:
        connection.close()


class OCRExecutor:
    def __init__(
        self,
        *,
        max_workers: int,
        max_chars: int = 50_000,
        pdf_dpi: int = 150,
        worker: OCRWorker | None = None,
    ) -> None:
        if max_workers <= 0 or max_chars <= 0 or pdf_dpi <= 0:
            raise ValueError("OCR executor limits must be positive.")
        self._slots = asyncio.Semaphore(max_workers)
        self._max_chars = max_chars
        self._pdf_dpi = pdf_dpi
        self._worker = worker
        self._context = multiprocessing.get_context("spawn")

    async def extract(self, paths: list[Path], deadline: float) -> str:
        loop = asyncio.get_running_loop()
        remaining = deadline - loop.time()
        if remaining <= 0:
            raise OCRTimeout("OCR deadline expired.")
        try:
            await asyncio.wait_for(self._slots.acquire(), timeout=remaining)
        except TimeoutError as exc:
            raise OCRTimeout("OCR deadline expired while waiting for a worker.") from exc
        try:
            return await self._run(paths, deadline)
        finally:
            self._slots.release()

    async def _run(self, paths: list[Path], deadline: float) -> str:
        receive, send = self._context.Pipe(duplex=False)
        process = self._context.Process(
            target=_run_worker,
            args=(send, self._worker, paths, self._pdf_dpi, self._max_chars),
            daemon=True,
        )
        started = False
        try:
            process.start()
            started = True
            send.close()
            loop = asyncio.get_running_loop()
            ready = await asyncio.to_thread(receive.poll, max(0.0, deadline - loop.time()))
            if not ready:
                raise OCRTimeout("OCR execution exceeded its deadline.")
            result = receive.recv()
            if result[0] != "ok":
                if result[1] == "UploadRejected":
                    raise UploadRejected(result[2])
                raise OCRUnavailable(f"OCR worker failed ({result[1]}).")
            text = result[1]
            if not isinstance(text, str):
                raise OCRUnavailable("OCR worker returned an invalid result.")
            if len(text) > self._max_chars:
                raise UploadRejected("OCR character limit exceeded.")
            return text
        except (OCRTimeout, OCRUnavailable, UploadRejected):
            raise
        except (EOFError, OSError, RuntimeError, TypeError, ValueError) as exc:
            raise OCRUnavailable("OCR worker is unavailable.") from exc
        finally:
            receive.close()
            send.close()
            if started:
                if process.is_alive():
                    process.terminate()
                await asyncio.to_thread(process.join, 1.0)
                if process.is_alive():
                    process.kill()
                    await asyncio.to_thread(process.join, 1.0)
                process.close()
