import json
import logging
import re
import time
from collections import deque
from collections.abc import Awaitable, Callable
from contextvars import ContextVar, Token
from pathlib import Path
from typing import Any
from uuid import uuid4


METRIC_LOGGER = logging.getLogger("foodbot.metrics")
PROTECTED_LOGGER = logging.getLogger("foodbot.protected")
GENERIC_FAILURE_MESSAGE = "Не удалось выполнить операцию. Попробуйте позже."
_SAFE_LABEL = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
_CORRELATION_ID: ContextVar[str | None] = ContextVar(
    "foodbot_correlation_id", default=None
)


class PublicError(Exception):
    """Stable user-visible error which never contains an external exception message."""

    def __init__(self, code: str, user_message: str, retryable: bool) -> None:
        super().__init__(code)
        self.code = _safe_label(code, "internal_error")
        self.user_message = user_message
        self.retryable = retryable


class MetricRegistry:
    """Small process-local evidence buffer; labels are bounded internal identifiers."""

    def __init__(self, capacity: int = 512) -> None:
        if capacity <= 0:
            raise ValueError("Metric capacity must be positive.")
        self.capacity = capacity
        self._events: deque[dict[str, str | float]] = deque(maxlen=capacity)

    def record(self, event: dict[str, str | float]) -> None:
        self._events.append(dict(event))

    def snapshot(self) -> list[dict[str, str | float]]:
        return [dict(event) for event in self._events]

    def clear(self) -> None:
        self._events.clear()


metric_registry = MetricRegistry()


def _safe_label(value: str, fallback: str) -> str:
    return value if _SAFE_LABEL.fullmatch(value) else fallback


def new_correlation_id() -> str:
    return uuid4().hex


def current_correlation_id() -> str:
    correlation_id = _CORRELATION_ID.get()
    if correlation_id is None:
        correlation_id = new_correlation_id()
        _CORRELATION_ID.set(correlation_id)
    return correlation_id


def set_correlation_id(correlation_id: str | None = None) -> Token[str | None]:
    return _CORRELATION_ID.set(correlation_id or new_correlation_id())


def reset_correlation_id(token: Token[str | None]) -> None:
    _CORRELATION_ID.reset(token)


def public_error_text(error: PublicError, correlation_id: str | None = None) -> str:
    reference = correlation_id or current_correlation_id()
    return f"{error.user_message}\nКод обращения: {reference}"


def record_event(
    *,
    correlation_id: str,
    operation: str,
    duration: float,
    outcome: str,
    error_code: str,
) -> None:
    event: dict[str, str | float] = {
        "correlation_id": correlation_id,
        "operation": _safe_label(operation, "failure"),
        "duration": round(max(0.0, float(duration)), 6),
        "outcome": _safe_label(outcome, "failure"),
        "error_code": _safe_label(error_code, "internal_error"),
    }
    metric_registry.record(event)
    METRIC_LOGGER.info(
        json.dumps(event, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    )


def _traceback_location(exc: BaseException) -> str | None:
    traceback = exc.__traceback__
    if traceback is None:
        return None
    while traceback.tb_next is not None:
        traceback = traceback.tb_next
    filename = Path(traceback.tb_frame.f_code.co_filename).name
    return f"{filename}:{traceback.tb_lineno}"


def record_protected_failure(
    *, correlation_id: str, error_code: str, exc: BaseException
) -> None:
    record = {
        "correlation_id": correlation_id,
        "error_code": _safe_label(error_code, "internal_error"),
        "exception_type": type(exc).__name__,
        "traceback_location": _traceback_location(exc),
    }
    PROTECTED_LOGGER.error(
        json.dumps(record, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    )


def report_failure(
    error: PublicError,
    *,
    operation: str,
    started_at: float,
    exc: BaseException | None = None,
) -> str:
    correlation_id = current_correlation_id()
    record_event(
        correlation_id=correlation_id,
        operation=operation,
        duration=time.monotonic() - started_at,
        outcome="failure",
        error_code=error.code,
    )
    if exc is not None:
        record_protected_failure(
            correlation_id=correlation_id, error_code=error.code, exc=exc
        )
    return public_error_text(error, correlation_id)


async def _send_failure(event: Any, text: str) -> None:
    callback = getattr(event, "callback_query", None)
    if callback is not None:
        callback_answer = getattr(callback, "answer", None)
        if callback_answer is None:
            raise RuntimeError("Callback response is unavailable.")
        message = getattr(callback, "message", None)
        message_answer = getattr(message, "answer", None)
        if message_answer is None:
            await callback_answer(_bounded_callback_text(text), show_alert=True)
            return
        try:
            await message_answer(text)
        except Exception as exc:
            record_protected_failure(
                correlation_id=current_correlation_id(),
                error_code="telegram_failure",
                exc=exc,
            )
            await callback_answer(_bounded_callback_text(text), show_alert=True)
            return
        await callback_answer()
        return

    target = event
    if getattr(event, "message", None) is not None:
        target = event.message
    elif getattr(event, "edited_message", None) is not None:
        target = event.edited_message
    answer = getattr(target, "answer", None)
    if answer is None:
        raise RuntimeError("Failure response is unavailable.")
    await answer(text)


def _bounded_callback_text(text: str) -> str:
    if len(text) <= 200:
        return text
    marker = "\nКод обращения:"
    marker_at = text.rfind(marker)
    if marker_at >= 0:
        reference = text[marker_at:]
        prefix_length = max(0, 199 - len(reference))
        return f"{text[:prefix_length]}…{reference}"
    return f"{text[:199]}…"


class OperationalMiddleware:
    async def __call__(
        self,
        handler: Callable[[Any, dict[str, Any]], Awaitable[Any]],
        event: Any,
        data: dict[str, Any],
    ) -> Any:
        started_at = time.monotonic()
        correlation_id = new_correlation_id()
        token = set_correlation_id(correlation_id)
        data["correlation_id"] = correlation_id
        try:
            return await handler(event, data)
        except Exception as exc:
            error = (
                exc
                if isinstance(exc, PublicError)
                else PublicError("internal_error", GENERIC_FAILURE_MESSAGE, True)
            )
            record_event(
                correlation_id=correlation_id,
                operation="failure",
                duration=time.monotonic() - started_at,
                outcome="failure",
                error_code=error.code,
            )
            record_protected_failure(
                correlation_id=correlation_id, error_code=error.code, exc=exc
            )
            try:
                await _send_failure(event, public_error_text(error, correlation_id))
            except Exception as send_exc:
                record_protected_failure(
                    correlation_id=correlation_id,
                    error_code="telegram_failure",
                    exc=send_exc,
                )
            return None
        finally:
            reset_correlation_id(token)
