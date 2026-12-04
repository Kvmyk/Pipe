import asyncio
import json
import re
import time
from unittest.mock import AsyncMock

import pytest

from backend import server, tokens
from backend.config import settings
from backend.core import feed, memory, reminders, sessions_store, watch, webpublic
from backend.core.agent import VPSAgent
from backend.tests.fakes import FakeClient, completion
from clients.webui import server as web


async def send_json(writer, payload):
    writer.write(json.dumps(payload).encode() + b"\n")
    await writer.drain()


async def read_json(reader):
    return json.loads(await asyncio.wait_for(reader.readline(), 3))


async def request(reader, writer, payload):
    await send_json(writer, payload)
    frames = []
    while True:
        frame = await read_json(reader)
        frames.append(frame)
        if frame.get("done"):
            return frames


async def listen(handler):
    return await asyncio.start_server(handler, "127.0.0.1", 0)


async def connect(listener):
    return await asyncio.open_connection("127.0.0.1", listener.sockets[0].getsockname()[1])


async def close(writer):
    writer.close()
    await writer.wait_closed()


@pytest.mark.asyncio
async def test_confirm_frame_and_single_use_nonce(monkeypatch):
    agent = VPSAgent(client=FakeClient([
        completion("[POTWIERDZ] Komenda wymaga potwierdzenia."),
        completion(tool_calls=[("c1", "execute_command", {"command": "mkdir test-a"})]),
        completion(tool_calls=[("c2", "execute_command", {"command": "mkdir test-b"})]),
        completion("OK"),
    ]))
    execute = AsyncMock(return_value=("ok", "", 0))
    monkeypatch.setattr("backend.core.executor.execute", execute)
    monkeypatch.setattr(server, "get_agent", lambda: agent)
    monkeypatch.setattr(settings, "AGENT_TOKEN", "test-token")
    async with await listen(server.handle_client) as listener:
        reader, writer = await connect(listener)
        payload = {"token": "test-token", "session_id": "confirmation"}
        try:
            frames = await request(reader, writer, {**payload, "message": "a"})
            assert all(f["status"] != "confirm" and "confirm_id" not in f for f in frames)
            ids = []
            for message in ("b", "c"):
                frames = await request(reader, writer, {**payload, "message": message})
                ids.append(next(f["confirm_id"] for f in frames if f["status"] == "confirm"))
            assert all(re.fullmatch(r"[a-f0-9]{16}", nonce) for nonce in ids)
            assert ids[0] != ids[1]
            execute.reset_mock()
            for invalid in ({"confirm": True}, {"confirm": True, "confirm_id": ids[0]},
                            {"confirm": False, "confirm_id": ids[0]}, {"confirm": "false", "confirm_id": ids[1]}):
                frames = await request(reader, writer, {**payload, **invalid})
                assert frames[0]["status"] == "error"
            execute.assert_not_awaited()
            frames = await request(reader, writer, {**payload, "confirm": True, "confirm_id": ids[1]})
            assert not any(f["status"] == "error" for f in frames)
            assert [call.args[0] for call in execute.await_args_list if call.args[0].startswith("mkdir")] == ["mkdir test-b"]
            frames = await request(reader, writer, {**payload, "confirm": True, "confirm_id": ids[1]})
            assert frames[0]["status"] == "error"
        finally:
            await close(writer)


@pytest.mark.asyncio
async def test_investigation_and_fix_disable_autonomy_until_human_message(monkeypatch):
    monkeypatch.setattr(settings, "AUTONOMY", True)
    execute = AsyncMock(return_value=("", "", 0))
    monkeypatch.setattr("backend.core.executor.execute", execute)
    agent = VPSAgent(client=FakeClient([
        completion(tool_calls=[("c1", "execute_command", {"command": "mkdir /srv/test-dir"})]),
        completion(tool_calls=[("c2", "execute_command", {"command": "mkdir /srv/test-dir"})]),
        completion("unrelated generated turn"),
        completion("human turn"),
    ]))
    watcher = watch.Watcher(agent)
    monkeypatch.setattr(watcher, "find_alert", lambda _: {"title": "alert", "detail": "detail"})
    monkeypatch.setattr(server, "get_watcher", lambda: watcher)
    monkeypatch.setattr(server, "_recent_changes_context", AsyncMock(return_value=""))
    frames = []
    monkeypatch.setattr(server, "_send", AsyncMock(side_effect=lambda _, frame: frames.append(frame)))
    args = (None, agent)
    await server._handle_command(*args, {"command": "investigate", "id": "test"}, "s", "cli", "admin", "admin")
    assert any(frame["status"] == "confirm" for frame in frames)
    assert sessions_store.load("s", 1).web_tainted
    item = feed.add({"type": "investigation", "title": "alert", "report": "report", "fix_message": "fix"})
    frames.clear()
    await server._feed_act(*args, {"id": item.id, "action": 0}, "s", "cli", "admin", "admin")
    assert any(frame["status"] == "confirm" for frame in frames)
    assert not any(call.args[0].startswith("mkdir") for call in execute.await_args_list)
    session = agent._sessions["s"]
    _ = [e async for e in agent.chat("s", "backend", generated=True)]
    assert session.web_tainted and not session.auto_now
    _ = [e async for e in agent.chat("s", "human")]
    assert not session.web_tainted and session.auto_now


