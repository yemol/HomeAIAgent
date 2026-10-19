"""Regression for R3 Python 3.9: builtin anext() was added only in 3.10."""
import ast
import asyncio
from pathlib import Path
import unittest
from unittest.mock import patch

import companion_gateway as gw
from core.session import ClientSession


async def pcm_parts(*sample_lengths):
    for length in sample_lengths:
        yield b'\x10\x27' * length, 24000


class R3Python39CompatibilityTests(unittest.IsolatedAsyncioTestCase):
    def test_gateway_is_python39_parseable_and_has_no_builtin_anext(self):
        source = Path(gw.__file__).read_text(encoding="utf-8")
        tree = ast.parse(source, feature_version=(3, 9))
        calls = [node for node in ast.walk(tree)
                 if isinstance(node, ast.Call)
                 and isinstance(node.func, ast.Name)
                 and node.func.id in {"anext", "aiter"}]
        self.assertEqual(calls, [], "Python 3.9 has no anext()/aiter() builtins")

    async def _run(self, lengths):
        actions=[]
        source=ClientSession(ws=object(), device_id="homeai-agent-main-01")
        speaker=ClientSession(ws=object(), device_id="speaker-network-01", device_role="speaker")
        first=[]

        async def send(sess, pcm, rate, *, index, total, **kw):
            self.assertIs(sess, speaker)
            self.assertEqual(rate, 24000)
            actions.append((index, total, len(pcm)))

        async def wait(sess, what, timeout):
            if what == "slot":
                speaker.playback_slot_ready_event.set()
            if what == "done":
                speaker.playback_done_event.set()

        async def state(*args):
            pass

        with (patch.object(gw, '_send_pcm_segment', send),
              patch.object(gw, '_wait_tts_event', wait),
              patch.object(gw, 'send_state', state)):
            result = await gw._send_dynamic_voice_pcm(
                source, speaker, pcm_parts(*lengths), lambda: first.append(1)
            )
        return result, speaker, actions, first

    async def test_multi_block_audio_with_dynamic_final_ack(self):
        result,speaker,actions,first=await self._run((24000 * 12,))
        self.assertIs(result,speaker)
        self.assertEqual(first,[1])
        self.assertGreaterEqual(len(actions),3)
        self.assertEqual(actions[-1][0],actions[-1][1])
        self.assertFalse(speaker.playback_sequence_active)

    async def test_short_audio_uses_two_prefill_slots(self):
        result,speaker,actions,first=await self._run((2400,))
        self.assertEqual(first,[1])
        self.assertEqual(len(actions),3)
        self.assertGreater(actions[0][2],0)
        self.assertGreater(actions[1][2],0)
        self.assertEqual(actions[-1][0],actions[-1][1])

    async def test_empty_audio_errors_clearly_without_replay(self):
        speaker=ClientSession(ws=object(), device_id='speaker-network-01', device_role='speaker')
        source=ClientSession(ws=object(), device_id='homeai-agent-main-01')
        with self.assertRaisesRegex(gw.StreamVoiceError, 'Vivian yielded no PCM'):
            await gw._send_dynamic_voice_pcm(source,speaker,pcm_parts(),lambda:None)
        self.assertFalse(speaker.playback_sequence_active)


if __name__ == '__main__':
    unittest.main()
