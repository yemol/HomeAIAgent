"""R3.1b: natural conversation stays opt-in; hardware arm and voice route preserved."""
import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).parent
sys.path.insert(0, str(ROOT))
from context.natural_dialog import NaturalDialogState, natural_dialog_intent, natural_dialog_voice_quality
from context.followup import FollowUpState


class NaturalDialogTests(unittest.TestCase):
    def test_explicit_activation_variations(self):
        for transcript in ("逐光，开启连续对话模式。", "我们开始连续对话", "逐光同学进入长对话模式", "开启自然对话模式"):
            with self.subTest(transcript=transcript):
                self.assertEqual(natural_dialog_intent(transcript, active=False), "start")

    def test_disallows_incidental_mentions(self):
        self.assertIsNone(natural_dialog_intent("你觉得连续对话模式有用吗", active=False))
        self.assertIsNone(natural_dialog_intent("帮我介绍一下连续对话模式", active=False))
        self.assertIsNone(natural_dialog_intent("今天有哪些游戏值得推", active=False))

    def test_explicit_end_only_while_active(self):
        self.assertIsNone(natural_dialog_intent("结束连续对话", active=False))
        for phrase in ("退出连续对话模式", "逐光，结束长对话", "停止连续对话"):
            self.assertEqual(natural_dialog_intent(phrase, active=True), "stop")

    def test_weak_noise_rejected_real_speech_passes(self):
        self.assertFalse(natural_dialog_voice_quality("我。", 2.3))
        self.assertFalse(natural_dialog_voice_quality("我。", 28.0))
        self.assertFalse(natural_dialog_voice_quality("这段话非常完整", 3.0))
        self.assertTrue(natural_dialog_voice_quality("并不是说这一类的不用推，而是要看具体特色", 26.5))
        self.assertTrue(natural_dialog_voice_quality("是的", 18))
        self.assertFalse(natural_dialog_voice_quality("嗯", 25))

    def test_expiration_and_explicit_stop(self):
        state = NaturalDialogState()
        self.assertFalse(state.is_active(now=1))
        state.start(3600, now=500)
        self.assertTrue(state.is_active(now=500 + 3000))
        self.assertFalse(state.is_active(now=500 + 3600))
        self.assertEqual(state.last_reason, "maximum_duration")
        state.start(1000, now=1)
        state.stop("user_stop")
        self.assertFalse(state.is_active(now=3))

    def test_short_noise_retry_bounded_and_reset(self):
        state = NaturalDialogState()
        state.start(3600)
        self.assertTrue(state.noise_retry())
        state.accepted_turn()
        self.assertTrue(state.noise_retry())
        self.assertTrue(state.noise_retry())
        self.assertFalse(state.noise_retry())
        self.assertFalse(state.is_active())

    def test_long_chain_rolling_context_not_hard_cap(self):
        follow = FollowUpState()
        for i in range(45):
            follow.record_turn(f"用户{i}", f"逐光{i}")
        self.assertEqual(len(follow.turns), 4)
        self.assertEqual(follow.turns[-1].user, "用户44")
        self.assertTrue(follow.arm(30))
        incoming = follow.arm_id
        matched, _ = follow.authorize_latched_candidate(incoming, arrival_grace_sec=30)
        self.assertTrue(matched)
        follow.record_turn("新问题", "新回答")
        self.assertTrue(follow.arm(30))
        self.assertNotEqual(follow.arm_id, incoming)

    def test_no_old_tokens_after_rearm(self):
        follow = FollowUpState()
        follow.record_turn("你好", "你好")
        old = follow.arm(30)
        follow.close_window("candidate")
        newest = follow.arm(30)
        self.assertNotEqual(old, newest)
        ok, reason = follow.authorize_latched_candidate(old, arrival_grace_sec=30)
        self.assertFalse(ok)
        self.assertEqual(reason, "arm_id_mismatch")

    def test_gateway_wiring_and_voice_security(self):
        gateway = (ROOT / "companion_gateway.py").read_text(encoding="utf8")
        self.assertIn("session.followup.authorize_latched_candidate(", gateway)
        self.assertIn("session.device_id == HOMEAI_PRIMARY_DEVICE_ID", gateway)
        self.assertIn('"natural_dialog_opt_in"', gateway)
        self.assertIn('"natural_dialog_low_quality"', gateway)
        self.assertIn('"natural_dialog_user_stop"', gateway)
        self.assertIn('"type": "followup.arm"', gateway)
        self.assertIn("await openclaw_stream_and_speak", gateway)
        self.assertIn("NATURAL_DIALOG_LISTEN_SEC", gateway)
        self.assertIn("NATURAL_DIALOG_MAX_SEC", gateway)
        self.assertIn('"judge_timeout_retry_exhausted"', gateway)


if __name__ == "__main__":
    unittest.main()