@pytest.mark.asyncio
async def test_viewer_identity_and_global_actions(monkeypatch):
    agent = VPSAgent(client=FakeClient([completion("OK")]))
    monkeypatch.setattr(server, "get_agent", lambda: agent)
    monkeypatch.setattr(settings, "AGENT_TOKEN", "admin-token")
    monkeypatch.setattr(settings, "AGENT_VIEWER_TOKEN", "viewer-token")
    memory.write_vibe("cli:admin", "admin profile")
    reminder = reminders.add(time.time(), "admin reminder", to="cli:admin")
    reminders.mark_fired(reminder.id)
    item = feed.add({"type": "insight", "title": "disk warning"})
    login = feed.add({"type": "login", "id": "login-id", "title": "device asks", "text": "pairing code"})
    async with await listen(server.handle_client) as listener:
        reader, writer = await connect(listener)
        payload = {"token": "viewer-token", "session_id": "viewer", "interface": "cli:admin"}
        try:
            await request(reader, writer, {**payload, "message": "hello"})
            session = agent._sessions["viewer"]
            assert session.interface == server.bound_interface("cli:admin", "viewer") != "cli:admin"
            assert session.interface.startswith("cli:admin@viewer-") and "admin profile" not in session.system_prompt
            [frame] = await request(reader, writer, {**payload, "command": "vibe", "args": "reset"})
            assert frame["status"] == "error" and "admin profile" in memory.read_vibe("cli:admin")
            [frame] = await request(reader, writer, {**payload, "command": "reminders", "claim": True})
            assert frame["data"]["reminders"] == frame["data"]["claimed"] == []
            assert reminders.get(reminder.id) is not None
            [frame] = await request(reader, writer, {**payload, "command": "feed", "args": "seen"})
            assert [entry["id"] for entry in frame["data"]["items"]] == [item.id]
            assert feed.get(login.id) is not None
            for index in range(len(item.actions)):
                [frame] = await request(reader, writer, {**payload, "command": "feed_act", "id": item.id, "action": index})
                assert frame["status"] == "error"
            assert not feed.get(item.id).done and not feed.snoozed(item.key or item.id)
        finally:
            await close(writer)


@pytest.mark.asyncio
async def test_viewer_subscription_filters_history_and_live_events_and_stops_on_revoke(monkeypatch):
    watcher = watch.Watcher()
    monkeypatch.setattr(server, "get_watcher", lambda: watcher)
    monkeypatch.setattr(server, "get_agent", lambda: VPSAgent(client=FakeClient([])))
    monkeypatch.setattr(settings, "AGENT_TOKEN", "admin-token")
    monkeypatch.setattr(server, "SUBSCRIPTION_CHECK", 0.02)
    token = tokens.add("subscription", "viewer")
    for kind in ("approval", "login", "reminder", "notice"):
        watcher.notifier.publish({"type": kind, "to": "cli:admin", "title": "history"})
    async with await listen(server.handle_client) as listener:
        reader, writer = await connect(listener)
        try:
            await send_json(writer, {"command": "subscribe", "token": token, "since": 0, "interface": "cli:admin"})
            assert (await read_json(reader))["event"]["type"] == "subscribed"
            assert (await read_json(reader))["event"]["type"] == "notice"
            watcher.notifier.publish({"type": "approval"})
            watcher.notifier.publish({"type": "notice", "title": "live"})
            assert (await read_json(reader))["event"]["title"] == "live"
            tokens.revoke("subscription")
            watcher.notifier.publish({"type": "notice", "title": "after revoke"})
            assert await asyncio.wait_for(reader.read(), 3) == b""
            assert watcher.notifier.subscribers == 0
        finally:
            await close(writer)


@pytest.mark.asyncio
async def test_viewer_claims_only_own_reminders_and_telegram_routing(monkeypatch):
    from clients.telegram import tg_format

    monkeypatch.setattr(server, "get_agent", lambda: VPSAgent(client=FakeClient([])))
    monkeypatch.setattr(settings, "AGENT_TOKEN", "admin-token")
    monkeypatch.setattr(settings, "AGENT_VIEWER_TOKEN", "viewer-token")
    mine = server.bound_interface("telegram:42", "viewer")
    own = reminders.add(time.time(), "viewer reminder", to=mine)
    other = reminders.add(time.time(), "admin reminder", to="telegram:42")
    for item in (own, other):
        reminders.mark_fired(item.id)
    async with await listen(server.handle_client) as listener:
        reader, writer = await connect(listener)
        try:
            [frame] = await request(reader, writer, {"token": "viewer-token", "session_id": "v", "interface": "telegram:42",
                                                     "command": "reminders", "claim": True})
            assert [r["id"] for r in frame["data"]["claimed"]] == [own.id]
            assert reminders.get(own.id) is None and reminders.get(other.id) is not None
        finally:
            await close(writer)
    # bot dostarcza przypomnienie viewera temu samemu uzytkownikowi Telegrama
    assert tg_format.reminder_recipients({"to": mine}, {1}, {42}) == [42]


