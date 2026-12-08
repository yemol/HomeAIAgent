#!/usr/bin/env python3
"""Offline regression for Gateway Sleep & Morning Briefing A1.0.

No OpenClaw/Voice Edge, microphone, hardware, network, or persistent user data.
"""
from __future__ import annotations

import asyncio
import json
import tempfile
from pathlib import Path
from unittest.mock import patch

import companion_gateway as g
from sleep_briefing import sleep_voice_intent, morning_recorded_label


def new_record(n: int, text: str, time_iso: str, device_id: str) -> g.ReminderRecord:
    return g.ReminderRecord(
        reminder_id=f'sleep-test-{n}', dedup_key=f'key-sleep-{n}', text=text,
        fired_at=time_iso, received_at=time_iso, source_device_id=device_id,
    )


def isolated(tmp: Path) -> None:
    tmp.mkdir(parents=True, exist_ok=True)
    g.REMINDER_LOCK = asyncio.Lock()
    g.REMINDER_QUEUE_FILE = tmp / 'queue.json'
    g.REMINDER_PENDING.clear()
    g.REMINDER_DELIVERED.clear()
    g.REMINDER_DELIVERED_KEYS.clear()
    g.REMINDER_SLEEP_ACTIVE = False
    g.REMINDER_SLEEP_SINCE = ''


async def test_sleep_queue_and_restart(tmp: Path) -> None:
    isolated(tmp)
    # Exact commands, harmless text/negation should not toggle sleep.
    assert sleep_voice_intent('逐光，我去睡觉了。') == 'sleep'
    assert sleep_voice_intent('逐光同学 我起床了！') == 'wake'
    assert sleep_voice_intent('我准备睡觉了') == 'sleep'
    assert sleep_voice_intent('我已经醒了') == 'wake'
    for noise in ('我不去睡觉了', '我起床了吗', '昨天我去睡觉了', '设置一个睡觉提醒', '我去睡觉了之后提醒我'):
        assert sleep_voice_intent(noise) is None, noise

    g.REMINDER_PENDING.append(new_record(1, '原来排队中的提醒', '2026-11-04T12:00:00+00:00', g.HOMEAI_PRIMARY_DEVICE_ID))
    response = await g._apply_sleep_briefing_voice_command('sleep', g.HOMEAI_PRIMARY_DEVICE_ID)
    assert '晚安' in response
    assert g.REMINDER_SLEEP_ACTIVE
    assert all(r.sleep_deferred for r in g.REMINDER_PENDING)
    # Additional async messages received during sleep stay deferred and retain source.
    record = new_record(2, 'Mini 深夜提醒', '2026-11-04T15:15:00+00:00', g.HOMEAI_MINI_DEVICE_ID)
    async with g.REMINDER_LOCK:
        if g.REMINDER_SLEEP_ACTIVE:
            record.sleep_deferred = True
        g.REMINDER_PENDING.append(record)
        assert g.save_reminder_queue()
    old_body = json.loads(g.REMINDER_QUEUE_FILE.read_text(encoding='utf-8'))
    assert old_body['sleep_mode']['active'] is True
    assert old_body['version'] == 4
    assert all(r['sleep_deferred'] for r in old_body['pending'])
    # Repeat sleep does not erase records.
    await g._apply_sleep_briefing_voice_command('sleep', g.HOMEAI_PRIMARY_DEVICE_ID)
    assert len(g.REMINDER_PENDING) == 2
    # Process restart: load same data into clean memory.
    g.REMINDER_PENDING.clear()
    g.REMINDER_SLEEP_ACTIVE = False
    g.REMINDER_SLEEP_SINCE = ''
    g.load_reminder_queue()
    assert g.REMINDER_SLEEP_ACTIVE
    assert len(g.REMINDER_PENDING) == 2
    assert g.REMINDER_PENDING[1].source_device_id == g.HOMEAI_MINI_DEVICE_ID
    assert all(r.sleep_deferred and not r.morning_target_device_id for r in g.REMINDER_PENDING)
    assert '11月4日23点15分' == morning_recorded_label('2026-11-04T15:15:00+00:00').replace(' ', '')
    # Wake on Main, even records from Mini will play on Main, never lose origin.
    response = await g._apply_sleep_briefing_voice_command('wake', g.HOMEAI_PRIMARY_DEVICE_ID)
    assert '2条' in response
    assert not g.REMINDER_SLEEP_ACTIVE
    assert all(r.morning_target_device_id == g.HOMEAI_PRIMARY_DEVICE_ID for r in g.REMINDER_PENDING)
    assert g.REMINDER_PENDING[1].source_device_id == g.HOMEAI_MINI_DEVICE_ID
    assert '记录' in g._reminder_morning_spoken_text(g.REMINDER_PENDING[1])
    # Gracefully hand off pending replay to another connected terminal.
    await g._apply_sleep_briefing_voice_command('wake', g.HOMEAI_MINI_DEVICE_ID)
    assert all(r.morning_target_device_id == g.HOMEAI_MINI_DEVICE_ID for r in g.REMINDER_PENDING)
    g.load_reminder_queue()
    assert not g.REMINDER_SLEEP_ACTIVE
    assert all(r.morning_target_device_id == g.HOMEAI_MINI_DEVICE_ID for r in g.REMINDER_PENDING)


