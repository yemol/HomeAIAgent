"""No-network integration smoke for Gateway's opt-in streamed companion path."""
import asyncio
import json
import types
import unittest
from contextlib import asynccontextmanager
from unittest.mock import patch

import httpx
import companion_gateway as gw


def event(obj):
    return ('data: '+json.dumps(obj, ensure_ascii=False)+'\n\n').encode()


class FakeSSE(httpx.AsyncByteStream):
    async def __aiter__(self):
        yield event({'choices':[{'index':0,'delta':{'role':'assistant','content':''}}]})
        yield event({'choices':[{'index':0,'delta':{'content':'你好。'}}]})
        await asyncio.sleep(.005)
        yield event({'choices':[{'index':0,'delta':{'content':'这是第二句。'}}]})
        yield event({'choices':[{'index':0,'delta':{},'finish_reason':'stop'}]})
        yield b'data: [DONE]\n\n'


@asynccontextmanager
async def fake_tts_client(_settings):
    yield object()


class GatewayStreamIntegration(unittest.IsolatedAsyncioTestCase):
    async def test_companion_integration_does_not_duplicate_tts_or_break_route(self):
        sends=[]
        source=types.SimpleNamespace(device_id='main-test',openclaw_user='home-ai-agent:main',ws=object())
        def handler(request):
            body=json.loads(request.content.decode())
            self.assertIs(body['stream'], True)
            self.assertEqual(body['user'],'home-ai-agent:main')
            return httpx.Response(200, headers={'Content-Type':'text/event-stream'}, stream=FakeSSE())
        def client_factory(_timeout):
            return httpx.AsyncClient(transport=httpx.MockTransport(handler))
        async def tts_piece(phrase, settings, client=None):
            sends.append(('tts',phrase))
            return b'\x00\x00\x01\x00', 24000
        async def send_pcm(src,sink,pcm,rate,**opts):
            self.assertIs(sink,source)
            self.assertEqual(rate,24000)
            sends.append(('audio',pcm))
            return sink
        with (patch.object(gw,'_openclaw_http_client',client_factory),
              patch.object(gw,'voice_edge_tts_batch_client',fake_tts_client),
              patch.object(gw,'voice_edge_tts_piece_pcm',tts_piece),
              patch.object(gw,'_select_audio_sink',lambda s:s),
              patch.object(gw,'_audio_output_mode_for_device',lambda d:'local'),
              patch.object(gw,'_send_pcm_to_fixed_reply_sink',send_pcm),
              patch.object(gw,'_notification_target_for_user',lambda u:None),
              patch.object(gw,'build_agent_prompt',lambda txt,ctx,device_id:txt),
              patch.object(gw,'enrich_info_context',lambda ctx:ctx)):
            result = await gw.openclaw_stream_and_speak(source,'你好',{})
        answer,sink,pcm,rate,stats=result
        self.assertEqual(answer,'你好。这是第二句。')
        self.assertIs(sink,source)
        self.assertEqual(len(pcm),4)
        self.assertEqual(rate,24000)
        self.assertEqual(stats['pieces'],1)
        self.assertEqual([row[1] for row in sends if row[0] == 'tts'], ['你好。这是第二句。'])
        self.assertEqual(sum(row[0]=='audio' for row in sends),1)

    async def test_unexpected_nonsse_refused_without_second_agent_request(self):
        calls=[]
        source=types.SimpleNamespace(device_id='main-test',openclaw_user='home-ai-agent:main',ws=object())
        def handler(request):
            calls.append(request)
            return httpx.Response(200,text='{}',headers={'Content-Type':'application/json'})
        with (patch.object(gw,'_openclaw_http_client',lambda t:httpx.AsyncClient(transport=httpx.MockTransport(handler))),
              patch.object(gw,'_select_audio_sink',lambda s:s),
              patch.object(gw,'_audio_output_mode_for_device',lambda d:'local'),
              patch.object(gw,'_notification_target_for_user',lambda u:None),
              patch.object(gw,'build_agent_prompt',lambda txt,ctx,device_id:txt),
              patch.object(gw,'enrich_info_context',lambda ctx:ctx)):
            with self.assertRaises(gw.StreamVoiceError):
                await gw.openclaw_stream_and_speak(source,'你好',{})
        self.assertEqual(len(calls),1)


if __name__ == '__main__':
    unittest.main()