@pytest.mark.asyncio
async def test_backend_connection_cap_and_initial_deadline(monkeypatch):
    monkeypatch.setattr(server, "MAX_GUESTS", 1)
    monkeypatch.setattr(server, "FIRST_REQUEST_TIMEOUT", 0.1)
    monkeypatch.setattr(server, "get_agent", lambda: VPSAgent(client=FakeClient([])))
    async with await listen(server.handle_client) as listener:
        reader, writer = await connect(listener)
        extra, extra_writer = await connect(listener)
        try:
            assert await asyncio.wait_for(extra.read(), 2) == b""          # drugi gosc bez tokenu: od razu zamkniety
            assert await asyncio.wait_for(reader.read(), 2) == b""         # gosc bez zadania: zamkniety po terminie
        finally:
            await close(extra_writer)
            await close(writer)
        # po uwierzytelnieniu polaczenie moze byc bezczynne dluzej niz termin pierwszego zadania i zwalnia miejsce goscia
        reader, writer = await connect(listener)
        try:
            [frame] = await request(reader, writer, {"command": "routines", "session_id": "s"})
            assert frame["done"]
            await asyncio.sleep(0.3)
            other, other_writer = await connect(listener)
            [frame] = await request(other, other_writer, {"command": "routines", "session_id": "s2"})
            assert frame["done"]
            await close(other_writer)
            [frame] = await request(reader, writer, {"command": "routines", "session_id": "s"})
            assert frame["done"]
        finally:
            await close(writer)


async def http_headers(writer, method, target, headers):
    lines = [f"{method} {target} HTTP/1.1", *(f"{name}: {value}" for name, value in headers.items())]
    writer.write(("\r\n".join(lines) + "\r\n\r\n").encode())
    await writer.drain()


@pytest.mark.asyncio
async def test_http_checks_access_and_guest_size_before_reading_body():
    access = webpublic._Access(webpublic.State(host="pipe.test", port=443), None)
    bridge = web.WebBridge(None, 0, "", public=access)
    async with await listen(bridge.handle) as listener:
        for path, status in (("/api/request", b"401"), ("/api/pair/start", b"413")):
            reader, writer = await connect(listener)
            try:
                await http_headers(writer, "POST", path,
                                   {"Host": "pipe.test", "Content-Length": str(web.MAX_GUEST_BODY + 1)})
                assert (await asyncio.wait_for(reader.readline(), 2)).split()[1] == status
            finally:
                await close(writer)
    for config in (webpublic.caddyfile("pipe.test", 443), webpublic.mikrus_caddyfile("pipe.test", 7443)):
        assert f"max_size {web.MAX_BODY}" in config
    assert bridge._backend_request({"confirm": True, "confirm_id": "0123456789abcdef"})["confirm_id"] == "0123456789abcdef"


@pytest.mark.asyncio
@pytest.mark.parametrize("endpoint", ["events", "poll"])
async def test_web_subscription_stops_after_device_revoked(monkeypatch, endpoint):
    monkeypatch.setattr(web, "SUBSCRIPTION_CHECK", 0.1)
    connected = asyncio.Event()
    publish = asyncio.Event()
    disconnected = asyncio.Event()

    async def backend(reader, writer):
        await reader.readline()
        connected.set()
        try:
            await publish.wait()
            await send_json(writer, {"event": {"type": "notice", "text": "after revoke"}})
            await reader.read()
        finally:
            disconnected.set()
            await close(writer)

    token = tokens.add("web-test", "viewer", extra={"expires": int(time.time()) + 600})
    access = webpublic._Access(webpublic.State(host="pipe.test", port=443), None)
    async with await listen(backend) as source:
        bridge = web.WebBridge("127.0.0.1", source.sockets[0].getsockname()[1], "", public=access)
        async with await listen(bridge.handle) as listener:
            reader, writer = await connect(listener)
            try:
                await http_headers(writer, "GET", "/api/" + endpoint,
                                   {"Host": "pipe.test", "Cookie": f"pipe_device={token}"})
                await asyncio.wait_for(connected.wait(), 2)
                tokens.revoke("web-test")
                publish.set()
                response = await asyncio.wait_for(reader.read(), 3)
                assert b"after revoke" not in response
                assert b"revoked" in response
                if endpoint == "poll":
                    assert response.startswith(b"HTTP/1.1 401")
                await asyncio.wait_for(disconnected.wait(), 2)
            finally:
                await close(writer)
