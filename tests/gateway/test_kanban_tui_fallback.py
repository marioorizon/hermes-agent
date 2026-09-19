"""Fallback delivery for root Kanban tasks stranded on a dead TUI session."""

import asyncio
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

from gateway.config import Platform
from gateway.run import GatewayRunner
from hermes_cli import kanban_db as kb


class RecordingAdapter:
    def __init__(self):
        self.sent = []

    async def send(self, chat_id, text, metadata=None):
        self.sent.append((chat_id, text, metadata or {}))


def _runner(adapter, home):
    runner: Any = GatewayRunner.__new__(GatewayRunner)
    runner._running = True
    runner.adapters = {Platform.WHATSAPP: adapter}
    runner._kanban_sub_fail_counts = {}
    runner._kanban_dispatcher_lock_handle = object()
    runner.config = SimpleNamespace(
        platforms={Platform.WHATSAPP: object()},
        get_home_channel=lambda platform: home if platform == Platform.WHATSAPP else None,
    )
    return runner


async def _tick(monkeypatch, runner):
    real_sleep = asyncio.sleep

    async def sleep(delay):
        if delay == 5:
            return None
        runner._running = False
        await real_sleep(0)

    monkeypatch.setattr(asyncio, "sleep", sleep)
    await runner._kanban_notifier_watcher(interval=1)


def _root_tui_task():
    conn = kb.connect()
    try:
        tid = kb.create_task(conn, title="TUI root", assignee="worker")
        kb.add_notify_sub(
            conn, task_id=tid, platform="tui", chat_id="dead-tui-session",
            notifier_profile="default",
        )
        assert kb.complete_task(conn, tid, summary="important finding")
        return tid
    finally:
        conn.close()


def test_dead_root_tui_subscription_falls_back_to_profile_home(tmp_path, monkeypatch):
    monkeypatch.setenv("HERMES_KANBAN_DB", str(tmp_path / "board.db"))
    kb.init_db()
    tid = _root_tui_task()
    adapter = RecordingAdapter()
    home = SimpleNamespace(chat_id="home-chat", thread_id="", user_id="owner")

    with patch(
        "hermes_cli.active_sessions.active_session_registry_snapshot", return_value=[]
    ):
        asyncio.run(_tick(monkeypatch, _runner(adapter, home)))

    assert len(adapter.sent) == 1
    assert adapter.sent[0][0] == "home-chat"
    assert tid in adapter.sent[0][1]
    conn = kb.connect()
    try:
        subs = kb.list_notify_subs(conn, tid)
    finally:
        conn.close()
    assert [(s["platform"], s["chat_id"]) for s in subs] == [("whatsapp", "home-chat")]


def test_child_tui_subscription_is_not_moved_to_home(tmp_path, monkeypatch):
    monkeypatch.setenv("HERMES_KANBAN_DB", str(tmp_path / "board.db"))
    kb.init_db()
    conn = kb.connect()
    try:
        parent = kb.create_task(conn, title="root", assignee="worker")
        child = kb.create_task(conn, title="child", assignee="worker", parents=[parent])
        kb.add_notify_sub(
            conn, task_id=child, platform="tui", chat_id="dead-tui-session",
            notifier_profile="default",
        )
        assert kb.complete_task(conn, parent, summary="parent done")
        assert kb.complete_task(conn, child, summary="child done")
    finally:
        conn.close()
    adapter = RecordingAdapter()
    home = SimpleNamespace(chat_id="home-chat", thread_id="", user_id="owner")

    with patch(
        "hermes_cli.active_sessions.active_session_registry_snapshot", return_value=[]
    ):
        asyncio.run(_tick(monkeypatch, _runner(adapter, home)))

    assert adapter.sent == []
    conn = kb.connect()
    try:
        subs = kb.list_notify_subs(conn, child)
    finally:
        conn.close()
    assert [(s["platform"], s["chat_id"]) for s in subs] == [("tui", "dead-tui-session")]


def test_live_tui_subscription_is_not_duplicated_to_home(tmp_path, monkeypatch):
    monkeypatch.setenv("HERMES_KANBAN_DB", str(tmp_path / "board.db"))
    kb.init_db()
    _root_tui_task()
    adapter = RecordingAdapter()
    home = SimpleNamespace(chat_id="home-chat", thread_id="", user_id="owner")

    with patch(
        "hermes_cli.active_sessions.active_session_registry_snapshot",
        return_value=[{"session_id": "dead-tui-session", "surface": "tui"}],
    ):
        asyncio.run(_tick(monkeypatch, _runner(adapter, home)))

    assert adapter.sent == []
    conn = kb.connect()
    try:
        subs = kb.list_notify_subs(conn)
    finally:
        conn.close()
    assert [(s["platform"], s["chat_id"]) for s in subs] == [("tui", "dead-tui-session")]


def test_live_desktop_subscription_is_not_duplicated_to_home(tmp_path, monkeypatch):
    monkeypatch.setenv("HERMES_KANBAN_DB", str(tmp_path / "board.db"))
    kb.init_db()
    _root_tui_task()
    adapter = RecordingAdapter()
    home = SimpleNamespace(chat_id="home-chat", thread_id="", user_id="owner")

    with patch(
        "hermes_cli.active_sessions.active_session_registry_snapshot",
        return_value=[{"session_id": "dead-tui-session", "surface": "desktop"}],
    ):
        asyncio.run(_tick(monkeypatch, _runner(adapter, home)))

    assert adapter.sent == []
    conn = kb.connect()
    try:
        subs = kb.list_notify_subs(conn)
    finally:
        conn.close()
    assert [(s["platform"], s["chat_id"]) for s in subs] == [("tui", "dead-tui-session")]
