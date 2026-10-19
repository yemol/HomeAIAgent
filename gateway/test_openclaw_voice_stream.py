"""Offline contract tests for opt-in OpenClaw -> Vivian speech streaming."""
import asyncio
import json
import unittest

from openclaw_voice_stream import SentenceBuffer, StreamVoiceError, iter_chat_text, process_streamed_voice, join_pcm_smooth


def lines(*deltas, finish='stop', done=True):
    out = []
    for delta in deltas:
        out.extend(["data: " + json.dumps({"choices": [{"index": 0, "delta": {"content": delta}}]}), ""])
    out.extend(["data: " + json.dumps({"choices": [{"index": 0, "delta": {}, "finish_reason": finish}]}), ""])
    if done:
        out.extend(["data: [DONE]", ""])
    return out


async def alines(seq, delay=0):
    for s in seq:
        if delay:
            await asyncio.sleep(delay)
        yield s


class BufferTests(unittest.TestCase):
    def test_sentence_cross_chunk(self):
        s = SentenceBuffer()
        self.assertEqual(s.feed('今天真'), [])
        self.assertEqual(s.feed('不错！接下来'), ['今天真不错！'])
        self.assertEqual(s.finish(), '接下来')

    def test_comma_requires_long_phrase(self):
        s = SentenceBuffer(comma_chars=8)
        self.assertEqual(s.feed('好，下一句话已经很长，'), ['好，下一句话已经很长，'])

    def test_whitespace(self):
        s = SentenceBuffer()
        self.assertEqual(s.feed('  \n你好。'), ['你好。'])
        self.assertEqual(s.finish(), '')


class SseTests(unittest.IsolatedAsyncioTestCase):
    async def collect(self, seq):
        return [x async for x in iter_chat_text(alines(seq))]

    async def test_normal(self):
        self.assertEqual(await self.collect(lines('你好', '世界。')), ['你好', '世界。'])

    async def test_missing_done(self):
        with self.assertRaises(StreamVoiceError):
            await self.collect(lines('你好。', done=False))

    async def test_length_rejected(self):
        with self.assertRaises(StreamVoiceError):
            await self.collect(lines('你好。', finish='length'))

    async def test_toolcall_rejected(self):
        msg = json.dumps({'choices': [{'index': 0, 'delta': {'tool_calls': [{'index': 0}]}}]})
        with self.assertRaises(StreamVoiceError):
            await self.collect(['data: ' + msg, '', 'data: [DONE]', ''])

    async def test_error_rejected(self):
        with self.assertRaises(StreamVoiceError):
            await self.collect(['event: error', 'data: {"error": "failure"}', '', 'data: [DONE]', ''])

    async def test_commentary_ignored(self):
        msg = json.dumps({'choices': [{'index': 0, 'delta': {'reasoning_content': 'hidden', 'content': '你好。'}}]})
        self.assertEqual(await self.collect(['data: '+msg, '', *lines('', finish='stop')[-4:]]), ['你好。'])

    async def test_empty_rejected(self):
        with self.assertRaises(StreamVoiceError):
            await self.collect(lines())

    async def test_no_finish_rejected(self):
        with self.assertRaises(StreamVoiceError):
            await self.collect(['data: {"choices": [{"delta":{"content":"你好。"}}]}', '', 'data: [DONE]', ''])