async def test_fail_closed(tmp: Path) -> None:
    isolated(tmp)
    record = new_record(1, '提醒', '2026-11-04T15:15:00+00:00', g.HOMEAI_PRIMARY_DEVICE_ID)
    g.REMINDER_PENDING.append(record)
    with patch.object(g, 'save_reminder_queue', return_value=False):
        reply = await g._apply_sleep_briefing_voice_command('sleep', g.HOMEAI_PRIMARY_DEVICE_ID)
    assert '未能保存' in reply and not g.REMINDER_SLEEP_ACTIVE
    assert record.sleep_deferred is False
    await g._apply_sleep_briefing_voice_command('sleep', g.HOMEAI_PRIMARY_DEVICE_ID)
    with patch.object(g, 'save_reminder_queue', return_value=False):
        reply = await g._apply_sleep_briefing_voice_command('wake', g.HOMEAI_PRIMARY_DEVICE_ID)
    assert '未能保存' in reply and g.REMINDER_SLEEP_ACTIVE
    assert record.morning_target_device_id == ''


async def test_dispatch_hold_order_retry(tmp: Path) -> None:
    isolated(tmp)
    await g._apply_sleep_briefing_voice_command('sleep', g.HOMEAI_PRIMARY_DEVICE_ID)
    # Out-of-order insertion. At wake, records are sorted by local recorded time.
    old = new_record(1, '较早', '2026-11-04T14:00:00+00:00', g.HOMEAI_MINI_DEVICE_ID)
    new = new_record(2, '较晚', '2026-11-04T16:00:00+00:00', g.HOMEAI_PRIMARY_DEVICE_ID)
    ordinary = new_record(3, '起床后新提醒', '2026-11-05T01:00:00+00:00', g.HOMEAI_PRIMARY_DEVICE_ID)
    async with g.REMINDER_LOCK:
        for rec in (new, old):
            rec.sleep_deferred = g.REMINDER_SLEEP_ACTIVE
            g.REMINDER_PENDING.append(rec)
        assert g.save_reminder_queue()

    targets = []
    utterances = []
    failure = {'remaining': 1}
    class FakeDevice:
        device_id = g.HOMEAI_MINI_DEVICE_ID
        ws = object()
    device = FakeDevice()
    async def fake_play(session, record):
        targets.append(session.device_id)
        utterances.append(g._reminder_morning_spoken_text(record))
        if record is old and failure['remaining']:
            failure['remaining'] -= 1
            raise RuntimeError('simulated playback failure')

    orig_sessions = g.ACTIVE_SESSIONS
    g.ACTIVE_SESSIONS = [device]
    with patch.object(g, '_reminder_session_available', return_value=True), \
         patch.object(g, '_deliver_reminder_to_device', fake_play):
        task = asyncio.create_task(g.reminder_dispatch_loop())
        try:
            await asyncio.sleep(0.7)
            assert not utterances, 'no notification may be played while sleeping'
            assert len(g.REMINDER_PENDING) == 2
            await g._apply_sleep_briefing_voice_command('wake', g.HOMEAI_MINI_DEVICE_ID)
            # Introduce ordinary live reminder: catch-up messages get priority.
            async with g.REMINDER_LOCK:
                g.REMINDER_PENDING.append(ordinary)
                g.save_reminder_queue()
            for _ in range(100):
                if failure['remaining'] == 0 and len(g.REMINDER_DELIVERED) >= 2:
                    break
                await asyncio.sleep(0.04)
            assert failure['remaining'] == 0
            # Failed older message remains in queue, must not be falsely marked delivered.
            assert old in g.REMINDER_PENDING
            assert old.attempts == 1
            assert 'key-sleep-1' not in g.REMINDER_DELIVERED_KEYS
            assert 'key-sleep-2' in g.REMINDER_DELIVERED_KEYS
            assert 'key-sleep-3' in g.REMINDER_DELIVERED_KEYS
            assert utterances[0].startswith('补报提醒，11月4日22点00分记录：较早')
            assert any('11月5日00点00分' in x for x in utterances)
            assert targets == [g.HOMEAI_MINI_DEVICE_ID] * len(targets)
            assert len(g.REMINDER_PENDING) == 1
            # Retry after backoff is not destroyed by restart.
            g.load_reminder_queue()
            assert g.REMINDER_PENDING[0].reminder_id == old.reminder_id
            assert g.REMINDER_PENDING[0].attempts == 1
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            g.ACTIVE_SESSIONS = orig_sessions




