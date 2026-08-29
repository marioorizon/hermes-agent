"""Tests for the ad-account write-action duplicate guard in ``create_task``.

Covers the 2026-08-28 incident (t_5ebc35b7): two tasks requesting the same
``enable_ad`` on the same ad_id/account were created ~3 min apart via two
code paths that don't see each other — ``hermes kanban create`` (CLI) and
the ``kanban_create`` tool (used by the CEO agent after a WhatsApp
approval). Both call ``kanban_db.create_task`` directly, so the guard lives
there: a new task whose title+body matches the same
connector+account+action(+ad_id) signature as another still-OPEN task on
the board is refused with ``DuplicateWriteActionError`` naming the
existing task id.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from hermes_cli import kanban_db as kb


@pytest.fixture
def kanban_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    home = tmp_path / ".hermes"
    home.mkdir()
    monkeypatch.setenv("HERMES_HOME", str(home))
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    kb.init_db()
    return home


_BODY = (
    "Execute the windsor_execute_action function with the exact provided "
    "parameters: action='enable_ad', connector='facebook', "
    "account='368216743716964', params={'ad_id': '120249455961460419'}. "
    "Pre-approval confirmed."
)

_BODY_PT = (
    "Acao: windsor_execute_action(enable_ad)\n"
    "Connector: facebook\n"
    "Account: 368216743716964\n"
    'Params: {"ad_id": "120249455961460419"}\n'
)


def test_real_incident_scenario_blocked(kanban_home: Path) -> None:
    """Reproduces the actual 2026-08-28 collision: same ad_id/account
    enable_ad, worded differently by CLI vs CEO-agent, second create refused."""
    with kb.connect_closing() as conn:
        first_id = kb.create_task(conn, title="Reativar Anuncio B", body=_BODY_PT)
        with pytest.raises(kb.DuplicateWriteActionError) as exc_info:
            kb.create_task(
                conn,
                title="Enable Facebook Ad 120249455961460419 via Windsor",
                body=_BODY,
            )
        assert exc_info.value.existing_task_id == first_id


def test_same_signature_different_wording_blocked(kanban_home: Path) -> None:
    with kb.connect_closing() as conn:
        first_id = kb.create_task(
            conn,
            title="enable ad",
            body="connector=facebook account=123 ad_id=999 action=enable_ad",
        )
        with pytest.raises(kb.DuplicateWriteActionError):
            kb.create_task(
                conn,
                title="enable ad again",
                body="connector: facebook, account: 123, ad_id: 999, enable_ad please",
            )
        assert kb.get_task(conn, first_id) is not None


def test_generic_tasks_without_pattern_not_affected(kanban_home: Path) -> None:
    """Two ordinary tasks with no ad-write signature must both create fine —
    no false positives on the normal task-creation flow."""
    with kb.connect_closing() as conn:
        a = kb.create_task(conn, title="Fix login bug", body="Users can't log in")
        b = kb.create_task(conn, title="Fix login bug", body="Users can't log in")
        assert a != b


def test_same_action_different_ad_id_not_blocked(kanban_home: Path) -> None:
    with kb.connect_closing() as conn:
        kb.create_task(
            conn,
            title="enable ad 1",
            body="connector=facebook account=123 ad_id=111 action=enable_ad",
        )
        # Different ad_id -> not a duplicate, must succeed.
        second = kb.create_task(
            conn,
            title="enable ad 2",
            body="connector=facebook account=123 ad_id=222 action=enable_ad",
        )
        assert second


def test_same_action_different_account_not_blocked(kanban_home: Path) -> None:
    with kb.connect_closing() as conn:
        kb.create_task(
            conn,
            title="enable ad",
            body="connector=facebook account=111 ad_id=999 action=enable_ad",
        )
        second = kb.create_task(
            conn,
            title="enable ad",
            body="connector=facebook account=222 ad_id=999 action=enable_ad",
        )
        assert second


def test_duplicate_of_done_task_not_blocked(kanban_home: Path) -> None:
    """A DONE (or archived) task's write action no longer counts as open —
    re-running the same action later must not be permanently blocked."""
    with kb.connect_closing() as conn:
        first_id = kb.create_task(
            conn,
            title="enable ad",
            body="connector=facebook account=123 ad_id=999 action=enable_ad",
        )
        with kb.write_txn(conn):
            conn.execute("UPDATE tasks SET status='done' WHERE id=?", (first_id,))
        second = kb.create_task(
            conn,
            title="enable ad",
            body="connector=facebook account=123 ad_id=999 action=enable_ad",
        )
        assert second
