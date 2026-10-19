#!/usr/bin/env python3
"""R2 offline TTS optimization tests: bounded cache, protocol, reuse, metrics."""
from __future__ import annotations
import asyncio
from contextlib import redirect_stdout
from dataclasses import replace
import io
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch
import wave

import httpx
import voice_edge_tts as ve


def audio_wav(frames=8000):
    out = io.BytesIO()
    with wave.open(out, 'wb') as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(24000)
        w.writeframes(b'\x02\x00' * frames)
    return out.getvalue()


class PerformanceR2Tests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        path = Path(temp.name) / 'token'
        path.write_text('non-secret-fixture-0123456789012345678901234', encoding='utf8')
        path.chmod(0o600)
        self.cfg = ve.VoiceEdgeSettings(base_url='http://127.0.0.1:18791', token_file=path,
                                         tts_cache_max_bytes=32000, tts_cache_ttl_sec=600,
                                         tts_cache_max_chars=28)
        ve._TTS_CACHE.clear()
        ve._TTS_CACHE_BYTES = 0

    def _run_fake(self, func, on_request=None):
        reqs = []
        def handler(request):
            reqs.append(request)
            if on_request is not None:
                on_request(request)
            return httpx.Response(200,
                headers={'Content-Type':'audio/wav','X-Voice-Used':'vivian'},
                content=audio_wav())
        client = httpx.AsyncClient(transport=httpx.MockTransport(handler),trust_env=False)
        try:
            return asyncio.run(func(client)),reqs
        finally:
            asyncio.run(client.aclose())

    def test_repeated_phrase_pcm_cache_skips_network(self):
        async def two(client):
            first = await ve.voice_edge_tts_piece_pcm('你好。', self.cfg, client=client)
            second = await ve.voice_edge_tts_piece_pcm('你好。', self.cfg, client=client)
            return first, second
        (first, second),reqs=self._run_fake(two)
        self.assertEqual(first,second)
        self.assertEqual(first[1],24000)
        self.assertEqual(len(reqs),1)
        self.assertLessEqual(ve._TTS_CACHE_BYTES, self.cfg.tts_cache_max_bytes)

    def test_long_and_numeric_phrases_bypass_cache(self):
        async def two(client):
            for _ in range(2):
                await ve.voice_edge_tts_piece_pcm('这是一个明显超过二十八个字符缓存上限的完整语音片段，现在需要从本地模型重新生成。', self.cfg, client=client)
                await ve.voice_edge_tts_piece_pcm('你的验证码是1234。', self.cfg, client=client)
        _,reqs=self._run_fake(two)
        self.assertEqual(len(reqs),4)

    def test_cache_eviction_bounded_lru(self):
        cfg=replace(self.cfg, tts_cache_max_bytes=17000)
        async def three(client):
            for txt in ('你好','好的','你好'):
                await ve.voice_edge_tts_piece_pcm(txt,cfg,client=client)
        _,reqs=self._run_fake(three)
        self.assertEqual(len(reqs),3) # single item fits, second evicts first
        self.assertLessEqual(ve._TTS_CACHE_BYTES,17000)

    def test_cache_expired_requires_regeneration(self):
        async def first(client):
            await ve.voice_edge_tts_piece_pcm('明白。',self.cfg,client=client)
            key=ve._tts_cache_key('明白。',self.cfg)
            with ve._TTS_CACHE_LOCK:
                data,_=ve._TTS_CACHE[key]
                ve._TTS_CACHE[key]=(data,0.0)
            await ve.voice_edge_tts_piece_pcm('明白。',self.cfg,client=client)
        _, reqs=self._run_fake(first)
        self.assertEqual(len(reqs),2)

    def test_cache_can_be_disabled(self):
        cfg=replace(self.cfg, tts_cache_max_bytes=0)
        async def two(client):
            for _ in range(2):
                await ve.voice_edge_tts_piece_pcm('你好',cfg,client=client)
        _,reqs=self._run_fake(two)
        self.assertEqual(len(reqs),2)

    def test_cache_does_not_bypass_token_validation(self):
        async def two(client):
            await ve.voice_edge_tts_piece_pcm('你好', self.cfg, client=client)
            self.cfg.token_file.chmod(0o644)
            try:
                await ve.voice_edge_tts_piece_pcm('你好', self.cfg, client=client)
            except ve.VoiceEdgeError:
                return True
            return False
        flag,reqs=self._run_fake(two)
        self.assertTrue(flag)
        self.assertEqual(len(reqs),1)

    def test_header_wrong_voice_rejected_without_caching(self):
        def bad_handler(req):
            return httpx.Response(200,headers={'Content-Type':'audio/wav','X-Voice-Used':'piper'},content=audio_wav())
        async def one():
            async with httpx.AsyncClient(transport=httpx.MockTransport(bad_handler), trust_env=False) as client:
                await ve.voice_edge_tts_piece_pcm('我好', self.cfg, client=client)
        with self.assertRaisesRegex(ve.VoiceEdgeError,'音色'):
            asyncio.run(one())
        self.assertIsNone(ve._tts_cache_get(ve._tts_cache_key('我好',self.cfg)))

    def test_cache_does_not_write_to_filesystem(self):
        async def one(client):
            await ve.voice_edge_tts_piece_pcm('你好', self.cfg, client=client)
        self._run_fake(one)
        self.assertEqual([p.name for p in self.cfg.token_file.parent.iterdir()], ['token'])

    def test_measured_first_pcm_logging_no_voice_text(self):
        log=io.StringIO()
        cfg=replace(self.cfg, tts_cache_max_bytes=0)
        async def one(client):
            await ve.voice_edge_tts_piece_pcm('你好！',cfg,client=client)
        with redirect_stdout(log):
            self._run_fake(one)
        text=log.getvalue()
        self.assertIn('first_pcm_ms=',text)
        self.assertIn('full_phrase_ms=',text)
        self.assertIn('cache=miss',text)
        self.assertNotIn('你好！',text)
        self.assertNotIn(self.cfg.token_file.read_text(),text)

    def test_shared_client_allows_two_phrases(self):
        seen=[]
        def handler(request):
            seen.append(request.url.path)
            return httpx.Response(200,headers={'Content-Type':'audio/wav','X-Voice-Used':'vivian'},content=audio_wav())
        real_client=httpx.AsyncClient
        def factory(**kwargs):
            return real_client(transport=httpx.MockTransport(handler),**kwargs)
        async def batch():
            async with ve.voice_edge_tts_batch_client(replace(self.cfg,tts_cache_max_bytes=0)) as client:
                r1=await ve.voice_edge_tts_piece_pcm('第一句',replace(self.cfg,tts_cache_max_bytes=0),client=client)
                r2=await ve.voice_edge_tts_piece_pcm('第二句',replace(self.cfg,tts_cache_max_bytes=0),client=client)
            return r1[0]+r2[0]
        with patch.object(ve.httpx,'AsyncClient',side_effect=factory) as make_client:
            audio=asyncio.run(batch())
        self.assertEqual(make_client.call_count,1)
        self.assertEqual(seen,['/v1/tts/stream']*2)
        self.assertEqual(len(audio),2*8000*2)

if __name__=='__main__':
    unittest.main(verbosity=2)
