"""HTTP failures as `LLMError`s, for the adapters that speak HTTP themselves."""

from __future__ import annotations

from collections.abc import Callable

import httpx

from .base import LLMError, LLMRateLimited, LLMRejected, LLMUnavailable, Rejection


def error_message(reply: httpx.Response) -> str:
    """The provider's own words for a failure: `error.message`, a bare `error` string, or the body."""
    try:
        body = reply.json()
    except ValueError:
        return reply.text
    if isinstance(body, dict):
        error = body.get("error")
        if isinstance(error, dict) and error.get("message"):
            return str(error["message"])
        if isinstance(error, str) and error:
            return error
        if body.get("message"):
            return str(body["message"])
    return reply.text


def status_error(
    reply: httpx.Response,
    *,
    classify: Callable[[str], Rejection | None],
    credential_hint: str,
) -> LLMError:
    """The failure for an HTTP status. `classify` says what a rejection was about, if it knows."""
    message = error_message(reply)
    status = reply.status_code
    if status in (400, 422):
        return LLMRejected(message, status_code=status, reason=classify(message))
    if status == 401:
        return LLMUnavailable(
            f"no credentials accepted ({message}). {credential_hint}", status_code=status, credentials=True
        )
    if status == 429:
        return LLMRateLimited(message, status_code=status)
    return LLMError(message, status_code=status)


def unreachable(exc: httpx.HTTPError) -> LLMUnavailable:
    return LLMUnavailable(f"could not reach the API: {type(exc).__name__}: {exc}")