async def test_voice_entry(tmp: Path) -> None:
    """Actual companion ASR -> local command -> TTS path; no OpenClaw call."""
    from unittest.mock import AsyncMock
    from core.session import ClientSession

    isolated(tmp)
    class FakeWS:
        def __init__(self):
            self.messages = []
        async def send(self, raw):
            self.messages.append(json.loads(raw))
    ws = FakeWS()
    session = ClientSession(ws)
    session.hello_received = True
    session.device_id = g.HOMEAI_PRIMARY_DEVICE_ID
    session.ptt_trigger = 'wake_word'
    session.audio = bytearray(b'\x10\x20' * 16000)
    utterance = ['我去睡觉了']
    async def asr(_):
        return utterance[0], 'voice_edge'
    async def play(_session, _answer):
        return session, b'\x03\x02' * 24000, 24000, {'first_ready_ms': 1, 'pieces': 1}
    def mic(_):
        return {'peak_dbfs': -2.0, 'rms_dbfs': -12.0, 'noise_dbfs': -35.0,
                'speech_dbfs': -9.0, 'snr_db': 26.0, 'clip_pct': 0.0}

    with patch.object(g, 'transcribe_audio', side_effect=asr), \
         patch.object(g, 'pcm_level_stats', side_effect=mic), \
         patch.object(g, 'synthesize_and_play_local_speech', side_effect=play) as tts, \
         patch.object(g, 'openclaw_chat', new_callable=AsyncMock) as openclaw, \
         patch.object(g, '_best_effort_write_bytes'), \
         patch.object(g, '_best_effort_write_text'), \
         patch.object(g, 'FOLLOWUP_AUDIO_FENCE_SEC', 0), \
         patch.object(g, 'OPENCLAW_VOICE_INCREMENTAL', False):
        await g.process_utterance(session)
        assert g.REMINDER_SLEEP_ACTIVE
        assert not session.followup.is_active()
        assert not session.natural_dialog.active
        assert any('晚安' in x.get('text', '') for x in ws.messages if x.get('type') == 'assistant.text')
        openclaw.assert_not_awaited()
        assert tts.await_count == 1

        utterance[0] = '我起床了'
        session.ptt_trigger = 'wake_word'
        session.audio = bytearray(b'\x10\x20' * 16000)
        await g.process_utterance(session)
        assert not g.REMINDER_SLEEP_ACTIVE
        assert any('早上好' in x.get('text', '') for x in ws.messages if x.get('type') == 'assistant.text')
        openclaw.assert_not_awaited()
        assert tts.await_count == 2