class PipelineTests(unittest.IsolatedAsyncioTestCase):
    async def test_smooth_mode_sends_one_reply_level_playback(self):
        spoken=[]
        synthesis=[]
        async def synth(text):
            synthesis.append(text)
            await asyncio.sleep(.001)
            return b'\x10\x27' * len(text), 24000
        async def play(pcm,rate,first): spoken.append((pcm,rate,first))
        result=await process_streamed_voice(
            alines(lines('第一句话。', '第二句话。', '第三句话。', '第四句话。', '第五句话。', '第六句话。')),
            synth,play,playback_mode='smooth',smooth_group_chars=20,
        )
        self.assertEqual(len(spoken),1)
        self.assertTrue(spoken[0][2])
        self.assertEqual(result.playback_sequences,1)
        self.assertEqual(result.full_text,'第一句话。第二句话。第三句话。第四句话。第五句话。第六句话。')
        self.assertGreaterEqual(result.phrase_count,1)
        self.assertEqual(b''.join(b'\x10\x27' * len(x) for x in synthesis),result.pcm)

    async def test_smooth_audio_is_not_played_before_valid_done(self):
        played=[]
        async def synth(text): return b'12',24000
        async def play(pcm,rate,first): played.append(pcm)
        with self.assertRaises(StreamVoiceError):
            await process_streamed_voice(
                alines(lines('第一句话。', '第二句话。',done=False)),
                synth,play,playback_mode='smooth',smooth_group_chars=20,
            )
        self.assertEqual(played,[])

    async def test_smooth_model_and_synthesis_overlap(self):
        events=[]
        async def delayed_sse():
            for s in lines('这是前面的一部分内容已经足够合成一句呀。')[:2]:
                yield s
            await asyncio.sleep(.025)
            for s in lines('最后再说一句。'):
                yield s
        async def synth(text):
            events.append('synth:'+text)
            return b'12',24000
        async def play(pcm,rate,first): events.append('play')
        result=await process_streamed_voice(delayed_sse(),synth,play,
              playback_mode='smooth',smooth_group_chars=20)
        self.assertGreater(result.model_done_ms,result.first_pcm_ms)
        self.assertLess(events.index('synth:这是前面的一部分内容已经足够合成一句呀。'), events.index('play'))

    async def test_smooth_stream_error_never_plays_partial(self):
        played=[]
        async def synth(text): return b'12',24000
        async def play(pcm,rate,first): played.append(pcm)
        with self.assertRaises(StreamVoiceError):
            await process_streamed_voice(
                alines(lines('第一句话很长很长很长很长。',finish='length')),
                synth,play,playback_mode='smooth',smooth_group_chars=20,
            )
        self.assertEqual(played,[])

    async def test_smooth_join_removes_long_silence_keeps_natural_pause(self):
        import struct
        tone=struct.pack('<h',2200)*2400
        quiet=struct.pack('<h',0)
        a=tone + quiet*(24000//2)
        b=quiet*(24000//3) + tone
        merged=join_pcm_smooth([a,b])
        self.assertLess(len(merged),len(a)+len(b)-10000)
        self.assertGreaterEqual(len(merged),len(tone)*2+2000)
        self.assertTrue(merged.startswith(tone))
        self.assertTrue(merged.endswith(tone))

    async def test_smooth_short_text_single_tts_and_no_trim(self):
        pcm=b'\x00\x00'*500
        self.assertEqual(join_pcm_smooth([pcm]),pcm)
        played=[]
        async def synth(t):return pcm,24000
        async def play(a,b,c):played.append(a)
        result=await process_streamed_voice(
            alines(lines('好的。')),synth,play,playback_mode='smooth'
        )
        self.assertEqual(result.phrase_count,1)
        self.assertEqual(played,[pcm])

    async def test_plays_in_order_and_full_text(self):
        played = []
        async def synth(s): return s.encode('utf-8') + b'0', 24000
        async def play(b, rate, first): played.append((b, first))
        result = await process_streamed_voice(alines(lines('你好。', '我是逐光。')), synth, play)
        self.assertEqual(result.spoken_text, '你好。我是逐光。')
        self.assertEqual(len(played), 2)
        self.assertEqual([v[1] for v in played], [True, False])
        self.assertEqual(result.phrase_count, 2)

    async def test_tts_can_overlap_previous_playback(self):
        events=[]
        async def synth(s):
            events.append('tts:'+s)
            return b'12',24000
        async def play(pcm, rate, first):
            if first:
                await asyncio.sleep(.04)
            events.append('played')
        await process_streamed_voice(alines(lines('第一句。', '第二句。')),synth,play)
        self.assertLess(events.index('tts:第二句。'), events.index('played'))

    async def test_no_retry_on_stream_error(self):
        count=0
        async def synth(s):
            nonlocal count
            count+=1
            return b'12',24000
        async def play(b, r, f): pass
        with self.assertRaises(StreamVoiceError):
            await process_streamed_voice(alines(lines('你好。',done=False)),synth,play)
        self.assertLessEqual(count,1)

    async def test_pcm_rate_refused(self):
        async def synth(s): return b'12',16000
        async def play(b,r,f): pass
        with self.assertRaises(StreamVoiceError):
            await process_streamed_voice(alines(lines('你好。')),synth,play)

    async def test_playback_fail_cancels(self):
        async def synth(s): return b'12',24000
        async def play(b,r,f): raise OSError('speaker lost')
        with self.assertRaises(OSError):
            await asyncio.wait_for(process_streamed_voice(alines(lines('你好。')),synth,play),1)

    async def test_clip_to_user_max(self):
        spoken=[]
        async def synth(s):
            spoken.append(s)
            return b'12',24000
        async def play(b,r,f): pass
        result=await process_streamed_voice(alines(lines('你好。再来一个更长的句子。')),synth,play,max_chars=6)
        self.assertEqual(result.spoken_text, '你好。再来一。')
        self.assertEqual(''.join(spoken),result.spoken_text)
        self.assertEqual(result.full_text,'你好。再来一个更长的句子。')

    async def test_empty_stream_produces_no_audio(self):
        async def synth(s): raise AssertionError('must not synthesize')
        async def play(b,r,f): raise AssertionError('must not play')
        with self.assertRaises(StreamVoiceError):
            await process_streamed_voice(alines(lines()),synth,play)

    async def test_cancel_propagates(self):
        async def slow_lines():
            for line in lines('你好。'):
                yield line
            while True:
                await asyncio.sleep(5)
        async def synth(s): return b'12',24000
        async def play(b,r,f): await asyncio.sleep(5)
        task=asyncio.create_task(process_streamed_voice(slow_lines(),synth,play))
        await asyncio.sleep(.01)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task


if __name__ == '__main__':
    unittest.main()
