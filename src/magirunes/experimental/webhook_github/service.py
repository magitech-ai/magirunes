"""Standalone GitHub webhook intake for Magimoire sessions and goals."""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import hmac
import json
import uuid
from collections import deque
from collections.abc import Awaitable, Callable, Mapping
from typing import Any, ClassVar

from animas import Context, Service

DEFAULT_EVENTS = ("push", "pull_request", "issues", "issue_comment")
_MAX_DELIVERY_HISTORY = 256

DispatchHook = Callable[[dict[str, Any]], Awaitable[Any] | Any]


def _header_get(headers: Mapping[str, str], name: str) -> str | None:
    target = name.lower()
    for key, val in headers.items():
        if key.lower() == target:
            return val
    return None


def _format_event_summary(
    event_type: str, payload: Mapping[str, Any]
) -> tuple[str, str]:
    repo = str((payload.get("repository") or {}).get("full_name") or "unknown/repo")
    if event_type == "push":
        ref = str(payload.get("ref") or "unknown")
        commits = payload.get("commits") or []
        objective = (
            f"Review GitHub push on {repo} ({ref}) with {len(commits)} commit(s)"
        )
        prompt = f"{objective}\n\nAfter={payload.get('after')}"
        return objective, prompt
    if event_type == "pull_request":
        action = str(payload.get("action") or "updated")
        pr = payload.get("pull_request") or {}
        num = pr.get("number", "?")
        title = pr.get("title") or ""
        objective = f"Handle GitHub PR #{num} ({action}) in {repo}: {title}".strip()
        prompt = f"{objective}\n\nURL={pr.get('html_url') or ''}"
        return objective, prompt
    if event_type in {"issues", "issue_comment"}:
        action = str(payload.get("action") or "updated")
        issue = payload.get("issue") or {}
        num = issue.get("number", "?")
        title = issue.get("title") or ""
        objective = (
            f"Handle GitHub {event_type} #{num} ({action}) in {repo}: {title}".strip()
        )
        comment_body = (payload.get("comment") or {}).get("body") or ""
        prompt = f"{objective}\n\n{comment_body}".strip()
        return objective, prompt
    objective = f"Handle GitHub {event_type} event in {repo}"
    return objective, objective


