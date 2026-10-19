"""R3: no-device dynamic network-speaker PCM integration tests."""
import asyncio
import json
import unittest
from unittest.mock import patch

import companion_gateway as gw
from core.session import ClientSession
from openclaw_voice_stream import iter_continuous_pcm_blocks, process_streamed_voice


def lines(*chunks, valid=True):
    for text in chunks:
        yield 'data: ' + json.dumps({'choices': [{'index': 0, 'delta': {'content': text}}]})
        yield ''
    yield 'data: ' + json.dumps({'choices': [{'index': 0, 'delta': {}, 'finish_reason': 'stop' if valid else 'length'}]})
    yield ''
    yield 'data: [DONE]'
    yield ''


async def fake_sse(chunks, *, first_delay=0):
    for i, item in enumerate(lines(*chunks)):
        if first_delay and i == 2:
            await asyncio.sleep(first_delay)
        yield item


async def make_pcm_parts(*lengths):
    for num in lengths:
        yield (b'\x10\x27' * num, 24000)


class StreamingSegmentTests(unittest.IsolatedAsyncioTestCase):
    async def test_split_and_preserve_pcm(self):
        blocks = [p async for p in iter_continuous_pcm_blocks(
            make_pcm_parts(50000, 50000), segment_seconds=1.0, retain_ms=200,
        )]
        self.assertTrue(all(0 < len(p) <= 48000 for p in blocks))
        self.assertEqual(sum(len(x) for x in blocks), 200000)

    async def test_bad_pcm_rate_refused(self):
        async def wrong():
            yield b'\x00\x00', 16000
        with self.assertRaisesRegex(Exception, 'invalid Vivian PCM'):
            _ = [x async for x in iter_continuous_pcm_blocks(wrong())]

    async def test_concurrent_model_and_play(self):
        events = []
        async def slow_sse():
            for s in list(lines('第一段回答已经完成，现在可以合成和播放这段语音。'))[:2]:
                yield s
            await asyncio.sleep(.025)
            for s in lines('这是最后一段，模型到现在才完成。'):
                yield s
        async def synth(text):
            events.append(('synth', text))
            return b'\x11\x00' * 24000 * 4, 24000
        async def unavailable_play(pcm, rate, first):
            self.fail('legacy playback called')
        async def play_stream(parts, started):
            async for p, rate in parts:
                events.append(('part', len(p)))
                started()
        result = await process_streamed_voice(
            slow_sse(), synth, unavailable_play, playback_mode='continuous',
            smooth_group_chars=20, play_continuous=play_stream,
        )
        self.assertEqual(result.playback_sequences, 1)
        self.assertLess(result.first_play_submit_ms, result.model_done_ms)
        self.assertGreaterEqual(result.phrase_count, 2)
        self.assertGreater(len(result.pcm), 0)


class GatewayDynamicTests(unittest.IsolatedAsyncioTestCase):
    async def test_two_prefill_dynamic_final_and_single_done(self):
        actions = []
        sink = ClientSession(ws=object(), device_id='speaker-network-01', device_role='speaker', parent_device_id='homeai-agent-main-01')
        source = ClientSession(ws=object(), device_id='homeai-agent-main-01')
        started = []
        async def send(session, pcm, rate, *, index, total, **kw):
            self.assertIs(session, sink)
            self.assertEqual(rate, 24000)
            actions.append(('send', index, total, len(pcm)))
        async def wait(session, wanted, timeout):
            actions.append(('wait', wanted))
            if wanted == 'slot':
                sink.playback_slot_ready_event.set()
            elif wanted == 'done':
                sink.playback_done_event.set()
        async def state(ws, state):
            actions.append(('state', state))
        with (patch.object(gw,'_send_pcm_segment',send),
              patch.object(gw,'_wait_tts_event',wait),
              patch.object(gw,'send_state',state)):
            result = await gw._send_dynamic_voice_pcm(
                source,sink,make_pcm_parts(24000*8,24000*8), lambda: started.append(1),
            )
        self.assertIs(result, sink)
        self.assertEqual(len(started), 1)
        self.assertEqual(actions[-1], ('wait','done'))
        self.assertEqual([a[1] for a in actions if a[0]=='send'],list(range(1,len([a for a in actions if a[0]=='send'])+1)))
        sends = [a for a in actions if a[0]=='send']
        self.assertTrue(all(x[2] == gw.AMBIENT_STREAM_TOTAL_SENTINEL for x in sends[:-1]))
        self.assertEqual(sends[-1][2], sends[-1][1])
        self.assertFalse(sink.playback_sequence_active)
        self.assertTrue(any(a[0]=='wait' and a[1]=='slot' for a in actions))
        self.assertTrue(actions.index(('wait','slot')) > actions.index(('send',2,gw.AMBIENT_STREAM_TOTAL_SENTINEL,sends[1][3])))

    async def test_short_answer_still_prefills_two_segments(self):
        sends=[]
        sink=ClientSession(ws=object(), device_id='speaker-network-01',device_role='speaker')
        source=ClientSession(ws=object(),device_id='homeai-agent-main-01')
        async def send(session,pcm,rate,*,index,total,**kw):
            sends.append((index,total,len(pcm)))
        async def wait(session,wanted,timeout):
            if wanted == 'slot': sink.playback_slot_ready_event.set()
            if wanted == 'done': sink.playback_done_event.set()
        with (patch.object(gw,'_send_pcm_segment',send),patch.object(gw,'_wait_tts_event',wait),
              patch.object(gw,'send_state',noop)):
            await gw._send_dynamic_voice_pcm(source,sink,make_pcm_parts(2400),lambda:None)
        self.assertEqual(len(sends),3)
        self.assertTrue(all(x[2]>0 for x in sends))
        self.assertEqual(sends[-1][1],sends[-1][0])

    async def test_sender_failure_clears_playback_active(self):
        sink=ClientSession(ws=object(),device_id='speaker-network-01',device_role='speaker')
        source=ClientSession(ws=object(),device_id='homeai-agent-main-01')
        async def bad_send(*a,**kw):
            raise ConnectionError('remote dropped')
        with patch.object(gw,'_send_pcm_segment',bad_send), patch.object(gw,'send_state',noop):
            with self.assertRaises(ConnectionError):
                await gw._send_dynamic_voice_pcm(source,sink,make_pcm_parts(24000*8),lambda:None)
        self.assertFalse(sink.playback_sequence_active)

