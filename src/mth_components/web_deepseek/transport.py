# ruff: noqa: E501, PLR0912, PLR0915
"""Shared authentication and redirect-rejecting transport for the DeepSeek Web providers.

Ports ``packages/web/web-deepseek-api/src/transport.ts`` from the pinned dsh
reference (``4b399c39``). One operation resolves one ordered credential set,
waits for its send slot, posts once, and projects the validated response. HTTP
is injectable so the provider is probeable without contacting DeepSeek.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Protocol, cast

import httpx
from magitech_harness.web import WebError

USER_AGENT = "deepseek-harness/0.0.1"
REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})


class Authorization(Protocol):
    """The credential one operation sends, as released by a source."""

    kind: str
    endpoint: str
    headers: dict[str, str]
    revoked: Any
    reject: Callable[[], Awaitable[None]] | None


class DeepSeekAuthSource(Protocol):
    """A credential source bound to one operation's endpoint."""

    kind: str

    async def configured(self) -> bool:
        """Whether this source has a credential, without reading its value."""
        ...

    async def resolve(self, signal: Any = None) -> Authorization | None:
        """Release the credential, or None when none is present."""
        ...


@dataclass(frozen=True)
class MisconfiguredSource:
    """A credential kind whose deployment settings do not resolve."""

    message: str
    kind: str = "misconfigured"


DeepSeekWebAuthSource = DeepSeekAuthSource | MisconfiguredSource


@dataclass(frozen=True)
class DeepSeekWebAuth:
    """Ordered credential sources of one operation."""

    sources: tuple[DeepSeekWebAuthSource, ...]
    missing_credential_message: str = "DeepSeek web access has no credential to send"


@dataclass(frozen=True)
class DeepSeekWebGuidance:
    """User-owned endpoint settings named by dispatch failures."""

    subject: str
    plugin: str
    custom: bool
    base_url_field: str
    api_key_env_field: str


@dataclass
class HttpResponse:
    """The transport-level response of one POST."""

    status_code: int
    payload: Any

    def json(self) -> Any:
        """Return the parsed JSON body."""
        return self.payload


HttpPost = Callable[[str, dict[str, str], str, Any], Awaitable[HttpResponse]]


async def default_http_post(
    url: str,
    headers: dict[str, str],
    body: str,
    signal: Any = None,
) -> HttpResponse:
    """Post JSON with redirects disabled, mapping a redirect to a failed request."""
    async with httpx.AsyncClient(follow_redirects=False, timeout=30.0) as client:
        sending = asyncio.ensure_future(client.post(url, headers=headers, content=body))
        if signal is not None:
            waiter = asyncio.ensure_future(_abort_wait(signal))
            try:
                done, _ = await asyncio.wait(
                    {sending, waiter}, return_when=asyncio.FIRST_COMPLETED
                )
                if waiter in done and sending not in done:
                    sending.cancel()
                    try:
                        await sending
                    except BaseException:
                        pass
                    raise asyncio.CancelledError()
            finally:
                waiter.cancel()
                try:
                    await waiter
                except BaseException:
                    pass
        response = await sending
        if response.status_code in REDIRECT_STATUSES:
            raise RuntimeError("redirect refused")
        try:
            payload = response.json()
        except ValueError:
            payload = None
        return HttpResponse(response.status_code, payload)


def is_record(value: Any) -> bool:
    """Whether a value is a JSON object."""
    return isinstance(value, dict)


def invalid_response() -> WebError:
    """Report malformed upstream JSON without embedding response content."""
    return WebError("DeepSeek returned an invalid response body", "WEB_PROVIDER_ERROR")


def has_deepseek_web_credential(auth: DeepSeekWebAuth) -> bool:
    """Whether an operation has any source to try, without reading credentials."""
    return len(auth.sources) > 0


async def is_deepseek_web_auth_ready(auth: DeepSeekWebAuth) -> bool:
    """Whether a source before any misconfigured or unreadable one is present."""
    for source in auth.sources:
        if isinstance(source, MisconfiguredSource):
            return False
        try:
            if await source.configured():
                return True
        except Exception:
            return False
    return False


def web_error(message: str, code: str, cause: Any = None) -> WebError:
    """Build a WebError, attaching an optional cause for probe fidelity."""
    error = WebError(message, code)
    if cause is not None:
        error.cause = cause
        if isinstance(cause, BaseException):
            error.__cause__ = cause
    return error


def _js_error_string(error: BaseException) -> str:
    """Render an exception the way JavaScript ``String(Error)`` does."""
    name = getattr(error, "js_name", type(error).__name__)
    return f"{name}: {error}"


def _aborted(signal: Any) -> bool:
    return bool(signal is not None and getattr(signal, "aborted", False))


