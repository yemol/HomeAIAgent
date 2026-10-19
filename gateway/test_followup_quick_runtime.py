#!/usr/bin/env python3
"""Safe follow-up shortcuts and 24kHz replay end-to-end without real hardware.

The production ASR/TTS/route protocol is mocked only at its external edges.
"""
from __future__ import annotations

import asyncio
import json
import time
import unittest
from unittest.mock import AsyncMock, patch

from context.followup import followup_quick_action, is_semantically_empty_utterance
from core.session import ClientSession
import companion_gateway as g


class FakeWS:
    def __init__(self):
        self.messages = []

    async def send(self, raw):
        self.messages.append(json.loads(raw))


class FollowupFastTests(unittest.TestCase):
    def test_semantically_empty(self):
        for text in ("", "。", "！。。。", "? ， ；", "\n", "…"):
            self.assertTrue(is_semantically_empty_utterance(text), text)
        for text in ("再说一次。", "两个字", "123"):
            self.assertFalse(is_semantically_empty_utterance(text), text)

    def test_unambiguous_fast_repeat(self):
        for text in ("再说一次。", "再说一遍", "重复一下！", "刚才没听清，再说一遍"):
            self.assertEqual(
                followup_quick_action(text, has_context=True, has_replay_audio=True, estimated_snr_db=16.0),
                "repeat",
            )

    def test_strict_fast_continuation(self):
        for text in ("继续讲", "那为什么呢？", "再详细一点", "继续刚才的话题", "展开说说"):
            self.assertEqual(
                followup_quick_action(text, has_context=True, has_replay_audio=True, estimated_snr_db=12.0),
                "continue",
            )

    def test_fail_closed_for_low_signal_no_context_unrelated(self):
        for text in ("播放新闻", "今天天气如何", "那我去外面看看", "。", "关机", "请帮我转账"):
            self.assertIsNone(
                followup_quick_action(text, has_context=True, has_replay_audio=True, estimated_snr_db=17), text
            )
        self.assertIsNone(followup_quick_action("再说一次", has_context=True, has_replay_audio=False))
        self.assertIsNone(followup_quick_action("再说一次", has_context=False, has_replay_audio=True))
        self.assertIsNone(followup_quick_action("再说一次", has_context=True, has_replay_audio=True, estimated_snr_db=3))

    def test_grounded_natural_question_without_llm_judge(self):
        turns = [{"user": "今天的金价怎么样", "assistant": "金价近期上涨，预计高位附近承压。"}]
        self.assertEqual(
            followup_quick_action("那你预计的高位大概会到多少？", has_context=True,
                                  has_replay_audio=True, estimated_snr_db=18,
                                  recent_turns=turns), "continue")
        self.assertIsNone(
            followup_quick_action("那特斯拉明天股价会到多少？", has_context=True,
                                  has_replay_audio=True, estimated_snr_db=18,
                                  recent_turns=turns))
        self.assertIsNone(
            followup_quick_action("那你把金价记录保存到文件里？", has_context=True,
                                  has_replay_audio=True, estimated_snr_db=18,
                                  recent_turns=turns))
        self.assertIsNone(
            followup_quick_action("那你预计的高位大概会到多少？", has_context=True,
                                  has_replay_audio=True, estimated_snr_db=3,
                                  recent_turns=turns))

    def test_cache_ttl_memory_rate_isolation(self):
        a = ClientSession(FakeWS())
        b = ClientSession(FakeWS())
        self.assertFalse(g._voice_replay_available(a))
        g._cache_successful_spoken_reply(a, "你好", b"\0\x01" * 6000, 24000)
        self.assertTrue(g._voice_replay_available(a))
        self.assertFalse(g._voice_replay_available(b))
        self.assertFalse(g._voice_replay_available(a, now=a.last_spoken_at+181))
        g._cache_successful_spoken_reply(a, "bad", b"\0\0", 16000)
        self.assertFalse(g._voice_replay_available(a))
        g._cache_successful_spoken_reply(a, "too-big", b"\0\0"*(g.VOICE_REPLAY_MAX_BYTES//2+1), 24000)
        self.assertFalse(g._voice_replay_available(a))

    def test_replay_skips_openclaw_and_vivian_in_real_gateway_flow(self):
        ws = FakeWS()
        session = ClientSession(ws)
        session.device_id = "homeai-agent-main-01"
        session.ptt_trigger = "follow_up"
        session.followup_candidate_authorized = True
        session.followup.record_turn("你能听见我吗", "我能听见")
        session.audio = bytearray(b"\x01\x10" * 16000)
        cached = b"\x01\x05" * 48000
        g._cache_successful_spoken_reply(session, "我能听见", cached, 24000)

        async def fake_asr(_):
            return "再说一次。", "voice_edge"

        async def fake_play(source, pcm, rate):
            self.assertIs(source, session)
            self.assertEqual(rate, 24000)
            self.assertEqual(pcm, cached)
            return source

        snr = {"peak_dbfs": -3.0, "rms_dbfs": -12.0, "noise_dbfs": -40.0,
               "speech_dbfs": -20.0, "snr_db": 20.0, "clip_pct": 0.0}
        with patch.object(g, "transcribe_audio", side_effect=fake_asr), \
             patch.object(g, "pcm_level_stats", return_value=snr), \
             patch.object(g, "send_pcm_to_routed_sink", side_effect=fake_play), \
             patch.object(g, "openclaw_chat", new_callable=AsyncMock) as llm, \
             patch.object(g, "synthesize_and_play_local_speech", new_callable=AsyncMock) as tts, \
             patch.object(g, "_judge_followup_context", new_callable=AsyncMock) as judge, \
             patch.object(g, "_apply_audio_output_voice_command", new_callable=AsyncMock, return_value=None), \
             patch.object(g, "_apply_speaker_volume_voice_command", new_callable=AsyncMock, return_value=None), \
             patch.object(g, "_apply_glass2_display_voice_command", new_callable=AsyncMock, return_value=None), \
             patch.object(g, "_best_effort_write_bytes"), \
             patch.object(g, "_best_effort_write_text"), \
             patch.object(g, "FOLLOWUP_AUDIO_FENCE_SEC", 0):
            asyncio.run(g.process_utterance(session))
            llm.assert_not_awaited()
            tts.assert_not_awaited()
            judge.assert_not_awaited()
        self.assertTrue(any(m.get("type") == "assistant.text" and m.get("text") == "我能听见" for m in ws.messages))
        self.assertTrue(any(m.get("type") == "followup.arm" for m in ws.messages))
        self.assertFalse(session.processing)

    def test_noise_punctuation_followup_does_not_invoke_judge(self):
        ws = FakeWS()
        session = ClientSession(ws)
        session.followup_candidate_authorized = True
        session.followup.record_turn("你好", "你好")
        session.ptt_trigger = "follow_up"
        session.audio = bytearray(b"\0\0" * 16000)

        async def fake_asr(_):
            return "。", "voice_edge"

        with patch.object(g, "transcribe_audio", side_effect=fake_asr), \
             patch.object(g, "_judge_followup_context", new_callable=AsyncMock) as judge, \
             patch.object(g, "openclaw_chat", new_callable=AsyncMock) as llm, \
             patch.object(g, "_best_effort_write_bytes"), \
             patch.object(g, "_best_effort_write_text"):
            asyncio.run(g.process_utterance(session))
            judge.assert_not_awaited()
            llm.assert_not_awaited()
        self.assertFalse(session.processing)


if __name__ == "__main__":
    unittest.main(verbosity=2)
