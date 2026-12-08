import asyncio, json, tempfile, unittest
from pathlib import Path
from dataclasses import replace
from unittest.mock import patch
import httpx
import voice_edge_tts as ve

class YueGatewayTests(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory();self.addCleanup(t.cleanup)
        token=Path(t.name)/'token';token.write_text('A'*40);token.chmod(0o600)
        self.cfg=ve.VoiceEdgeSettings(base_url='http://127.0.0.1:18791',token_file=token,voice='yue')
        ve._TTS_CACHE.clear();ve._TTS_CACHE_BYTES=0
    def test_stream_and_cache_voice_separation(self):
        requests=[]
        def handler(req):
            voice=json.loads(req.content)['voice'];requests.append(voice)
            return httpx.Response(200,headers={'Content-Type':'application/octet-stream','X-Voice-Used':voice,'X-Audio-Encoding':'pcm_s16le','X-Audio-Rate':'24000','X-Audio-Channels':'1'},content=(b'\x01\x00' if voice=='yue' else b'\x02\x00')*800)
        async def run():
            async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
                a=await ve.voice_edge_tts_piece_pcm('你好',self.cfg,client=c)
                b=await ve.voice_edge_tts_piece_pcm('你好',replace(self.cfg,voice='vivian'),client=c)
                d=await ve.voice_edge_tts_piece_pcm('你好',self.cfg,client=c)
                self.assertEqual(a,d);self.assertNotEqual(a,b);self.assertEqual(a[1],24000)
        asyncio.run(run());self.assertEqual(requests,['yue','vivian'])
    def test_reject_wrong_or_missing_voice(self):
        async def run():
            for voice in ('vivian',''):
                def handler(req):return httpx.Response(200,headers={'Content-Type':'application/octet-stream','X-Voice-Used':voice},content=b'\0\0'*20)
                async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
                    with self.assertRaises(ve.VoiceEdgeError):await ve.voice_edge_tts_piece_pcm('你好',self.cfg,client=c)
        asyncio.run(run())
    def test_health_mode(self):
        factory=httpx.AsyncClient
        for backend,voices,ok in [('apple',['yue','piper'],True),('resident',['vivian'],False),('apple',[],False)]:
            def make(**kw):return factory(transport=httpx.MockTransport(lambda r:httpx.Response(200,json={'ok':True,'backend':backend,'voices':voices})),**kw)
            with patch.object(httpx,'AsyncClient',side_effect=make):
                if ok:self.assertEqual(asyncio.run(ve.voice_edge_health(self.cfg))['backend'],'apple')
                else:
                    with self.assertRaises(ve.VoiceEdgeError):asyncio.run(ve.voice_edge_health(self.cfg))
    def test_wav_fallback_rejects_wrong_voice(self):
        async def run():
            def handler(req):
                if req.url.path.endswith('/stream'):return httpx.Response(404)
                return httpx.Response(200,headers={'X-Voice-Used':'vivian'},content=ve.pcm16_to_wav(b'\0\0'*100,24000))
            async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
                with self.assertRaises(ve.VoiceEdgeError):await ve.voice_edge_tts_piece_pcm('你好',replace(self.cfg,strict_stream=False),client=c)
        asyncio.run(run())