async def test_commit_failure_never_forgets(tmp: Path) -> None:
    """A post-playback disk error may repeat audio, never erase a reminder."""
    isolated(tmp)
    record = new_record(9, '必须保留的提醒', '2026-11-05T00:00:00+00:00', g.HOMEAI_PRIMARY_DEVICE_ID)
    g.REMINDER_PENDING.append(record)
    assert g.save_reminder_queue()
    class FakeDevice:
        device_id = g.HOMEAI_PRIMARY_DEVICE_ID
        ws = object()
    fake = FakeDevice()
    orig = g.ACTIVE_SESSIONS
    g.ACTIVE_SESSIONS = [fake]
    actual_save = g.save_reminder_queue
    fail_once = {'armed': True}
    def fail_commit():
        if not g.REMINDER_PENDING and fail_once['armed']:
            fail_once['armed'] = False
            return False
        return actual_save()
    async def play(_session, _record):
        return None
    with patch.object(g, '_reminder_session_available', return_value=True), \
         patch.object(g, '_deliver_reminder_to_device', play), \
         patch.object(g, 'save_reminder_queue', side_effect=fail_commit):
        task = asyncio.create_task(g.reminder_dispatch_loop())
        try:
            for _ in range(100):
                if record.attempts > 0:
                    break
                await asyncio.sleep(0.03)
            assert record.attempts == 1
            assert record in g.REMINDER_PENDING
            assert record.dedup_key not in g.REMINDER_DELIVERED_KEYS
            g.load_reminder_queue()
            assert len(g.REMINDER_PENDING) == 1
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            g.ACTIVE_SESSIONS = orig




async def test_real_async_listener_enqueue(tmp: Path) -> None:
    """Actual notification listener must label a newly received row as asleep."""
    isolated(tmp)
    await g._apply_sleep_briefing_voice_command('sleep', g.HOMEAI_PRIMARY_DEVICE_ID)
    message = {
        'role': 'assistant',
        'content': [{'type': 'text', 'text': '价格已到目标价'}],
        '__openclaw': {'id': 'sleep-openclaw-1', 'seq': 9},
    }
    assert await g._enqueue_async_notification(
        'test:sleep:session', message,
        source_device_id=g.HOMEAI_MINI_DEVICE_ID,
        source_openclaw_user=g.OPENCLAW_MINI_USER,
    )
    assert len(g.REMINDER_PENDING) == 1
    assert g.REMINDER_PENDING[0].sleep_deferred
    assert g.REMINDER_PENDING[0].source_device_id == g.HOMEAI_MINI_DEVICE_ID
    assert await g._enqueue_async_notification(
        'test:sleep:session', message,
        source_device_id=g.HOMEAI_MINI_DEVICE_ID,
        source_openclaw_user=g.OPENCLAW_MINI_USER,
    )
    assert len(g.REMINDER_PENDING) == 1
    await g._apply_sleep_briefing_voice_command('wake', g.HOMEAI_PRIMARY_DEVICE_ID)
    assert g.REMINDER_PENDING[0].morning_target_device_id == g.HOMEAI_PRIMARY_DEVICE_ID


async def main() -> None:
    with tempfile.TemporaryDirectory(prefix='homeai-sleep-a1-') as tmp:
        root = Path(tmp)
        await test_sleep_queue_and_restart(root / 'a')
        await test_fail_closed(root / 'b')
        await test_dispatch_hold_order_retry(root / 'c')
        await test_voice_entry(root / 'd')
        await test_commit_failure_never_forgets(root / 'e')
        await test_real_async_listener_enqueue(root / 'f')
    print('PASS: sleep A1 intent / persistence / restart / hold / timestamp / route / retry')

if __name__ == '__main__':
    asyncio.run(main())
