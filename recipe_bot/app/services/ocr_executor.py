from __future__ import annotations

import asyncio
import multiprocessing
import os
import signal
import subprocess
from collections.abc import Callable
from multiprocessing.connection import Connection
from pathlib import Path

from app.services.upload_policy import UploadRejected


class OCRTimeout(TimeoutError):
    pass


class OCRUnavailable(RuntimeError):
    pass


OCRWorker = Callable[[list[Path]], str]


def _default_worker(
    paths: list[Path],
    pdf_dpi: int,
    max_chars: int,
    timeout_seconds: float,
) -> str:
    import time

    from app.services.ocr_service import OCRService

    return OCRService(
        pdf_dpi=pdf_dpi,
        max_chars=max_chars,
        deadline=time.monotonic() + timeout_seconds,
    ).extract_texts(paths)


def _run_worker(
    connection: Connection,
    worker: OCRWorker | None,
    paths: list[Path],
    pdf_dpi: int,
    max_chars: int,
    timeout_seconds: float,
) -> None:
    windows_job = None
    try:
        if os.name == "nt":
            windows_job = _create_windows_kill_on_close_job()
        else:
            os.setsid()
        text = (
            worker(paths)
            if worker is not None
            else _default_worker(paths, pdf_dpi, max_chars, timeout_seconds)
        )
        connection.send(("ok", text))
    except BaseException as exc:
        try:
            connection.send(("error", type(exc).__name__, str(exc)))
        except (BrokenPipeError, EOFError, OSError):
            pass
    finally:
        connection.close()
        if windows_job is not None:
            _close_windows_handle(windows_job)


def _create_windows_kill_on_close_job():
    import ctypes
    from ctypes import wintypes

    class JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_int64),
            ("PerJobUserTimeLimit", ctypes.c_int64),
            ("LimitFlags", wintypes.DWORD),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", wintypes.DWORD),
            ("SchedulingClass", wintypes.DWORD),
        ]

    class IO_COUNTERS(ctypes.Structure):
        _fields_ = [
            ("ReadOperationCount", ctypes.c_uint64),
            ("WriteOperationCount", ctypes.c_uint64),
            ("OtherOperationCount", ctypes.c_uint64),
            ("ReadTransferCount", ctypes.c_uint64),
            ("WriteTransferCount", ctypes.c_uint64),
            ("OtherTransferCount", ctypes.c_uint64),
        ]

    class JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
        _fields_ = [
            ("BasicLimitInformation", JOBOBJECT_BASIC_LIMIT_INFORMATION),
            ("IoInfo", IO_COUNTERS),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    kernel32.SetInformationJobObject.argtypes = [
        wintypes.HANDLE,
        ctypes.c_int,
        ctypes.c_void_p,
        wintypes.DWORD,
    ]
    kernel32.SetInformationJobObject.restype = wintypes.BOOL
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    kernel32.AssignProcessToJobObject.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL
    handle = kernel32.CreateJobObjectW(None, None)
    if not handle:
        raise OSError(ctypes.get_last_error(), "CreateJobObjectW failed")

    information = JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
    information.BasicLimitInformation.LimitFlags = 0x00002000
    configured = kernel32.SetInformationJobObject(
        handle,
        9,
        ctypes.byref(information),
        ctypes.sizeof(information),
    )
    assigned = configured and kernel32.AssignProcessToJobObject(
        handle,
        kernel32.GetCurrentProcess(),
    )
    if not assigned:
        error = ctypes.get_last_error()
        kernel32.CloseHandle(handle)
        raise OSError(error, "Could not own the OCR worker process tree")
    return handle


def _close_windows_handle(handle) -> None:
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL
    kernel32.CloseHandle(handle)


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
        loop = asyncio.get_running_loop()
        timeout_seconds = max(0.0, deadline - loop.time())
        receive, send = self._context.Pipe(duplex=False)
        process = self._context.Process(
            target=_run_worker,
            args=(
                send,
                self._worker,
                paths,
                self._pdf_dpi,
                self._max_chars,
                timeout_seconds,
            ),
            daemon=True,
        )
        started = False
        terminate_tree = False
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
                if result[1] == "OCRTimeout":
                    raise OCRTimeout(result[2])
                raise OCRUnavailable(f"OCR worker failed ({result[1]}).")
            text = result[1]
            if not isinstance(text, str):
                raise OCRUnavailable("OCR worker returned an invalid result.")
            if len(text) > self._max_chars:
                raise UploadRejected("OCR character limit exceeded.")
            return text
        except (OCRTimeout, OCRUnavailable, UploadRejected):
            terminate_tree = True
            raise
        except (EOFError, OSError, RuntimeError, TypeError, ValueError) as exc:
            terminate_tree = True
            raise OCRUnavailable("OCR worker is unavailable.") from exc
        finally:
            receive.close()
            send.close()
            if started:
                if terminate_tree:
                    await _terminate_process_tree(process)
                else:
                    await asyncio.to_thread(process.join, 1.0)
                    if process.is_alive():
                        await _terminate_process_tree(process)
                process.close()


async def _terminate_process_tree(process) -> None:
    pid = process.pid
    if os.name == "nt":
        try:
            result = await asyncio.to_thread(
                subprocess.run,
                ["taskkill", "/PID", str(pid), "/T", "/F"],
                check=False,
                capture_output=True,
                timeout=3.0,
            )
            if result.returncode != 0 and process.is_alive():
                process.terminate()
        except (OSError, subprocess.SubprocessError):
            if process.is_alive():
                process.terminate()
    else:
        try:
            os.killpg(pid, signal.SIGTERM)
        except (OSError, ProcessLookupError):
            if process.is_alive():
                process.terminate()

    await asyncio.to_thread(process.join, 0.75)

    if os.name != "nt":
        try:
            os.killpg(pid, signal.SIGKILL)
        except (OSError, ProcessLookupError):
            pass
    if process.is_alive():
        process.kill()
    await asyncio.to_thread(process.join, 1.0)
