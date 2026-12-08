"""R3.1c: no cumulative limit, while each no-wake opportunity remains finite."""
import asyncio
import unittest
from unittest.mock import patch, AsyncMock
from context.natural_dialog import NaturalDialogState
from context.followup import FollowUpState
import companion_gateway as g

class RollingConversationTest(unittest.TestCase):
    def test_no_cumulative_limit_after_hours(self):
        state = NaturalDialogState()
        state.start(0, now=100)
        for hours in (1, 2, 12, 24, 72):
            self.assertTrue(state.is_active(now=100 + hours*3600))
        self.assertTrue(state.active)
        state.stop('user_stop')
        self.assertFalse(state.is_active(now=100 + 73*3600))

    def test_explicit_optional_cap_works(self):
        state = NaturalDialogState()
        state.start(900, now=100)
        self.assertTrue(state.is_active(now=999))
        self.assertFalse(state.is_active(now=1000))
        self.assertEqual(state.last_reason, 'maximum_duration')

    def test_one_time_token_per_turn_many_turns(self):
        state = NaturalDialogState()
        state.start(0, now=100)
        followup = FollowUpState()
        old = None
        for idx in range(120):
            followup.record_turn(f'question {idx}', f'answer {idx}')
            token = followup.arm(30)
            self.assertTrue(token)
            self.assertNotEqual(token, old)
            if old is not None:
                self.assertFalse(followup.authorize_latched_candidate(old, arrival_grace_sec=30)[0])
            self.assertTrue(followup.authorize_latched_candidate(token, arrival_grace_sec=30)[0])
            old = token
        self.assertEqual(len(followup.turns), 4)
        self.assertTrue(state.is_active(now=100+90*3600))

    def test_config_defaults_unlimited(self):
        # Existing user gateway.env can override: this assertion guards default.
        with patch.dict(g.os.environ, {'HOMEAI_NATURAL_DIALOG_MAX_SEC': '0'}):
            self.assertEqual(g.NATURAL_DIALOG_MAX_SEC, 0.0)
        self.assertEqual(g.NATURAL_DIALOG_LISTEN_SEC, 30.0)

if __name__ == '__main__':
    unittest.main()
