#!/usr/bin/env python3
"""Offline concurrency/order regression for native short-phrase pipeline."""
import ast
from contextlib import asynccontextmanager
import asyncio
from pathlib import Path
from types import SimpleNamespace
import time
import unittest

source = Path(__file__).with_name('companion_gateway.py').read_text(encoding='utf-8')
tree = ast.parse(source)
node = next(node for node in tree.body if isinstance(node, ast.AsyncFunctionDef) and node.name == 'synthesize_and_play_local_speech')
code = compile(ast.Module(body=[node], type_ignores=[]), '<voice-edge-short-phrase>', 'exec')

class NativePipelineTests(unittest.TestCase):
    def test_order_and_generation_overlaps_playback(self):
        events=[]
        chunks=['第一句，','第二句，','第三句。']
        sink=SimpleNamespace(device_id='speaker-test',audio_priority=100)
        source=SimpleNamespace(device_id='main-test',ws=object())
        async def fake_tts(text,cfg,*,client=None):
            events.append(('tts_start',text))
            await asyncio.sleep(.01)
            events.append(('tts_done',text))
            return text.encode('utf8'),24000
        async def fake_send(src,current,pcm,rate,**kwargs):
            sent=pcm.decode('utf8')
            events.append(('play_start',sent))
            await asyncio.sleep(.03)
            events.append(('play_done',sent))
            return current
        async def fake_state(ws,state): pass
        @asynccontextmanager
        async def fake_batch(cfg):
            yield object()
        env={
            'voice_edge_tts_batch_client':fake_batch,
            'TTS_PROVIDER':'voice_edge','TTS_FALLBACK':'none',
            'split_text_low_latency':lambda text,first,next_:chunks,
            '_select_audio_sink':lambda src:sink,
            '_audio_output_mode_for_device':lambda device_id:'network',
            'send_state':fake_state,'voice_edge_tts_piece_pcm':fake_tts,
            '_send_pcm_to_fixed_reply_sink':fake_send,
            'VOICE_EDGE_SETTINGS':SimpleNamespace(first_chunk_chars=28,stream_chunk_chars=48),
            'asyncio':asyncio,'time':time,'ClientSession':SimpleNamespace,
        }
        exec(code,env)
        _,pcm,rate,stats=asyncio.run(env['synthesize_and_play_local_speech'](source,''.join(chunks)))
        self.assertEqual(rate,24000)
        self.assertEqual(pcm,b''.join(x.encode('utf8') for x in chunks))
        self.assertEqual(stats['pieces'],3)
        self.assertLess(events.index(('tts_start',chunks[1])),events.index(('play_done',chunks[0])))
        self.assertLess(events.index(('tts_start',chunks[2])),events.index(('play_done',chunks[1])))
        self.assertEqual([v for k,v in events if k=='play_start'],chunks)

    def test_never_auto_cloud_fallback(self):
        env={
            'TTS_PROVIDER':'voice_edge','TTS_FALLBACK':'volcengine',
            'asyncio':asyncio,'time':time,
            'ClientSession':SimpleNamespace,
        }
        exec(code,env)
        with self.assertRaisesRegex(RuntimeError,'strict voice_edge'):
            asyncio.run(env['synthesize_and_play_local_speech'](object(),'测试'))

if __name__=='__main__':unittest.main(verbosity=2)
