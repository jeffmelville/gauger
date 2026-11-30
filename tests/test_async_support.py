"""Async-specific tests: event-loop offloading, cancellation, and lifecycle."""

from __future__ import annotations

import asyncio
import time
from types import SimpleNamespace

import pytest
import respx

from gauger import GremlinClient, TokenStore
from tests.conftest import CONSUMER, sign_in_payload


async def test_keyring_access_does_not_block_event_loop(monkeypatch):
    store = TokenStore(use_keyring=False)

    def slow_get(username=None):
        time.sleep(0.05)
        return "tok-from-store"

    monkeypatch.setattr(store, "get", slow_get)
    beats = 0
    stop = asyncio.Event()

    async def heartbeat():
        nonlocal beats
        while not stop.is_set():
            beats += 1
            await asyncio.sleep(0.001)

    task = asyncio.create_task(heartbeat())
    try:
        assert await store.aget() == "tok-from-store"
    finally:
        stop.set()
        await task

    assert beats > 0


@respx.mock
async def test_monitor_poll_cancellation_stops_further_requests(client, monkeypatch):
    respx.post(f"{CONSUMER}/consumer/signIn").respond(json=sign_in_payload())
    route = respx.post(f"{CONSUMER}/tms/validate").respond(
        json={"canContinue": False, "canRetry": True, "retryMessage": "check again"}
    )
    await client.sign_in("alice", "pw")

    entered_sleep = asyncio.Event()
    real_sleep = asyncio.sleep

    async def fake_sleep(delay):
        entered_sleep.set()
        await real_sleep(60)

    import gauger.api.provisioning as provisioning

    monkeypatch.setattr(provisioning, "asyncio", SimpleNamespace(sleep=fake_sleep))
    task = asyncio.create_task(
        client.wait_for_monitor("00012345", 1, attempts=10, delay=5)
    )
    await entered_sleep.wait()
    task.cancel()

    with pytest.raises(asyncio.CancelledError):
        await task
    assert route.call_count == 1


async def test_async_context_manager_closes_both_clients():
    client = GremlinClient(use_keyring=False)
    consumer, catalogs = client._consumer, client._catalogs

    async with client as entered:
        assert entered is client
        assert not consumer.is_closed and not catalogs.is_closed

    assert consumer.is_closed and catalogs.is_closed
