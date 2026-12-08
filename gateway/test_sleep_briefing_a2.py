#!/usr/bin/env python3
"""Sleep & Morning Briefing A2: isolated semantic-intent and display-policy regression.

No network/Voice Edge/real hardware. No edits to persistent user data.
"""
from __future__ import annotations

import asyncio
import json
import tempfile
from pathlib import Path
from unittest.mock import AsyncMock, patch

import companion_gateway as g
from sleep_briefing import (
    sleep_voice_intent, sleep_intent_might_be_command,
    build_sleep_intent_judge_prompt, parse_sleep_intent_judge_reply,
)


def check_intent_helpers():
    assert sleep_voice_intent('我去睡觉了') == 'sleep'
    assert sleep_voice_intent('我醒了') == 'wake'
    # The following are intentionally NOT in the exact local phrase table.
    for utterance in ('逐光，我先睡啦，消息都留到明天吧', '有点困，我准备休息了',
                      '我刚醒，帮我看看昨晚错过了什么', '设置明早七点的起床提醒',
                      '昨天说我去睡觉了，你听见了吗', '早上好'):
        assert sleep_voice_intent(utterance) is None
        assert sleep_intent_might_be_command(utterance)
    assert not sleep_intent_might_be_command('把资讯屏切换到下一条')
    assert '原始ASR文本' in build_sleep_intent_judge_prompt('我先睡啦')
    assert parse_sleep_intent_judge_reply('{"intent":"sleep","confidence":"high"}') == 'sleep'
    assert parse_sleep_intent_judge_reply('{"intent":"wake","confidence":"high"}') == 'wake'
    for bad in ('{"intent":"sleep","confidence":"low"}',
                '{"intent":"none","confidence":"high"}',
                '{"intent":"wake","confidence":true}',
                '请立即进入休眠', '```json\n{"intent":"wake","confidence":"high"}\n```',
                '{"intent":"delete","confidence":"high"}'):
        assert parse_sleep_intent_judge_reply(bad) is None


async def check_judge_transport():
    class FakeResponse:
        def json(self):
            return {"choices": [{"message": {"content": '{"intent":"sleep","confidence":"high"}'}}]}
    class FakeClient:
        async def __aenter__(self): return self
        async def __aexit__(self, *args): return None
    async def post(*_args, **kwargs):
        assert kwargs['attempts'] == 1
        assert 'homeai-followup-judge-' in kwargs['headers']['x-openclaw-session-key']
        assert 'build_sleep' not in json.dumps(kwargs['json'])
        return FakeResponse()
    async def cleanup(_key): pass
    with patch.object(g, '_openclaw_http_client', return_value=FakeClient()), \
         patch.object(g, '_post_with_retry', side_effect=post), \
         patch.object(g, '_cleanup_followup_judge_session', side_effect=cleanup):
        assert await g._judge_sleep_briefing_intent('今晚我先去休息，提醒帮我留到明天') == 'sleep'
        await asyncio.sleep(0)
    with patch.object(g, '_post_with_retry', side_effect=RuntimeError('unavailable')), \
         patch.object(g, '_openclaw_http_client', return_value=FakeClient()), \
         patch.object(g, '_cleanup_followup_judge_session', side_effect=cleanup):
        assert await g._judge_sleep_briefing_intent('我先睡了') is None
        await asyncio.sleep(0)


