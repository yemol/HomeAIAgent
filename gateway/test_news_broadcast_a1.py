"""Isolated tests: no external fetch, audio hardware, or user state."""
import asyncio
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch
from dataclasses import replace
import companion_gateway as g
from news_broadcast import NewsQueue, MAX_AGE, MAX_PENDING, MAX_ATTEMPTS
from core.session import ClientSession


def item(i, category='游戏', headline=None, url=None):
    return g.FeedItem(str(i), category, headline or f'新消息{i}', '资讯摘要。', source_url=url or f'https://example.com/{i}')


class QueueTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'news.json'
        self.q = NewsQueue(self.path)
        self.cats = {'game','finance'}

    def ingest(self, before, after, succeeded=('game','finance'), now=1000, enabled=None):
        return self.q.ingest(before, after, succeeded, '2026-12-08T12:00', self.cats if enabled is None else enabled, now)

    def test_delta_and_two_categories(self):
        a,b,c = item(1),item(2),item(3,'金融')
        self.assertEqual(self.ingest([a],[a,b,c]),2)
        self.assertEqual([r['category'] for r in self.q.eligible(self.cats,1000)],['game','finance'])
        self.assertEqual(self.ingest([a,b,c],[a,b,c],now=1001),0)

    def test_partial_failure_and_empty(self):
        self.assertEqual(self.ingest([], [item(1), item(2,'金融')], ('game',)),1)
        self.assertEqual(self.ingest([], [item(3)], ()),0)

    def test_same_article_new_id_and_updated_summary(self):
        a=item('a')
        self.ingest([], [a])
        self.assertEqual(self.ingest([], [replace(a,item_id='b'), replace(a,summary='更新')],now=1001),0)

    def test_completed_restart_and_crash_unknown(self):
        self.ingest([], [item(1),item(2)])
        a,b=self.q.eligible(self.cats,1000)
        self.q.transition(a,'playing',1000);self.q.transition(a,'completed',1000)
        self.q.transition(b,'playing',1000)
        q=NewsQueue(self.path)
        self.assertEqual({r['state'] for r in q.rows},{'completed','unknown'})
        self.assertEqual(q.eligible(self.cats,1001),[])
        self.assertEqual(q.ingest([], [item(1),item(2)],self.cats,'slot',self.cats,1002),0)

    def test_retry_backoff_and_limit(self):
        self.ingest([], [item(1)])
        r=self.q.rows[0]
        for n in range(MAX_ATTEMPTS):
            now=1000+120*n
            self.q.transition(r,'playing',now); self.q.transition(r,'failed',now)
            self.assertEqual(self.q.eligible(self.cats,now+119),[])
        self.assertEqual(self.q.eligible(self.cats,9999),[])

    def test_interruption_and_expiry(self):
        self.ingest([], [item(1)])
        r=self.q.rows[0];self.q.transition(r,'playing',1000);self.q.transition(r,'interrupted',1000)
        self.assertEqual(self.q.eligible(self.cats,1059),[])
        self.assertEqual(self.q.eligible(self.cats,1060),[r])
        self.assertEqual(self.q.eligible(self.cats,1000+MAX_AGE+1),[])

    def test_category_disabled_and_baseline_silent(self):
        self.assertEqual(self.ingest([item(1)], [item(1),item(2,'金融')],enabled={'game'}),0)
        self.assertEqual(self.ingest([], [item(2,'金融')],now=1001),0)

    def test_cap_and_no_duplicate_overflow(self):
        self.assertEqual(self.ingest([], [item(i) for i in range(MAX_PENDING+4)]),MAX_PENDING)
        self.assertEqual(self.ingest([], [item(MAX_PENDING+1)],now=1001),0)

    def test_write_failure_disables_dispatch(self):
        self.ingest([], [item(1)])
        with patch.object(self.q,'_save',side_effect=OSError('disk')):
            with self.assertRaises(OSError): self.q.transition(self.q.rows[0],'playing')
        self.assertEqual(self.q.eligible(self.cats,1001),[])


class GatewayTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.q=NewsQueue(Path(self.tmp.name)/'news.json')
        self.q.ingest([], [item(1),item(2,'金融')], {'game','finance'},'2026-12-08T12:00',{'game','finance'})
        self.src=ClientSession(ws=AsyncMock(), device_id=g.HOMEAI_PRIMARY_DEVICE_ID,hello_received=True,capabilities={'news_broadcast_v1':True})
        self.src.security.ready_sent=True; self.src.security.state='authenticated'
        self.sink=ClientSession(ws=AsyncMock(), device_id='network',device_role='speaker',parent_device_id=self.src.device_id,hello_received=True)
        self.sink.security.ready_sent=True;self.sink.security.state='authenticated'
        self.messages=[];self.spoken=[]
        async def send(ws, msg):
            self.messages.append(msg)
            if msg['type']=='news.begin':
                self.src.news_accepted=True;self.src.news_ready_event.set()
        async def speech(text,cfg):
            self.spoken.append(text); return b'\x00\x00'*20,24000
        self.play=AsyncMock()
        for k,v in {'NEWS_QUEUE':self.q,'NEWS_ENABLED':True,'NEWS_CATEGORIES':frozenset({'game','finance'}),'NEWS_DURING_SLEEP':False,'REMINDER_SLEEP_ACTIVE':False,'ACTIVE_SESSIONS':[self.src,self.sink],'REMINDER_PENDING':[],'AMBIENT_PLAYBACKS':{}}.items():
            p=patch.object(g,k,v);p.start();self.addCleanup(p.stop)
        for k,v in {'send_json':send,'voice_edge_tts_piece_pcm':speech,'send_pcm_for_playback':self.play,'_audio_output_mode_for_device':lambda _: 'network'}.items():
            p=patch.object(g,k,v);p.start();self.addCleanup(p.stop)
    def rows(self):return self.q.eligible(g.NEWS_CATEGORIES)
    async def test_ack_completion_and_route(self):
        self.assertIs(g._news_target(),self.src)
        await g._deliver_news_batch(self.src,self.rows())
        self.assertEqual([r['state'] for r in self.q.rows],['completed','completed'])
        self.assertTrue(all(c.args[0] is self.sink for c in self.play.await_args_list))
        self.assertEqual(self.messages[0]['type'],'news.begin')
        self.assertEqual(self.messages[-1]['type'],'news.end')
        self.assertNotIn('followup.arm',[m['type'] for m in self.messages])
        self.assertFalse(self.src.processing);self.assertFalse(self.src.news_id)
    async def test_hold_and_busy(self):
        for flag in ('recording','processing','playback_sequence_active'):
            setattr(self.src,flag,True);self.assertIsNone(g._news_target());setattr(self.src,flag,False)
        with patch.object(g,'REMINDER_SLEEP_ACTIVE',True):self.assertIsNone(g._news_target())
        self.src.followup.armed=True;self.src.followup.expires_at=time.monotonic()+5
        self.assertIsNone(g._news_target())
        self.src.followup.armed=False
        self.src.capabilities={};self.assertIsNone(g._news_target())
    async def test_no_network_sink_no_local_fallback(self):
        g.ACTIVE_SESSIONS.remove(self.sink)
        self.assertIsNone(g._news_target())
    async def test_button_between_phrases(self):
        async def interrupt(sink,pcm,rate,**kw):
            if any(r['state']=='playing' for r in self.q.rows):self.src.news_interrupt_event.set()
        self.play.side_effect=interrupt
        # Ensure each article spans multiple speech phrases so it is only partially heard.
        self.q.rows[0]['summary']='较长的原始摘要内容。'*12
        await g._deliver_news_batch(self.src,self.rows())
        self.assertEqual(self.q.rows[0]['state'],'interrupted')
        self.assertEqual(self.q.rows[1]['state'],'pending')
        self.assertEqual(self.rows(),[])
        self.assertFalse(self.src.processing)
    async def test_failed_synthesis(self):
        async def synth(text,cfg):
            if any(r['state']=='playing' for r in self.q.rows):raise RuntimeError('tts')
            return b'\0\0',24000
        with patch.object(g,'voice_edge_tts_piece_pcm',synth):await g._deliver_news_batch(self.src,self.rows())
        self.assertEqual(self.q.rows[0]['state'],'failed')
        self.assertFalse(self.src.processing)
    async def test_unknown_playback_not_replayed(self):
        async def fail(sink,pcm,rate,**kw):
            if any(r['state']=='playing' for r in self.q.rows):raise RuntimeError('lost ack')
        self.play.side_effect=fail
        await g._deliver_news_batch(self.src,self.rows())
        self.assertEqual(self.q.rows[0]['state'],'unknown')
        self.sink.ws.close.assert_awaited_once()
    async def test_reject_handshake_no_audio(self):
        async def reject(ws,msg):
            if msg['type']=='news.begin':self.src.news_accepted=False;self.src.news_ready_event.set()
        with patch.object(g,'send_json',reject):await g._deliver_news_batch(self.src,self.rows())
        self.play.assert_not_awaited()
        self.assertEqual([r['state'] for r in self.q.rows],['pending','pending'])
    async def test_local_route_unchanged(self):
        with patch.object(g,'_audio_output_mode_for_device',return_value='local'):
            await g._deliver_news_batch(self.src,self.rows())
        self.assertTrue(all(c.args[0] is self.src for c in self.play.await_args_list))
    async def test_completion_waits_for_playback(self):
        entered=asyncio.Event();release=asyncio.Event()
        async def play(sink,pcm,rate,**kw):
            if any(r['state']=='playing' for r in self.q.rows):
                entered.set();await release.wait()
        self.play.side_effect=play
        task=asyncio.create_task(g._deliver_news_batch(self.src,self.rows()))
        await asyncio.wait_for(entered.wait(),1)
        self.assertEqual(self.q.rows[0]['state'],'playing')
        release.set();await asyncio.wait_for(task,1)
        self.assertEqual(self.q.rows[0]['state'],'completed')
    async def test_cancel_synthesis_no_audio(self):
        async def synth(text,cfg):
            self.src.news_interrupt_event.set();await asyncio.sleep(10)
        with patch.object(g,'voice_edge_tts_piece_pcm',synth):await g._deliver_news_batch(self.src,self.rows())
        self.play.assert_not_awaited();self.assertFalse(self.src.processing)

if __name__=='__main__':unittest.main(verbosity=2)
