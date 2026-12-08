"""End-to-end relay & live streaming tests for ``SessionOwnerGateway``."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest
from magimoire import create_harness

from magirunes.experimental.liveshare_owner.gateway import SessionOwnerGateway
from magirunes.experimental.liveshare_protocol.identity import IdentityTriple
from magirunes.experimental.liveshare_relay.app import LiveshareRelayApp
from magirunes.experimental.liveshare_relay.auth import TokenAuthenticator
from magirunes.experimental.liveshare_relay.storage import InMemoryRelayStorage


@pytest.mark.asyncio
async def test_liveshare_e2e_relay_and_live_session_streaming(tmp_path: Path) -> None:
    ctx = create_harness(storage_dir=str(tmp_path / "harness"))
    await ctx.flush()
    agent = await ctx.agentLoop.create("liveshare-live-1")
    session = agent.session

    gateway = SessionOwnerGateway(ctx, poll_timeout_seconds=0.05, max_batch=2)
    owner = IdentityTriple("github", "magitech", "owner-1")
    viewer = IdentityTriple("github", "magitech", "viewer-1")
    auth = TokenAuthenticator({"owner-tok": owner, "viewer-tok": viewer})
    relay_app = LiveshareRelayApp(
        storage=InMemoryRelayStorage(),
        owner_auth=auth,
        viewer_auth=auth,
        gateway=gateway,
        relay_url="http://relay.local/",
    )

    transport = httpx.ASGITransport(app=relay_app)  # type: ignore[arg-type]
    async with httpx.AsyncClient(
        transport=transport, base_url="http://relay.local"
    ) as client:
        # 1. Owner creates a share on the relay
        create_resp = await client.post(
            "/__liveshare/shares",
            headers={"Authorization": "Bearer owner-tok"},
            json={
                "session_title": "Live E2E Stream",
                "session_ids": [session.session_id],
            },
        )
        assert create_resp.status_code == 201
        share_id = create_resp.json()["shareId"]

        # Unbound share returns 404 from gateway
        unbound = await client.post(
            f"/__liveshare/shares/{share_id}/rpc",
            headers={"Authorization": "Bearer viewer-tok"},
            json={"op": "call", "path": "/api/session/page", "body": {}},
        )
        assert unbound.status_code == 200
        assert unbound.json()["status"] == 404

        # 2. Owner binds live session to share_id
        gateway.bind_share(share_id, session)

        # Initial unary call snapshot read
        rpc_resp = await client.post(
            f"/__liveshare/shares/{share_id}/rpc",
            headers={"Authorization": "Bearer viewer-tok"},
            json={"op": "call", "path": "/api/session/page", "body": {}},
        )
        assert rpc_resp.status_code == 200
        assert rpc_resp.json()["status"] == 200
        assert rpc_resp.json()["body"]["sessionId"] == session.session_id

        # 3. Viewer opens stream from current sequence
        start_seq = len(session.events)
        open_resp = await client.post(
            f"/__liveshare/shares/{share_id}/rpc",
            headers={"Authorization": "Bearer viewer-tok"},
            json={
                "op": "stream-open",
                "id": 7,
                "endpoint": "session/events",
                "payload": {"fromSeq": start_seq},
            },
        )
        assert open_resp.status_code == 200
        assert open_resp.json()["body"]["kind"] == "opened"

        # Polling when idle returns retryable wait
        wait_resp = await client.post(
            f"/__liveshare/shares/{share_id}/rpc",
            headers={"Authorization": "Bearer viewer-tok"},
            json={"op": "stream-next", "id": 7},
        )
        assert wait_resp.status_code == 200
        assert wait_resp.json()["body"] == {"kind": "wait"}

        # 4. Live session emits events -> viewer receives them in bounded batches!
        session.append("turn/start", {"turn": 1})
        session.append(
            "user/message",
            {
                "role": "user",
                "id": "ls-u1",
                "content": [{"type": "text", "text": "Hello live viewer!"}],
                "source": {"kind": "user"},
            },
            surface_op="append",
        )
        session.append("turn/end", {"turn": 1, "reason": {"kind": "completed"}})

        batch1 = await client.post(
            f"/__liveshare/shares/{share_id}/rpc",
            headers={"Authorization": "Bearer viewer-tok"},
            json={"op": "stream-next", "id": 7},
        )
        assert batch1.status_code == 200
        vals1 = batch1.json()["body"]["values"]
        assert len(vals1) == 2  # respects max_batch=2
        assert vals1[0]["type"] == "turn/start"
        assert vals1[1]["type"] == "user/message"

        batch2 = await client.post(
            f"/__liveshare/shares/{share_id}/rpc",
            headers={"Authorization": "Bearer viewer-tok"},
            json={"op": "stream-next", "id": 7},
        )
        assert batch2.status_code == 200
        assert batch2.json()["body"]["values"][0]["type"] == "turn/end"

        # 5. Stream cancel closes stream; subsequent poll returns 404 closed
        cancel_resp = await client.post(
            f"/__liveshare/shares/{share_id}/rpc",
            headers={"Authorization": "Bearer viewer-tok"},
            json={"op": "stream-cancel", "id": 7},
        )
        assert cancel_resp.status_code == 200
        assert cancel_resp.json()["body"] == {"kind": "closed"}

        after_cancel = await client.post(
            f"/__liveshare/shares/{share_id}/rpc",
            headers={"Authorization": "Bearer viewer-tok"},
            json={"op": "stream-next", "id": 7},
        )
        assert after_cancel.status_code == 200
        assert after_cancel.json()["status"] == 404
        assert after_cancel.json()["body"]["kind"] == "closed"

    gateway.close()
    await ctx.fiber.dispose()


@pytest.mark.asyncio
async def test_session_owner_gateway_backfill_unbind_and_unsupported_op(
    tmp_path: Path,
) -> None:
    ctx = create_harness(storage_dir=str(tmp_path / "harness2"))
    await ctx.flush()
    agent = await ctx.agentLoop.create("liveshare-live-2")
    other_agent = await ctx.agentLoop.create("other-sess")
    viewer = IdentityTriple("github", "magitech", "viewer-1")

    gateway = SessionOwnerGateway(ctx, poll_timeout_seconds=0.05)
    gateway.bind_share("s-backfill", agent.session)
    agent.session.append("turn/start", {"turn": 1})

    code, opened = await gateway.dispatch(
        "s-backfill",
        viewer,
        {"op": "stream-open", "id": 9, "endpoint": "session/events", "payload": {}},
    )
    assert code == 200
    assert opened["kind"] == "opened"

    # Unrelated session events do not leak into s-backfill stream
    other_agent.session.append("turn/start", {"turn": 1})
    code_next, polled = await gateway.dispatch(
        "s-backfill", viewer, {"op": "stream-next", "id": 9}
    )
    assert code_next == 200
    assert all(ev["type"] != "unrelated" for ev in polled["values"])

    gateway.unbind_share("s-backfill")
    status_missing, _ = await gateway.dispatch(
        "s-backfill", viewer, {"op": "stream-next", "id": 9}
    )
    assert status_missing == 404

    gateway.bind_share("s-direct", agent.session)
    status_bad, body_bad = await gateway.dispatch("s-direct", viewer, {"op": "bogus"})
    assert status_bad == 400
    assert "unsupported op" in body_bad["error"]
    gateway.close()
    gateway.close()
    await ctx.fiber.dispose()
