#!/usr/bin/env python3
"""Regression: OpenClaw background learning progress must never become spoken reminders.

Only the async notification path is changed. User speech turns, legitimate
scheduled notifications, routing and learning history remain unmodified.
"""

import asyncio
import json
import tempfile
from pathlib import Path

import companion_gateway as g


def _message(message_id, seq, text):
    return {
        "role": "assistant",
        "content": [{"type": "text", "text": text}],
        "__openclaw": {"id": message_id, "seq": seq},
    }


async def main():
    with tempfile.TemporaryDirectory(prefix="homeai-learning-status-") as tmp:
        base = Path(tmp)
        original_state = g.NOTIFICATION_STATE_FILE
        original_queue = g.REMINDER_QUEUE_FILE
        original_lock = g.REMINDER_LOCK
        try:
            g.NOTIFICATION_STATE_FILE = base / "state.json"
            g.REMINDER_QUEUE_FILE = base / "queue.json"
            g.REMINDER_LOCK = asyncio.Lock()
            g.NOTIFICATION_SESSION_STATES.clear()
            g.REMINDER_PENDING.clear()
            g.REMINDER_DELIVERED.clear()
            g.REMINDER_DELIVERED_KEYS.clear()

            silent = (
                "💾 Learned: updated memory/profile.md",
                "💾 Learned: created notes from today",
                "Learned: updated /path/to/file",
                "  💾 Learned: updated — nightly self-review",
                "💾️ Learned: unchanged",
            )
            for text in silent:
                assert g._is_internal_learning_status_text(text), text
                assert g._notification_record_from_history_message(
                    "main", _message("status", 1, text)
                ) is None, text
            for text in (
                "你设置的五分钟闹钟到了。",
                "今天晚上的学习计划提醒你已经开始。",
                "明天提醒我看看 Learned: updated 的日志",
                "我刚更新了记忆，但这是普通回复，不以内部状态开头",
            ):
                assert not g._is_internal_learning_status_text(text), text
                assert g._notification_record_from_history_message(
                    "main", _message("notice", 1, text)
                ) is not None, text

            main_key = g._openclaw_voice_session_key(g.OPENCLAW_USER)
            mini_key = g._openclaw_voice_session_key(g.OPENCLAW_MINI_USER)
            baseline = _message("baseline", 1, "启动前的正常历史")
            for key, device, user in (
                (main_key, g.HOMEAI_PRIMARY_DEVICE_ID, g.OPENCLAW_USER),
                (mini_key, g.HOMEAI_MINI_DEVICE_ID, g.OPENCLAW_MINI_USER),
            ):
                await g._reconcile_voice_session_history(
                    {"sessionId": "session", "messages": [baseline]},
                    key, source_device_id=device, source_openclaw_user=user,
                )

            main_rows = [baseline] + [
                _message(f"l{i}", i + 2, text) for i, text in enumerate(silent)
            ] + [_message("r1", 9, "半小时到了，记得休息。")]
            await g._reconcile_voice_session_history(
                {"sessionId": "session", "messages": main_rows}, main_key,
                source_device_id=g.HOMEAI_PRIMARY_DEVICE_ID,
                source_openclaw_user=g.OPENCLAW_USER,
            )
            await g._reconcile_voice_session_history(
                {"sessionId": "session", "messages": [
                    baseline, _message("ml1", 2, silent[0]),
                    _message("mr1", 3, "Mini 的五分钟计时到了。")
                ]}, mini_key,
                source_device_id=g.HOMEAI_MINI_DEVICE_ID,
                source_openclaw_user=g.OPENCLAW_MINI_USER,
            )
            assert [x.text for x in g.REMINDER_PENDING] == [
                "半小时到了，记得休息。", "Mini 的五分钟计时到了。"
            ]
            assert len(g._notification_state(main_key).seen_message_keys) == 7
            assert len(g._notification_state(mini_key).seen_message_keys) == 3
            assert g.REMINDER_QUEUE_FILE.exists()

            # Older builds may have already persisted status notifications.
            stale = g.ReminderRecord(
                reminder_id="legacy-learned", dedup_key="legacy-learned",
                text="💾 Learned: updated yesterday's journal",
            )
            g.REMINDER_PENDING.insert(0, stale)
            assert g.save_reminder_queue()
            g.load_reminder_queue()
            assert len(g.REMINDER_PENDING) == 2
            persisted = json.loads(g.REMINDER_QUEUE_FILE.read_text("utf-8"))
            assert len(persisted["pending"]) == 2

            # A final pre-playback guard also removes a late/injected stale row.
            g.REMINDER_PENDING.insert(0, stale)
            task = asyncio.create_task(g.reminder_dispatch_loop())
            try:
                async def _wait_for_silence():
                    while any(
                        g._is_internal_learning_status_text(x.text)
                        for x in g.REMINDER_PENDING
                    ):
                        await asyncio.sleep(0.01)
                await asyncio.wait_for(_wait_for_silence(), timeout=2)
                assert len(g.REMINDER_PENDING) == 2
            finally:
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass

            print("PASS: learning status silent; Main/Mini reminders, history cursors, restart queue intact")
        finally:
            g.NOTIFICATION_STATE_FILE = original_state
            g.REMINDER_QUEUE_FILE = original_queue
            g.REMINDER_LOCK = original_lock
            g.REMINDER_PENDING.clear()
            g.REMINDER_DELIVERED.clear()
            g.REMINDER_DELIVERED_KEYS.clear()
            g.NOTIFICATION_SESSION_STATES.clear()


if __name__ == "__main__":
    asyncio.run(main())