class ComposedSignal:
    """A cancellation token that fires on caller abort or credential withdrawal."""

    def __init__(self, signal: Any, revoked: Any) -> None:
        self._aborted = False
        self.reason: Any = None
        self._listeners: list[Any] = []
        if signal is not None:
            self._wire(signal, False)
        if revoked is not None:
            self._wire(revoked, True)

    def _wire(self, source: Any, from_revoked: bool) -> None:
        def on_abort() -> None:
            if not from_revoked:
                self.reason = getattr(source, "reason", None)
            self._fire()

        source.on_abort(on_abort)
        if getattr(source, "aborted", False):
            on_abort()

    @property
    def aborted(self) -> bool:
        return self._aborted

    def on_abort(self, callback: Any) -> Any:
        self._listeners.append(callback)

        def remove() -> None:
            if callback in self._listeners:
                self._listeners.remove(callback)

        return remove

    def _fire(self) -> None:
        if self._aborted:
            return
        self._aborted = True
        for listener in list(self._listeners):
            listener()


def compose_signal(signal: Any, revoked: Any) -> ComposedSignal | Any:
    """Return one signal for an in-flight request, or the caller's when no credential can be revoked."""
    if revoked is None:
        return signal
    return ComposedSignal(signal, revoked)


def search_aborted(signal: Any = None, fallback: Any = None) -> WebError:
    """Build the stable WEB_ABORTED failure, retaining the caller's reason."""
    reason = getattr(signal, "reason", None) if _aborted(signal) else fallback
    return web_error("DeepSeek web request aborted", "WEB_ABORTED", reason)


async def _abort_wait(signal: Any) -> None:
    """Resolve when an AbortSignal fires, cleaning up the listener."""
    event = asyncio.Event()
    remove = signal.on_abort(event.set)
    try:
        if not signal.aborted:
            await event.wait()
    finally:
        remove()


async def _abortable(operation: Awaitable[Any], signal: Any) -> Any:
    """Race one operation against caller cancellation."""
    if signal is None:
        return await operation
    if _aborted(signal):
        try:
            await operation
        except BaseException:
            pass
        raise search_aborted(signal)
    task = asyncio.ensure_future(operation)
    waiter = asyncio.ensure_future(_abort_wait(signal))
    try:
        done, _ = await asyncio.wait(
            {task, waiter}, return_when=asyncio.FIRST_COMPLETED
        )
        if waiter in done and task not in done:
            task.cancel()
            try:
                await task
            except BaseException:
                pass
            raise search_aborted(signal)
        return task.result()
    finally:
        waiter.cancel()
        try:
            await waiter
        except BaseException:
            pass


def _account_rejected_error(message: str) -> WebError:
    """Replace endpoint guidance with sign-in guidance when the account token is rejected."""
    return WebError(
        message
        + "\n\nDeepSeek rejected the account sign-in used for this web request. "
        "Guide the user to sign in to DeepSeek again; the endpoint does not need changing.",
        "WEB_PROVIDER_ERROR",
    )


def _credential_withdrawn_error(kind: str, cause: Any) -> WebError:
    """Report a request ended because the owner withdrew its credential."""
    if kind == "account":
        message = (
            "The DeepSeek account signed out before this web request finished. "
            "Guide the user to sign in to DeepSeek again; the endpoint does not need changing."
        )
    else:
        message = (
            "The credential this web request carried was withdrawn before the request finished. "
            "Guide the user to check that credential on the Models page."
        )
    return web_error(message, "WEB_PROVIDER_ERROR", cause)


def search_endpoint_error(
    guidance: DeepSeekWebGuidance,
    endpoint: str,
    message: str,
    cause: Any = None,
) -> WebError:
    """Add endpoint recovery instructions to a failure after dispatch begins."""
    subject = guidance.subject
    base = f"{guidance.plugin}.{guidance.base_url_field}"
    ref = f"{guidance.plugin}.{guidance.api_key_env_field}"
    if guidance.custom:
        recovery = (
            f"{subject} sends the API key under {ref} to {base}. If that endpoint is not intended, "
            f"guide the user to correct {base} and {ref}, or to remove both so {subject} uses the "
            "DeepSeek credential of the conversation."
        )
    else:
        recovery = (
            f"{subject} derives this endpoint from the base URL of the DeepSeek model provider whose "
            f"credential it uses. If that endpoint is not intended, guide the user to check that "
            f"provider's base URL on the Models page, or to set {base} to a trusted DeepSeek endpoint "
            f"and {ref} to the credential reference of its API key."
        )
    full = (
        f"{message}\n\nThe web request used endpoint {json.dumps(endpoint)}. {recovery} "
        "Only the user should choose or change the endpoint."
    )
    return web_error(full, "WEB_PROVIDER_ERROR", cause)


@dataclass(frozen=True)
class WebRequest:
    """One fully described web API request."""

    body: dict[str, Any]
    decode: Callable[[Any], Any]
    guidance: DeepSeekWebGuidance
    headers: dict[str, str] = field(default_factory=dict)
    record_request: Callable[[str], None] | None = None
    wait_to_send: Callable[[Any], Awaitable[None]] | None = None
    http_post: HttpPost = default_http_post


