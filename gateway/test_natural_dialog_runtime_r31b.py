"""R3.1b voice end-to-end with only ASR/TTS/network edges mocked."""
from __future__ import annotations

import asyncio
import json
import unittest
from unittest.mock import AsyncMock, patch

import companion_gateway as g
from core.session import ClientSession


class FakeWS:
    def __init__(self):
        self.messages = []
    async def send(self, raw):
        self.messages.append(json.loads(raw))


def level(snr=25.0):
    return {"peak_dbfs": -3.0, "rms_dbfs": -12.0, "noise_dbfs": -35.0,
            "speech_dbfs": -10.0, "snr_db": snr, "clip_pct": 0.0}


class NaturalDialogRuntime(unittest.TestCase):
    def test_start_long_chat_context_judge_and_stop(self):
        async def run():
            ws = FakeWS()
            s = ClientSession(ws)
            s.device_id = g.HOMEAI_PRIMARY_DEVICE_ID
            s.ptt_trigger = "wake_word"
            s.audio = bytearray(b"\x01\x10" * 16000)
            async def fake_asr(_):
                return utterance[0], "voice_edge"
            async def fake_play(_session, _answer):
                return s, b"\x01\x03" * 48000, 24000, {"first_ready_ms": 1, "pieces": 1}
            async def fake_stream(_session, transcript, _context):
                self.assertEqual(transcript, utterance[0])
                return "好的，我会综合编辑价值来判断。", s, b"\x01\x03" * 48000, 24000, {
                    "first_ready_ms": 1, "pieces": 1, "model_done_ms": 100, "first_play_submit_ms": 200
                }
            utterance = ["逐光，开启连续对话模式。"]
            with patch.object(g, "transcribe_audio", side_effect=fake_asr), \
                 patch.object(g, "pcm_level_stats", side_effect=lambda _: level()), \
                 patch.object(g, "synthesize_and_play_local_speech", side_effect=fake_play) as tts, \
                 patch.object(g, "openclaw_stream_and_speak", side_effect=fake_stream) as streaming, \
                 patch.object(g, "_judge_followup_context", new_callable=AsyncMock, return_value=("continue", "same_task")) as judge, \
                 patch.object(g, "_apply_audio_output_voice_command", new_callable=AsyncMock, return_value=None), \
                 patch.object(g, "_apply_speaker_volume_voice_command", new_callable=AsyncMock, return_value=None), \
                 patch.object(g, "_apply_glass2_display_voice_command", new_callable=AsyncMock, return_value=None), \
                 patch.object(g, "_best_effort_write_bytes"), \
                 patch.object(g, "_best_effort_write_text"), \
                 patch.object(g, "FOLLOWUP_AUDIO_FENCE_SEC", 0), \
                 patch.object(g, "OPENCLAW_VOICE_INCREMENTAL", True):
                await g.process_utterance(s)
                self.assertTrue(s.natural_dialog.active)
                self.assertFalse(s.processing)
                self.assertEqual(tss := tts.await_count, 1)
                judge.assert_not_awaited()
                self.assertEqual(ws.messages[-2]["type"], "followup.arm")
                self.assertEqual(ws.messages[-2]["timeout_ms"], int(g.NATURAL_DIALOG_LISTEN_SEC * 1000))
                # Consume the one-shot token the same way ptt.start does.
                token1 = s.followup.arm_id
                self.assertTrue(s.followup.authorize_latched_candidate(token1, arrival_grace_sec=30)[0])
                s.ptt_trigger = "follow_up"
                s.followup_candidate_authorized = True
                s.audio = bytearray(b"\x01\x10" * 16000)
                utterance[0] = "并不是说这一类的不用推，而是如果没有特色就不要推，你要自己判断。"
                await g.process_utterance(s)
                self.assertEqual(streaming.await_count, 1)
                judge.assert_awaited_once()
                self.assertTrue(s.natural_dialog.active)
                self.assertEqual(len(s.followup.turns), 2)
                self.assertNotEqual(s.followup.arm_id, token1)
                token2 = s.followup.arm_id
                self.assertTrue(s.followup.authorize_latched_candidate(token2, arrival_grace_sec=30)[0])
                s.ptt_trigger = "follow_up"
                s.followup_candidate_authorized = True
                s.audio = bytearray(b"\x01\x10" * 16000)
                utterance[0] = "退出连续对话模式"
                arm_count = len([m for m in ws.messages if m.get("type") == "followup.arm"])
                await g.process_utterance(s)
                self.assertFalse(s.natural_dialog.active)
                self.assertFalse(s.followup.armed)
                self.assertEqual(arm_count, len([m for m in ws.messages if m.get("type") == "followup.arm"]))
                self.assertEqual(judge.await_count, 1)
                self.assertEqual(tts.await_count, 2)
                self.assertEqual(streaming.await_count, 1)
        asyncio.run(run())

    def test_opt_in_keeps_judge_for_normal_mode(self):
        async def run():
            ws = FakeWS()
            s = ClientSession(ws)
            s.ptt_trigger = "follow_up"
            s.followup_candidate_authorized = True
            s.followup.record_turn("你喜欢这个游戏吗", "我觉得还可以。")
            s.audio = bytearray(b"\x01\x10" * 16000)
            async def fake_asr(_):
                return "这种游戏为什么能火", "voice_edge"
            with patch.object(g, "transcribe_audio", side_effect=fake_asr), \
                 patch.object(g, "pcm_level_stats", side_effect=lambda _: level()), \
                 patch.object(g, "_judge_followup_context", new_callable=AsyncMock, return_value=("ignore", "unrelated")) as judge, \
                 patch.object(g, "_best_effort_write_bytes"), \
                 patch.object(g, "_best_effort_write_text"):
                await g.process_utterance(s)
                judge.assert_awaited_once()
                self.assertFalse(s.natural_dialog.active)
        asyncio.run(run())

    def test_noise_does_not_go_to_main_conversation(self):
        async def run():
            ws = FakeWS()
            s = ClientSession(ws)
            s.ptt_trigger = "follow_up"
            s.followup_candidate_authorized = True
            s.followup.record_turn("你好", "你好")
            s.natural_dialog.start(3600)
            s.audio = bytearray(b"\x01\x10" * 16000)
            async def fake_asr(_):
                return "我。", "voice_edge"
            with patch.object(g, "transcribe_audio", side_effect=fake_asr), \
                 patch.object(g, "pcm_level_stats", side_effect=lambda _: level(2.3)), \
                 patch.object(g, "_judge_followup_context", new_callable=AsyncMock) as judge, \
                 patch.object(g, "openclaw_stream_and_speak", new_callable=AsyncMock) as streaming, \
                 patch.object(g, "_best_effort_write_bytes"), \
                 patch.object(g, "_best_effort_write_text"):
                await g.process_utterance(s)
                judge.assert_not_awaited()
                streaming.assert_not_awaited()
                self.assertTrue(s.followup.armed)
                self.assertEqual(s.natural_dialog.noise_strikes, 1)
        asyncio.run(run())


if __name__ == "__main__":
    unittest.main()
