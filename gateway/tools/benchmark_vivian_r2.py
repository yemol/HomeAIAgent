#!/usr/bin/env python3
"""Safe Voice Edge P0.9 Vivian warm/cold comparison over Gateway tunnel.

Run only while the single Gateway process is running; sends no audio to
physical speakers and does not touch Air service, device state or A6.
"""
from __future__ import annotations
import argparse
import asyncio
from dataclasses import replace
import os
from pathlib import Path
import statistics
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from voice_edge_tts import VoiceEdgeSettings, voice_edge_health, voice_edge_tts_batch_client, voice_edge_tts_piece_pcm


async def run(text: str, rounds: int, use_cache: bool) -> int:
    cfg = VoiceEdgeSettings.from_environment()
    if not use_cache:
        cfg = replace(cfg, tts_cache_max_bytes=0)
    cfg.validate()
    healthy = await voice_edge_health(cfg)
    print(f"[BENCH] Voice Edge={healthy.get('backend')} Vivian native=24000Hz cache={'on' if use_cache else 'off'}", flush=True)
    elapsed = []
    async with voice_edge_tts_batch_client(cfg) as client:
        for i in range(rounds):
            started = time.perf_counter()
            pcm, rate = await voice_edge_tts_piece_pcm(text, cfg, client=client)
            ms = int((time.perf_counter()-started)*1000)
            elapsed.append(ms)
            print(f"[BENCH] sample={i+1}/{rounds} complete_ms={ms} "
                  f"audio_seconds={len(pcm)/(rate*2):.2f} rate={rate}Hz",flush=True)
    print(f"[BENCH] median_full_phrase_ms={statistics.median(elapsed):.0f} "
          f"min={min(elapsed)} max={max(elapsed)} cache={'on' if use_cache else 'off'}",flush=True)
    return 0


def main():
    p=argparse.ArgumentParser(description='No-speaker, no-config-change Vivian benchmark')
    p.add_argument('--text',default='你好，欢迎回来。')
    p.add_argument('--rounds',type=int,default=3)
    p.add_argument('--with-cache',action='store_true',help='Compare repeated short-phrase LRU hits')
    args=p.parse_args()
    if not 1 <= args.rounds <= 10 or not 1 <= len(args.text) <= 80:
        p.error('rounds must be 1..10; text 1..80 chars')
    try:
        return asyncio.run(run(args.text,args.rounds,args.with_cache))
    except Exception as exc:
        print(f'[BENCH-FAIL] {type(exc).__name__}: {exc}',file=sys.stderr)
        return 2
if __name__=='__main__':
    raise SystemExit(main())
