"""R3.1d: Primary defaults to rolling no-wake conversation (not continuous recording)."""
import asyncio
import json
import unittest
from unittest.mock import AsyncMock, patch

import companion_gateway as g
from context.natural_dialog import natural_dialog_intent
from core.session import ClientSession


class FakeWS:
    def __init__(self):
        self.messages = []

    async def send(self, raw):
        self.messages.append(json.loads(raw))


def mic_level(_pcm):
    return {"peak_dbfs": -2.0, "rms_dbfs": -12.0, "noise_dbfs": -35.0,
            "speech_dbfs": -9.0, "snr_db": 26.0, "clip_pct": 0.0}


class DefaultOnTests(unittest.TestCase):
    def test_boot_default_and_asr_mistake(self):
        self.assertTrue(g.NATURAL_DIALOG_DEFAULT_ON)
        self.assertEqual(natural_dialog_intent("开启联系对话模式。", active=False), "start")
        self.assertIsNone(natural_dialog_intent("这两个游戏有什么联系", active=True))

    def test_primary_wake_then_semantic_followups_and_explicit_control(self):
        async def run():
            ws = FakeWS()
            s = ClientSession(ws)
            s.hello_received = True
            utterance = ["推荐个赛博朋克游戏？"]

            async def fake_asr(_):
                return utterance[0], "voice_edge"

            async def fake_stream(_session, transcript, _ctx):
                self.assertEqual(transcript, utterance[0])
                return "这款游戏有丰富的支线。", s, b"\x02\x03" * 24000, 24000, {
                    "first_ready_ms": 2, "pieces": 1,
                    "model_done_ms": 60, "first_play_submit_ms": 90,
                }

            async def fake_play(_session, _answer):
                return s, b"\x02\x03" * 24000, 24000, {"first_ready_ms": 2, "pieces": 1}

            with patch.object(g, 'transcribe_audio', side_effect=fake_asr), \
                 patch.object(g, 'pcm_level_stats', side_effect=mic_level), \
                 patch.object(g, '_judge_followup_context', new_callable=AsyncMock,
                              return_value=("continue", "depends_on_last_answer")) as judge, \
                 patch.object(g, 'openclaw_stream_and_speak', side_effect=fake_stream) as streaming, \
                 patch.object(g, 'synthesize_and_play_local_speech', side_effect=fake_play) as tts, \
                 patch.object(g, '_apply_audio_output_voice_command', new_callable=AsyncMock, return_value=None), \
                 patch.object(g, '_apply_speaker_volume_voice_command', new_callable=AsyncMock, return_value=None), \
                 patch.object(g, '_apply_glass2_display_voice_command', new_callable=AsyncMock, return_value=None), \
                 patch.object(g, '_best_effort_write_bytes'), \
                 patch.object(g, '_best_effort_write_text'), \
                 patch.object(g, 'FOLLOWUP_AUDIO_FENCE_SEC', 0), \
                 patch.object(g, 'OPENCLAW_VOICE_INCREMENTAL', True), \
                 patch.object(g, 'NATURAL_DIALOG_CONTEXT_GATE', True):
                s.ptt_trigger = 'wake_word'
                s.audio = bytearray(b"\x01\x11" * 16000)
                await g.process_utterance(s)
                self.assertTrue(s.natural_dialog.is_active())
                self.assertEqual(streaming.await_count, 1)
                self.assertEqual(ws.messages[-2]['type'], 'followup.arm')
                self.assertEqual(ws.messages[-2]['timeout_ms'], 30000)
                judge.assert_not_awaited()

                previous = s.followup.arm_id
                for i in range(1, 8):
                    authorized, _ = s.followup.authorize_latched_candidate(previous, arrival_grace_sec=30)
                    self.assertTrue(authorized)
                    s.followup_candidate_authorized = True
                    s.ptt_trigger = 'follow_up'
                    s.audio = bytearray(b"\x01\x11" * 16000)
                    utterance[0] = f'刚才这款游戏的第{i}个特色是什么？'
                    await g.process_utterance(s)
                    self.assertEqual(streaming.await_count, i + 1)
                    self.assertEqual(judge.await_count, i)
                    self.assertTrue(s.natural_dialog.is_active())
                    self.assertNotEqual(previous, s.followup.arm_id)
                    previous = s.followup.arm_id

                # Explicit continuation uses no semantic LLM round-trip.
                authorized, _ = s.followup.authorize_latched_candidate(previous, arrival_grace_sec=30)
                self.assertTrue(authorized)
                s.followup_candidate_authorized = True
                utterance[0] = '继续刚才的话题'
                await g.process_utterance(s)
                self.assertEqual(streaming.await_count, 9)
                self.assertEqual(judge.await_count, 7)
                previous = s.followup.arm_id

                # Explicit stop ends the current no-wake chain.
                authorized, _ = s.followup.authorize_latched_candidate(previous, arrival_grace_sec=30)
                self.assertTrue(authorized)
                s.followup_candidate_authorized = True
                utterance[0] = '退出连续对话模式'
                await g.process_utterance(s)
                self.assertFalse(s.natural_dialog.active)
                self.assertFalse(s.followup.armed)
                self.assertEqual(tts.await_count, 1)
                self.assertEqual(judge.await_count, 7)

                # Next deliberate wake is a new request, regardless of topic.
                s.followup.reset_chain('explicit_ptt')
                s.ptt_trigger = 'wake_word'
                utterance[0] = '那我再问个新问题。'
                await g.process_utterance(s)
                self.assertTrue(s.natural_dialog.active)
                self.assertEqual(streaming.await_count, 10)
                self.assertEqual(judge.await_count, 7)

        asyncio.run(run())

    def test_off_topic_noise_does_not_answer_and_rearms_bounded(self):
        async def run():
            ws = FakeWS()
            s = ClientSession(ws)
            s.hello_received = True
            utterance = ['请介绍这款游戏。']

            async def fake_asr(_):
                return utterance[0], 'voice_edge'

            async def fake_stream(*_args):
                return '这款游戏包含很多探索要素。', s, b"\x02\x03" * 24000, 24000, {
                    'first_ready_ms': 2, 'pieces': 1,
                    'model_done_ms': 60, 'first_play_submit_ms': 90,
                }

            with patch.object(g, 'transcribe_audio', side_effect=fake_asr), \
                 patch.object(g, 'pcm_level_stats', side_effect=mic_level), \
                 patch.object(g, '_judge_followup_context', new_callable=AsyncMock,
                              return_value=('ignore', 'unrelated_ambient_chat')) as judge, \
                 patch.object(g, 'openclaw_stream_and_speak', side_effect=fake_stream) as streaming, \
                 patch.object(g, '_apply_audio_output_voice_command', new_callable=AsyncMock, return_value=None), \
                 patch.object(g, '_apply_speaker_volume_voice_command', new_callable=AsyncMock, return_value=None), \
                 patch.object(g, '_apply_glass2_display_voice_command', new_callable=AsyncMock, return_value=None), \
                 patch.object(g, '_best_effort_write_bytes'), \
                 patch.object(g, '_best_effort_write_text'), \
                 patch.object(g, 'FOLLOWUP_AUDIO_FENCE_SEC', 0), \
                 patch.object(g, 'OPENCLAW_VOICE_INCREMENTAL', True), \
                 patch.object(g, 'NATURAL_DIALOG_CONTEXT_GATE', True):
                s.ptt_trigger = 'wake_word'
                s.audio = bytearray(b"\x01\x11" * 16000)
                await g.process_utterance(s)
                self.assertEqual(streaming.await_count, 1)
                self.assertEqual(len(s.followup.turns), 1)

                for strike in range(1, 4):
                    prev = s.followup.arm_id
                    approved, _ = s.followup.authorize_latched_candidate(prev, arrival_grace_sec=30)
                    self.assertTrue(approved)
                    s.followup_candidate_authorized = True
                    s.ptt_trigger = 'follow_up'
                    utterance[0] = f'隔壁的人说他们晚上一起聚餐第{strike}次。'
                    await g.process_utterance(s)
                    self.assertEqual(streaming.await_count, 1, 'Off-topic speech must never speak')
                    if strike < 3:
                        self.assertEqual(len(s.followup.turns), 1, 'A rejected utterance must not enter conversation')
                    else:
                        self.assertEqual(len(s.followup.turns), 0, 'After bounded retries, the follow-up chain is cleared')
                    self.assertEqual(judge.await_count, strike)
                    if strike < 3:
                        self.assertTrue(s.followup.is_active())
                        self.assertTrue(s.natural_dialog.is_active())
                    else:
                        self.assertFalse(s.followup.armed)
                        self.assertFalse(s.natural_dialog.is_active())
                # The next deliberate wake always works even after rejection.
                s.ptt_trigger = 'wake_word'
                utterance[0] = '我们来聊另一个问题。'
                await g.process_utterance(s)
                self.assertEqual(streaming.await_count, 2)
                self.assertTrue(s.followup.is_active())

        asyncio.run(run())

    def test_natural_ambiguous_deictic_is_judged_not_fast_bypassed(self):
        from context.natural_dialog import natural_dialog_explicit_continuation
        self.assertTrue(natural_dialog_explicit_continuation('逐光，继续刚才的话题'))
        self.assertFalse(natural_dialog_explicit_continuation('那昨天呢？'))
        self.assertFalse(natural_dialog_explicit_continuation('你觉得天气怎么样？'))
        self.assertFalse(natural_dialog_explicit_continuation('转移一下话题'))

    def test_primary_config_can_restore_r31c_opt_in(self):
        async def run():
            ws = FakeWS()
            s = ClientSession(ws)
            s.hello_received = True
            s.ptt_trigger = 'wake_word'
            s.audio = bytearray(b"\x01\x11"*16000)
            async def fake_asr(_):
                return '帮我说说这个问题。', 'voice_edge'
            async def fake_stream(*_args):
                return '这是回答。', s, b"\x02\x03"*24000, 24000, {
                    'first_ready_ms': 2, 'pieces': 1,
                    'model_done_ms': 60, 'first_play_submit_ms': 90}
            with patch.object(g, 'NATURAL_DIALOG_DEFAULT_ON', False), \
                 patch.object(g, 'transcribe_audio', side_effect=fake_asr), \
                 patch.object(g, 'pcm_level_stats', side_effect=mic_level), \
                 patch.object(g, 'openclaw_stream_and_speak', side_effect=fake_stream), \
                 patch.object(g, '_apply_audio_output_voice_command', new_callable=AsyncMock, return_value=None), \
                 patch.object(g, '_apply_speaker_volume_voice_command', new_callable=AsyncMock, return_value=None), \
                 patch.object(g, '_apply_glass2_display_voice_command', new_callable=AsyncMock, return_value=None), \
                 patch.object(g, '_best_effort_write_bytes'), \
                 patch.object(g, '_best_effort_write_text'), \
                 patch.object(g, 'FOLLOWUP_AUDIO_FENCE_SEC', 0), \
                 patch.object(g, 'OPENCLAW_VOICE_INCREMENTAL', True):
                await g.process_utterance(s)
                self.assertFalse(s.natural_dialog.is_active())
                self.assertEqual(ws.messages[-2]['timeout_ms'], 15000)
        asyncio.run(run())

    def test_mini_is_never_forced_to_default_mode(self):
        s = ClientSession(FakeWS())
        s.device_id = g.HOMEAI_MINI_DEVICE_ID
        self.assertNotEqual(s.device_id, g.HOMEAI_PRIMARY_DEVICE_ID)
        self.assertFalse(s.natural_dialog.is_active())


if __name__ == '__main__':
    unittest.main()
