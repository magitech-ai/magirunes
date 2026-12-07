"""Unit and integration tests for ``experimental/webhook_github``."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from animas import Context
from magimoire import create_harness

from magirunes.experimental.webhook_github import (
    DEFAULT_EVENTS,
    WebhookGithubService,
    apply,
)
from magirunes.experimental.webhook_github.service import _format_event_summary


def _sign(secret: str, body: bytes) -> str:
    return (
        "sha256=" + hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    )


@pytest.mark.asyncio
async def test_webhook_github_signature_fail_closed_and_requests() -> None:
    dispatched: list[dict[str, Any]] = []

    async def _custom_dispatch(record: dict[str, Any]) -> dict[str, Any]:
        dispatched.append(record)
        return {"handled": record["session_id"]}

    ctx = Context()
    apply(
        ctx,
        config={
            "secret": "top-secret",
            "events": ["push", "pull_request", "issues", "issue_comment", "release"],
            "on_dispatch": _custom_dispatch,
        },
    )
    await ctx.flush()
    svc: WebhookGithubService = ctx.webhookGithub

    assert DEFAULT_EVENTS == ("push", "pull_request", "issues", "issue_comment")
    st = svc.status()
    assert st["has_secret"] is True
    assert st["listening"] is False

    # Missing X-GitHub-Event header -> 400
    code, body = await svc.handle_request({}, b"{}")
    assert code == 400
    assert "missing X-GitHub-Event" in body["reason"]

    # Missing signature MUST FAIL CLOSED when secret is configured!
    raw = json.dumps(
        {
            "repository": {"full_name": "magitech-ai/magimoire"},
            "ref": "refs/heads/main",
            "after": "abc",
            "commits": [{"id": "1"}],
        }
    ).encode("utf-8")
    code, body = await svc.handle_request({"x-github-event": "push"}, raw)
    assert code == 401
    assert body["code"] == "INVALID_SIGNATURE"

    # Bad signature -> 401
    code, body = await svc.handle_request(
        {"X-GitHub-Event": "push", "X-Hub-Signature-256": "sha256=deadbeef"}, raw
    )
    assert code == 401

    # Valid signature + delivery dedup
    headers = {
        "X-GitHub-Event": "push",
        "X-Hub-Signature-256": _sign("top-secret", raw),
        "X-GitHub-Delivery": "deliv-1",
    }
    code, body = await svc.handle_request(headers, raw)
    assert code == 200
    assert body["status"] == "dispatched"
    assert body["dispatch_result"]["handled"] == "gh-push-deliv-1"
    assert len(svc.list_deliveries()) == 1

    code2, body2 = await svc.handle_request(headers, raw)
    assert code2 == 200
    assert body2["status"] == "duplicate"

    # Mapping payload + invalid signature rejected, valid Mapping accepted
    bad_map = await svc.handle_webhook("push", {"repository": {"full_name": "a/b"}})
    assert bad_map["code"] == "INVALID_SIGNATURE"

    pr_payload = {
        "action": "opened",
        "repository": {"full_name": "magitech-ai/magirunes"},
        "pull_request": {"number": 9, "title": "Feat", "html_url": "https://x"},
    }
    pr_bytes = json.dumps(pr_payload, separators=(",", ":")).encode("utf-8")
    ok_pr = await svc.handle_webhook(
        "pull_request",
        pr_payload,
        signature=_sign("top-secret", pr_bytes),
    )
    assert ok_pr["status"] == "dispatched"
    assert "PR #9" in ok_pr["objective"]

    # Invalid JSON / non-object JSON rejected
    bad_json = b"not-json"
    code_j, body_j = await svc.handle_request(
        {
            "X-GitHub-Event": "push",
            "X-Hub-Signature-256": _sign("top-secret", bad_json),
        },
        bad_json,
    )
    assert code_j == 400
    assert "invalid JSON" in body_j["reason"]

    arr_json = b"[1, 2]"
    code_a, body_a = await svc.handle_request(
        {
            "X-GitHub-Event": "push",
            "X-Hub-Signature-256": _sign("top-secret", arr_json),
        },
        arr_json,
    )
    assert code_a == 400
    assert "must be an object" in body_a["reason"]

    await ctx.fiber.dispose()


@pytest.mark.asyncio
async def test_webhook_github_standalone_harness_goal_and_http_server(
    tmp_path: Path,
) -> None:
    ctx = create_harness(storage_dir=str(tmp_path / "harness"))
    await ctx.flush()
    apply(ctx, config={"auto_prompt": True, "create_goal": True})
    await ctx.flush()
    svc: WebhookGithubService = ctx.webhookGithub

    prompted_text: list[str] = []
    orig_create = ctx.agentLoop.create

    async def _wrapped_create(session_id: str, **kwargs: Any) -> Any:
        agent = await orig_create(session_id, **kwargs)

        async def _fake_prompt(text: str) -> None:
            prompted_text.append(text)

        agent.prompt = _fake_prompt  # type: ignore[method-assign]
        return agent

    ctx.agentLoop.create = _wrapped_create  # type: ignore[method-assign]

    host, port = await svc.start_server("127.0.0.1", 0)
    assert svc.status()["listening"] is True
    with pytest.raises(RuntimeError, match="already running"):
        await svc.start_server(host, port)

    payload = json.dumps(
        {
            "action": "created",
            "repository": {"full_name": "magitech-ai/agents-home"},
            "issue": {"number": 195, "title": "Roadmap"},
            "comment": {"body": "Please check CI"},
        }
    ).encode("utf-8")

    reader, writer = await asyncio.open_connection(host, port)
    req = (
        f"POST /webhook/github HTTP/1.1\r\n"
        f"Host: {host}:{port}\r\n"
        f"X-GitHub-Event: issue_comment\r\n"
        f"X-GitHub-Delivery: deliv-http-1\r\n"
        f"Content-Length: {len(payload)}\r\n"
        f"Connection: close\r\n\r\n"
    ).encode("ascii") + payload
    writer.write(req)
    await writer.drain()
    resp_bytes = await reader.read()
    writer.close()
    await writer.wait_closed()

    resp_text = resp_bytes.decode("utf-8")
    assert resp_text.startswith("HTTP/1.1 200 OK")
    parsed_resp = json.loads(resp_text.split("\r\n\r\n", 1)[1])
    assert parsed_resp["status"] == "dispatched"
    assert parsed_resp["dispatch_result"]["session_created"] is True
    assert parsed_resp["dispatch_result"]["goal"]["phase"] == "active"
    assert parsed_resp["dispatch_result"]["prompted"] is True
    assert "Roadmap" in prompted_text[0]

    # Incomplete client request is handled cleanly by _serve_client
    r2, w2 = await asyncio.open_connection(host, port)
    w2.close()
    await w2.wait_closed()
    await r2.read()

    await svc.stop_server()
    await svc.stop_server()  # second stop when None is no-op
    assert svc.status()["listening"] is False

    # Dispose cleans up running server too
    await svc.start_server("127.0.0.1", 0)
    await ctx.fiber.dispose()


@pytest.mark.asyncio
async def test_webhook_github_ignored_events_and_formatting_edges() -> None:
    ctx = Context()
    called: list[str] = []
    svc = WebhookGithubService(
        ctx,
        {"events": ["push", "custom_event"]},
        on_dispatch=lambda rec: called.append(rec["event"]),
    )
    ignored = await svc.handle_webhook("fork", b"{}")
    assert ignored["status"] == "ignored"

    custom = await svc.handle_webhook(
        "custom_event",
        b'{"repository": {"full_name": "org/app"}}',
    )
    assert custom["status"] == "dispatched"
    assert called == ["custom_event"]
    obj, prm = _format_event_summary("release", {})
    assert "release" in obj and prm == obj

    # Server header parsing ignores malformed header lines and non-200 HTTP responses
    host, port = await svc.start_server("127.0.0.1", 0)
    r3, w3 = await asyncio.open_connection(host, port)
    w3.write(b"POST / HTTP/1.1\r\nMalformedHeaderLine\r\nContent-Length: 0\r\n\r\n")
    await w3.drain()
    bad_resp = (await r3.read()).decode("utf-8")
    assert bad_resp.startswith("HTTP/1.1 400 Bad Request")
    w3.close()
    await w3.wait_closed()
    await svc.stop_server()
    await ctx.fiber.dispose()

    # Dispatch fallback with no agentLoop mounted returns session_created False
    bare = Context()
    apply(bare, config={"on_dispatch": "not-callable"})
    await bare.flush()
    out = await bare.webhookGithub.handle_webhook("push", b'{"commits": []}')
    assert out["dispatch_result"] == {
        "session_created": False,
        "goal": None,
        "prompted": False,
    }
    assert isinstance(SimpleNamespace(), object)
    await bare.fiber.dispose()