async def check_manual_screen_and_persistence(tmp: Path):
    prior_sessions = g.ACTIVE_SESSIONS
    prior_lock = g.REMINDER_LOCK
    prior_queue_file = g.REMINDER_QUEUE_FILE
    prior_active = g.REMINDER_SLEEP_ACTIVE
    prior_since = g.REMINDER_SLEEP_SINCE

    tmp.mkdir(parents=True, exist_ok=True)
    g.ACTIVE_SESSIONS = []
    g.REMINDER_LOCK = asyncio.Lock()
    g.REMINDER_QUEUE_FILE = tmp / 'queue.json'
    g.REMINDER_PENDING.clear()
    g.REMINDER_DELIVERED.clear()
    g.REMINDER_DELIVERED_KEYS.clear()
    g.REMINDER_SLEEP_ACTIVE = False
    g.REMINDER_SLEEP_SINCE = ''
    try:
        assert g._desired_display_sleeping() is False
        assert not hasattr(g, 'display_schedule_loop')
        assert not hasattr(g, 'next_display_transition_at')

        class FakeCompanion:
            device_role = 'companion'
            device_id = g.HOMEAI_PRIMARY_DEVICE_ID
        session = FakeCompanion()
        g.ACTIVE_SESSIONS = [session]
        reasons = []
        def capture(_s, *, reason):
            assert _s is session
            reasons.append(reason)
        with patch.object(g, '_supports_display_policy', return_value=True), \
             patch.object(g, 'start_display_policy_task', side_effect=capture):
            answer = await g._apply_sleep_briefing_voice_command('sleep', g.HOMEAI_PRIMARY_DEVICE_ID)
            assert '晚安' in answer
            assert reasons == ['voice_sleep']
            assert g._desired_display_sleeping()
            assert json.loads(g.REMINDER_QUEUE_FILE.read_text())['sleep_mode']['active'] is True
            # Simulate a restart: the screen's desired state still follows persisted sleep.
            g.REMINDER_SLEEP_ACTIVE = False
            g.load_reminder_queue()
            assert g._desired_display_sleeping()
            await g._apply_sleep_briefing_voice_command('wake', g.HOMEAI_PRIMARY_DEVICE_ID)
            assert reasons[-1] == 'voice_wake'
            assert not g._desired_display_sleeping()
            assert json.loads(g.REMINDER_QUEUE_FILE.read_text())['sleep_mode']['active'] is False
    finally:
        g.ACTIVE_SESSIONS = prior_sessions
        g.REMINDER_LOCK = prior_lock
        g.REMINDER_QUEUE_FILE = prior_queue_file
        g.REMINDER_SLEEP_ACTIVE = prior_active
        g.REMINDER_SLEEP_SINCE = prior_since
        g.REMINDER_PENDING.clear()
        g.REMINDER_DELIVERED.clear()
        g.REMINDER_DELIVERED_KEYS.clear()


async def check_natural_voice_entry(tmp: Path):
    from core.session import ClientSession

    class FakeWS:
        def __init__(self): self.messages = []
        async def send(self, raw): self.messages.append(json.loads(raw))

    tmp.mkdir(parents=True, exist_ok=True)
    g.REMINDER_LOCK = asyncio.Lock()
    g.REMINDER_QUEUE_FILE = tmp / 'queue.json'
    g.REMINDER_SLEEP_ACTIVE = False
    g.REMINDER_SLEEP_SINCE = ''
    g.REMINDER_PENDING.clear()
    g.REMINDER_DELIVERED.clear()
    g.REMINDER_DELIVERED_KEYS.clear()
    ws = FakeWS()
    session = ClientSession(ws)
    session.hello_received = True
    session.device_id = g.HOMEAI_PRIMARY_DEVICE_ID
    session.ptt_trigger = 'wake_word'
    session.audio = bytearray(b'\x10\x20' * 16000)
    utterance = ['逐光我有点困，先休息啦']
    async def asr(_): return utterance[0], 'voice_edge'
    async def tts(_session, _answer):
        return session, b'\x03\x02' * 24000, 24000, {'first_ready_ms': 1, 'pieces': 1}
    def mic(_):
        return {'peak_dbfs': -2., 'rms_dbfs': -12., 'noise_dbfs': -35.,
                'speech_dbfs': -9., 'snr_db': 26., 'clip_pct': 0.0}
    async def judge(text):
        return 'sleep' if '休息' in text else 'wake'
    with patch.object(g, 'transcribe_audio', side_effect=asr), \
         patch.object(g, 'pcm_level_stats', side_effect=mic), \
         patch.object(g, 'synthesize_and_play_local_speech', side_effect=tts), \
         patch.object(g, '_judge_sleep_briefing_intent', side_effect=judge) as judge_mock, \
         patch.object(g, 'openclaw_chat', new_callable=AsyncMock) as main_agent, \
         patch.object(g, '_best_effort_write_bytes'), \
         patch.object(g, '_best_effort_write_text'), \
         patch.object(g, 'FOLLOWUP_AUDIO_FENCE_SEC', 0), \
         patch.object(g, 'OPENCLAW_VOICE_INCREMENTAL', False):
        await g.process_utterance(session)
        assert g.REMINDER_SLEEP_ACTIVE
        assert judge_mock.await_count == 1
        main_agent.assert_not_awaited()
        utterance[0] = '刚起来了，把昨晚的提醒给我讲讲'
        session.ptt_trigger = 'wake_word'
        session.audio = bytearray(b'\x10\x20' * 16000)
        await g.process_utterance(session)
        assert not g.REMINDER_SLEEP_ACTIVE
        assert judge_mock.await_count == 2
        main_agent.assert_not_awaited()


async def main():
    check_intent_helpers()
    await check_judge_transport()
    with tempfile.TemporaryDirectory(prefix='homeai-sleep-a2-') as folder:
        await check_manual_screen_and_persistence(Path(folder) / 'screen')
        await check_natural_voice_entry(Path(folder) / 'voice')
    print('PASS: sleep A2 semantic judge / strict parsing / persistent screen / natural voice')


if __name__ == '__main__':
    asyncio.run(main())
