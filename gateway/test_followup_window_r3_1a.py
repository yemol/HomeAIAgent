#!/usr/bin/env python3
"""R3.1-based one-shot follow-up timeout recovery; no real hardware/network."""
from __future__ import annotations

import asyncio
import json
import unittest
from unittest.mock import AsyncMock, patch

import companion_gateway as g
from context.followup import FollowUpState, followup_quick_action
from core.session import ClientSession


class FakeWS:
    def __init__(self):
        self.messages = []

    async def send(self, raw):
        self.messages.append(json.loads(raw))


def _session():
    ws = FakeWS()
    s = ClientSession(ws)
    s.device_id = "homeai-agent-main-01"
    s.ptt_trigger = "follow_up"
    s.followup_candidate_authorized = True
    s.followup.record_turn("刚才说的沪深指数怎么样？", "恒生指数最近波动较大。")
    s.audio = bytearray(b"\x01\x10" * 16000)
    return s


def _level():
    return {"peak_dbfs": -3.0, "rms_dbfs": -12.0, "noise_dbfs": -40.0,
            "speech_dbfs": -20.0, "snr_db": 20.0, "clip_pct": 0.0}


async def _run_judge_case(judge_result):
    s = _session()
    async def fake_asr(_audio):
        return "那接下来会怎么样？", "voice_edge"

    with patch.object(g, "transcribe_audio", side_effect=fake_asr), \
         patch.object(g, "pcm_level_stats", return_value=_level()), \
         patch.object(g, "_judge_followup_context", new_callable=AsyncMock, return_value=judge_result) as judge, \
         patch.object(g, "openclaw_chat", new_callable=AsyncMock) as llm, \
         patch.object(g, "_best_effort_write_bytes"), \
         patch.object(g, "_best_effort_write_text"):
        await g.process_utterance(s)
        judge.assert_awaited_once()
        llm.assert_not_awaited()
    return s


class FollowupWindowR31aTests(unittest.TestCase):
    def test_followup_consumes_old_window_and_next_reply_resets_full_period(self):
        s = FollowUpState()
        s.record_turn("你好", "你好")
        old = s.arm(15.0, now=100.0, arm_id="old")
        accepted, reason = s.authorize_latched_candidate(old, arrival_grace_sec=30, now=114.0)
        self.assertTrue(accepted, reason)
        self.assertFalse(s.armed)
        # The second question is in flight; do not send a second armed token
        # until it has actually completed and been spoken.
        s.record_turn("那今天呢", "今天一样。")
        next_token = s.arm(15.0, now=180.0, arm_id="new")
        self.assertNotEqual(old, next_token)
        self.assertTrue(s.is_active(now=194.9))
        self.assertFalse(s.is_active(now=195.0))

    def test_judge_timeout_rearms_once_with_fresh_token(self):
        async def run():
            s = await _run_judge_case(("ignore", "judge_error:ReadTimeout"))
            self.assertFalse(s.processing)
            self.assertFalse(s.followup_candidate_authorized)
            self.assertEqual(len(s.followup.turns), 1)
            self.assertTrue(s.followup.is_active())
            self.assertTrue(s.followup.timeout_retry_used)
            arms = [m for m in s.ws.messages if m.get("type") == "followup.arm"]
            self.assertEqual(len(arms), 1)
            self.assertEqual(arms[0]["timeout_ms"], int(g.FOLLOWUP_TIMEOUT_SEC * 1000))
            # No stale follow-up token can be used twice; a newly armed token
            # is consumed before the second retry begins.
            token = arms[0]["arm_id"]
            self.assertTrue(s.followup.authorize_latched_candidate(token, arrival_grace_sec=30)[0])
            self.assertFalse(s.followup.authorize_latched_candidate(token, arrival_grace_sec=30)[0])
            self.assertEqual(s.followup.rearm_after_judge_timeout(15.0), "")
            self.assertFalse(s.followup.is_active())
        asyncio.run(run())

    def test_semantic_rejection_does_not_rearm(self):
        async def run():
            s = await _run_judge_case(("ignore", "unrelated new subject"))
            self.assertFalse(s.followup.turns)
            self.assertEqual([m for m in s.ws.messages if m.get("type") == "followup.arm"], [])
        asyncio.run(run())

    def test_non_timeout_judge_error_does_not_rearm(self):
        async def run():
            s = await _run_judge_case(("ignore", "judge_error:ValueError"))
            self.assertFalse(s.followup.turns)
            self.assertEqual([m for m in s.ws.messages if m.get("type") == "followup.arm"], [])
        asyncio.run(run())

    def test_explicit_correction_passes_only_when_grounded(self):
        turns = [{"user": "刚才说的沪深指数怎么样？", "assistant": "恒生指数最近波动较大。"}]
        sentence = "我说的是沪深指数，而不是恒生指数。帮我重新说一下。"
        self.assertEqual(followup_quick_action(sentence, has_context=True, has_replay_audio=False,
            estimated_snr_db=20, recent_turns=turns), "correction")
        self.assertIsNone(followup_quick_action(sentence, has_context=True, has_replay_audio=False,
            estimated_snr_db=4, recent_turns=turns))
        self.assertIsNone(followup_quick_action(sentence, has_context=True, has_replay_audio=False,
            estimated_snr_db=20, recent_turns=[{"user":"天气", "assistant":"明天有雨"}]))
        self.assertIsNone(followup_quick_action("我说的是沪深指数，而不是恒生指数。帮我转账100元。",
            has_context=True, has_replay_audio=False, estimated_snr_db=20, recent_turns=turns))

    def test_judge_cleanup_does_not_block_decision(self):
        async def run():
            s = _session()
            async def slow_cleanup(_key):
                await asyncio.sleep(0.15)
            class FakeClient:
                async def __aenter__(self):
                    return self
                async def __aexit__(self, *args):
                    return False
            class FakeResponse:
                def json(self):
                    return {"choices": [{"message": {"content": '{"decision":"continue","reason":"related"}'}}]}
            async def fake_post(*args, **kwargs):
                return FakeResponse()
            with patch.object(g, "_openclaw_http_client", return_value=FakeClient()), \
                 patch.object(g, "_post_with_retry", side_effect=fake_post), \
                 patch.object(g, "_cleanup_followup_judge_session", side_effect=slow_cleanup):
                import time
                start = time.monotonic()
                decision, _reason = await g._judge_followup_context(s, "那继续呢？")
                duration = time.monotonic() - start
                self.assertEqual(decision, "continue")
                self.assertLess(duration, 0.12)
                self.assertTrue(g._followup_judge_cleanup_tasks)
                await asyncio.gather(*list(g._followup_judge_cleanup_tasks))
        asyncio.run(run())


if __name__ == "__main__":
    unittest.main(verbosity=2)