async def noop(*args,**kwargs):
    pass

class SSEGatewayDynamicIntegration(unittest.IsolatedAsyncioTestCase):
    async def test_http_sse_voice_routes_dynamic_only_once(self):
        import httpx
        from contextlib import asynccontextmanager
        from unittest.mock import patch
        class FakeSSE(httpx.AsyncByteStream):
            async def __aiter__(self):
                yield ('data: '+json.dumps({'choices':[{'index':0,'delta':{'content':'你好，这是一段足够长的自然语言用来提前合成整组音频。'}}]})+'\n\n').encode()
                await asyncio.sleep(.01)
                yield ('data: '+json.dumps({'choices':[{'index':0,'delta':{'content':'第二组回答仍在输出，音频应该继续补充到同一个播放序列。'}}]})+'\n\n').encode()
                yield b'data: {"choices":[{"index":0,"delta":{},"finish_reason":"stop"}]}\n\n'
                yield b'data: [DONE]\n\n'
        def http_client(t):
            def responder(req):
                self.assertIs(json.loads(req.content)['stream'],True)
                return httpx.Response(200,headers={'Content-Type':'text/event-stream'},stream=FakeSSE())
            return httpx.AsyncClient(transport=httpx.MockTransport(responder))
        @asynccontextmanager
        async def fake_batch(c): yield object()
        async def fake_tts(phrase, config, client=None): return b'\x10\x27'*24000*10, 24000
        events=[]
        async def fake_send(sess,pcm,rate,*,index,total,**kwargs): events.append((index,total,len(pcm)))
        async def fake_wait(sess,what,timeout):
            if what=='slot': speaker.playback_slot_ready_event.set()
            if what=='done': speaker.playback_done_event.set()
        speaker=ClientSession(ws=object(),device_id='speaker-network-01',device_role='speaker', parent_device_id='homeai-agent-main-01')
        source=ClientSession(ws=object(),device_id='homeai-agent-main-01')
        with (patch.object(gw,'OPENCLAW_VOICE_DYNAMIC_PLAYBACK',True),
              patch.object(gw,'_openclaw_http_client',http_client),
              patch.object(gw,'voice_edge_tts_batch_client',fake_batch),
              patch.object(gw,'voice_edge_tts_piece_pcm',fake_tts),
              patch.object(gw,'_select_audio_sink',lambda s:speaker),
              patch.object(gw,'_audio_output_mode_for_device',lambda d:'network'),
              patch.object(gw,'_send_pcm_segment',fake_send),
              patch.object(gw,'_wait_tts_event',fake_wait),
              patch.object(gw,'send_state',noop),
              patch.object(gw,'_notification_target_for_user',lambda u:None),
              patch.object(gw,'build_agent_prompt',lambda t,c,device_id:t),
              patch.object(gw,'enrich_info_context',lambda c:c)):
            answer,sink,pcm,rate,stats=await gw.openclaw_stream_and_speak(source,'你好',{})
        self.assertIs(sink,speaker)
        self.assertEqual(rate,24000)
        self.assertTrue(len(pcm)>0)
        self.assertGreaterEqual(len(events),3)
        self.assertEqual(events[-1][1], events[-1][0])
        self.assertTrue(all(e[1]==gw.AMBIENT_STREAM_TOTAL_SENTINEL for e in events[:-1]))
        self.assertGreaterEqual(stats['first_play_submit_ms'],0)

if __name__ == '__main__':
    unittest.main()