class WebhookGithubService(Service):
    """``ctx.webhookGithub``: Standalone GitHub webhook intake and dispatcher."""

    provide = "webhookGithub"
    inject: ClassVar[list[str]] = []

    def __init__(
        self,
        ctx: Context,
        config: Mapping[str, Any] | None = None,
        *,
        on_dispatch: DispatchHook | None = None,
    ) -> None:
        super().__init__(ctx, "webhookGithub")
        cfg = dict(config or {})
        raw_secret = cfg.get("secret")
        self._secret: str | None = str(raw_secret) if raw_secret else None
        raw_events = cfg.get("events", DEFAULT_EVENTS)
        self._events: tuple[str, ...] = tuple(str(ev) for ev in raw_events)
        self._create_goal: bool = bool(cfg.get("create_goal", True))
        self._auto_prompt: bool = bool(cfg.get("auto_prompt", False))
        cfg_dispatch = cfg.get("on_dispatch")
        self._on_dispatch: DispatchHook | None = on_dispatch or (
            cfg_dispatch if callable(cfg_dispatch) else None
        )
        self._seen_deliveries: deque[str] = deque(maxlen=_MAX_DELIVERY_HISTORY)
        self._deliveries: list[dict[str, Any]] = []
        self._server: asyncio.AbstractServer | None = None

    async def init(self) -> Callable[[], None]:
        """Return lifecycle disposer that stops any active HTTP webhook server."""

        def dispose() -> None:
            if self._server is not None:
                self._server.close()
                self._server = None

        return dispose

    def verify_signature(self, raw_body: bytes, signature: str | None) -> bool:
        """Verify ``X-Hub-Signature-256`` against *raw_body* (fail-closed)."""
        if not self._secret:
            return True
        if not signature:
            return False
        expected = (
            "sha256="
            + hmac.new(
                self._secret.encode("utf-8"),
                raw_body,
                hashlib.sha256,
            ).hexdigest()
        )
        return hmac.compare_digest(expected, signature)

    def status(self) -> dict[str, Any]:
        """Report configured events, signature enforcement, and delivery count."""
        return {
            "available": True,
            "configured_events": list(self._events),
            "has_secret": self._secret is not None,
            "create_goal": self._create_goal,
            "listening": self._server is not None and self._server.is_serving(),
            "deliveries": len(self._deliveries),
        }

    def list_deliveries(self) -> list[dict[str, Any]]:
        """Return shallow copies of recorded deliveries."""
        return [dict(item) for item in self._deliveries]

    async def handle_request(
        self,
        headers: Mapping[str, str],
        raw_body: bytes,
    ) -> tuple[int, dict[str, Any]]:
        """Verify headers/signature and process one HTTP GitHub webhook request."""
        event_type = (_header_get(headers, "X-GitHub-Event") or "").strip()
        if not event_type:
            return 400, {"status": "error", "reason": "missing X-GitHub-Event header"}
        signature = _header_get(headers, "X-Hub-Signature-256")
        delivery_id = _header_get(headers, "X-GitHub-Delivery")
        res = await self.handle_webhook(
            event_type,
            raw_body,
            signature=signature,
            delivery_id=delivery_id,
        )
        status_code = (
            401
            if res.get("code") == "INVALID_SIGNATURE"
            else (400 if res.get("status") == "error" else 200)
        )
        return status_code, res

    async def handle_webhook(
        self,
        event_type: str,
        raw_body: bytes | Mapping[str, Any],
        *,
        signature: str | None = None,
        delivery_id: str | None = None,
    ) -> dict[str, Any]:
        """Validate, deduplicate, and dispatch a GitHub webhook payload."""
        if isinstance(raw_body, Mapping):
            body_bytes = json.dumps(raw_body, separators=(",", ":")).encode("utf-8")
            payload: dict[str, Any] | None = dict(raw_body)
        else:
            body_bytes = raw_body
            payload = None

        if not self.verify_signature(body_bytes, signature):
            return {
                "status": "error",
                "code": "INVALID_SIGNATURE",
                "reason": "invalid or missing GitHub webhook signature",
            }

        if payload is None:
            try:
                loaded = json.loads(body_bytes.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                return {"status": "error", "reason": f"invalid JSON payload: {exc}"}
            if not isinstance(loaded, Mapping):
                return {"status": "error", "reason": "JSON payload must be an object"}
            payload = dict(loaded)

        if event_type not in self._events:
            return {
                "status": "ignored",
                "reason": f"event '{event_type}' is not configured",
            }

        if delivery_id and delivery_id in self._seen_deliveries:
            return {"status": "duplicate", "delivery_id": delivery_id}
        if delivery_id:
            self._seen_deliveries.append(delivery_id)

        objective, prompt = _format_event_summary(event_type, payload)
        session_id = f"gh-{event_type}-{delivery_id or uuid.uuid4().hex[:12]}"
        record: dict[str, Any] = {
            "status": "dispatched",
            "event": event_type,
            "delivery_id": delivery_id,
            "session_id": session_id,
            "objective": objective,
            "prompt": prompt,
            "payload": payload,
        }

        if self._on_dispatch is not None:
            hook_out = self._on_dispatch(record)
            if asyncio.iscoroutine(hook_out):
                hook_out = await hook_out
            record["dispatch_result"] = hook_out
        else:
            record["dispatch_result"] = await self._dispatch_session(
                session_id=session_id,
                event_type=event_type,
                objective=objective,
                prompt=prompt,
            )

        self._deliveries.append(
            {
                "event": event_type,
                "delivery_id": delivery_id,
                "session_id": session_id,
                "objective": objective,
            }
        )
        return record

    async def _dispatch_session(
        self,
        *,
        session_id: str,
        event_type: str,
        objective: str,
        prompt: str,
    ) -> dict[str, Any]:
        agent_loop = self.ctx.get("agentLoop", None, strict=False)
        agent: Any = None
        if agent_loop is not None:
            agent = await agent_loop.create(
                session_id,
                meta={"source": "webhook-github", "event": event_type},
            )
        goal_dict: dict[str, Any] | None = None
        goals = self.ctx.get("goals", None, strict=False)
        if agent is not None and self._create_goal and goals is not None:
            view = goals.create(agent, objective)
            goal_dict = {
                "id": view.id,
                "revision": view.revision,
                "phase": view.phase,
                "objective": view.objective,
            }
        prompted = False
        if (
            agent is not None
            and self._auto_prompt
            and callable(getattr(agent, "prompt", None))
        ):
            await agent.prompt(prompt)
            prompted = True
        return {
            "session_created": agent is not None,
            "goal": goal_dict,
            "prompted": prompted,
        }

    async def start_server(
        self, host: str = "127.0.0.1", port: int = 0
    ) -> tuple[str, int]:
        """Start an asyncio HTTP listener for incoming GitHub webhooks."""
        if self._server is not None:
            raise RuntimeError("webhook-github server is already running")
        server = await asyncio.start_server(self._serve_client, host, port)
        self._server = server
        sock = server.sockets[0].getsockname()
        return str(sock[0]), int(sock[1])

    async def stop_server(self) -> None:
        """Stop the running HTTP listener if active."""
        if self._server is not None:
            server = self._server
            self._server = None
            server.close()
            await server.wait_closed()

    async def _serve_client(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        try:
            header_blob = await reader.readuntil(b"\r\n\r\n")
        except (asyncio.IncompleteReadError, asyncio.LimitOverrunError):
            writer.close()
            with contextlib.suppress(OSError):
                await writer.wait_closed()
            return
        lines = header_blob[:-4].decode("latin-1").split("\r\n")
        headers: dict[str, str] = {}
        for line in lines[1:]:
            if ":" in line:
                name, val = line.split(":", 1)
                headers[name.strip()] = val.strip()
        length = int(_header_get(headers, "Content-Length") or "0")
        body = await reader.readexactly(length) if length > 0 else b""
        code, payload = await self.handle_request(headers, body)
        encoded = json.dumps(payload).encode("utf-8")
        reason = (
            "OK" if code == 200 else ("Unauthorized" if code == 401 else "Bad Request")
        )
        response = (
            f"HTTP/1.1 {code} {reason}\r\n"
            f"Content-Type: application/json\r\n"
            f"Content-Length: {len(encoded)}\r\n"
            f"Connection: close\r\n\r\n"
        ).encode("ascii") + encoded
        writer.write(response)
        await writer.drain()
        writer.close()
        with contextlib.suppress(OSError):
            await writer.wait_closed()


def apply(
    ctx: Context,
    config: Mapping[str, Any] | None = None,
    **kwargs: Any,
) -> None:
    """Mount ``ctx.webhookGithub`` on *ctx*."""
    cfg = {**(config or {}), **kwargs}
    ctx.use(
        WebhookGithubService,
        cfg,
        on_dispatch=cfg.get("on_dispatch"),
    )


apply.inject = []  # type: ignore[attr-defined]

__all__ = ["DEFAULT_EVENTS", "WebhookGithubService", "apply"]