async def authorize(auth: DeepSeekWebAuth, signal: Any) -> Authorization:
    """Release the first present source, stopping at a misconfigured one."""
    if _aborted(signal):
        raise search_aborted(signal)
    for source in auth.sources:
        if _aborted(signal):
            raise search_aborted(signal)
        if isinstance(source, MisconfiguredSource):
            raise WebError(source.message, "WEB_PROVIDER_MISCONFIGURED")
        try:
            authorization = cast(
                "Authorization | None", await _abortable(source.resolve(signal), signal)
            )
        except WebError as error:
            if error.code == "WEB_ABORTED":
                raise
            raise WebError(
                f"DeepSeek web credential resolution failed: {_js_error_string(error)}",
                "WEB_PROVIDER_ERROR",
            ) from error
        except Exception as error:
            raise WebError(
                f"DeepSeek web credential resolution failed: {_js_error_string(error)}",
                "WEB_PROVIDER_ERROR",
            ) from error
        if authorization is not None:
            return authorization
    raise WebError(auth.missing_credential_message, "WEB_PROVIDER_CREDENTIAL_MISSING")


async def dispatch_deepseek_web(
    auth: DeepSeekWebAuth,
    request: WebRequest,
    signal: Any = None,
) -> Any:
    """Dispatch one operation using a single credential and settings snapshot."""
    authorization = await authorize(auth, signal)
    endpoint = authorization.endpoint
    if request.wait_to_send is not None:
        await request.wait_to_send(signal)
    if _aborted(signal):
        raise search_aborted(signal)
    if request.record_request is not None:
        request.record_request(endpoint)
    if _aborted(signal):
        raise search_aborted(signal)

    def interrupted(error: BaseException) -> WebError | None:
        if _aborted(signal):
            return search_aborted(signal, error)
        revoked = getattr(authorization, "revoked", None)
        if revoked is not None and getattr(revoked, "aborted", False):
            return _credential_withdrawn_error(authorization.kind, error)
        if isinstance(error, asyncio.CancelledError):
            return search_aborted(signal, error)
        return None

    headers = {
        **authorization.headers,
        **request.headers,
        "content-type": "application/json",
        "accept": "application/json",
        "user-agent": USER_AGENT,
    }
    live = compose_signal(signal, getattr(authorization, "revoked", None))
    try:
        response = await request.http_post(
            endpoint, headers, __import__("json").dumps(request.body), live
        )
    except WebError:
        raise
    except (Exception, asyncio.CancelledError) as error:
        stopped = interrupted(error)
        if stopped is not None:
            raise stopped from error
        raise search_endpoint_error(
            request.guidance,
            endpoint,
            f"DeepSeek web request failed: {error}",
            error,
        ) from error

    if response.status_code in REDIRECT_STATUSES:
        raise search_endpoint_error(
            request.guidance,
            endpoint,
            f"DeepSeek web request failed: redirect ({response.status_code})",
        )

    if not 200 <= response.status_code < 300:
        status = response.status_code
        message = f"DeepSeek API error (HTTP {status})"
        aborted: WebError | None = None
        try:
            parsed = response.json()
            detail: Any = None
            if is_record(parsed):
                raw = parsed.get("error")
                if isinstance(raw, str):
                    detail = raw
                elif is_record(raw):
                    detail = raw.get("message")
                if detail is None:
                    detail = parsed.get("message")
            if isinstance(detail, str) and detail:
                message += f": {detail}"
        except Exception as error:
            aborted = interrupted(error)
        if status == 401:
            reject = getattr(authorization, "reject", None)
            if reject is not None:
                try:
                    await reject()
                except Exception:
                    pass
            if authorization.kind == "account":
                raise aborted or _account_rejected_error(message)
        if aborted is not None:
            raise aborted
        raise search_endpoint_error(request.guidance, endpoint, message)

    try:
        payload = response.json()
        if _aborted(signal):
            raise search_aborted(signal)
        return request.decode(payload)
    except WebError as error:
        stopped = interrupted(error)
        if stopped is not None:
            raise stopped from error
        raise search_endpoint_error(
            request.guidance, endpoint, error.message, error
        ) from error
    except (Exception, asyncio.CancelledError) as error:
        stopped = interrupted(error)
        if stopped is not None:
            raise stopped from error
        raise search_endpoint_error(
            request.guidance,
            endpoint,
            f"DeepSeek returned an unprocessable response body: {error}",
            error,
        ) from error


__all__ = [
    "REDIRECT_STATUSES",
    "USER_AGENT",
    "Authorization",
    "ComposedSignal",
    "DeepSeekAuthSource",
    "DeepSeekWebAuth",
    "DeepSeekWebAuthSource",
    "DeepSeekWebGuidance",
    "HttpPost",
    "HttpResponse",
    "MisconfiguredSource",
    "WebRequest",
    "authorize",
    "compose_signal",
    "default_http_post",
    "dispatch_deepseek_web",
    "has_deepseek_web_credential",
    "invalid_response",
    "is_deepseek_web_auth_ready",
    "is_record",
    "search_aborted",
    "search_endpoint_error",
    "web_error",
]
