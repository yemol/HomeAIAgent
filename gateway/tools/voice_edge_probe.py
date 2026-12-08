#!/usr/bin/env python3
"""Read-only local Voice Edge probe. Never prints token contents."""
import argparse
import asyncio
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from voice_edge_tts import (
    VoiceEdgeSettings,
    pcm16_to_wav,
    voice_edge_asr,
    voice_edge_health,
    voice_edge_tts_piece_pcm,
)


async def run(args) -> int:
    cfg = VoiceEdgeSettings(
        base_url=args.url,
        token_file=Path(args.token_file).expanduser(),
        voice=args.voice,
        output_rate=24000,
        strict_stream=True,
    )
    try:
        cfg.validate()
        health = await voice_edge_health(cfg)
        print(
            f"[OK] Voice Edge connected backend={health.get('backend')} "
            f"ASR={health.get('asr')} TTS={health.get('tts')}"
        )
        if args.speak_test:
            phrase = "你好，这是家庭本地语音引擎测试。"
            pcm, rate = await voice_edge_tts_piece_pcm(phrase, cfg)
            seconds = len(pcm) / (rate * 2)
            print(
                f"[OK] {cfg.voice} stream PCM16 mono {rate}Hz "
                f"bytes={len(pcm)} duration={seconds:.2f}s；未播放到设备"
            )
            transcript = await voice_edge_asr(pcm16_to_wav(pcm, rate), cfg)
            if not transcript:
                raise RuntimeError("SenseVoice loopback transcript is empty")
            print(f"[OK] SenseVoice loopback transcript={transcript!r}")
    except Exception as exc:
        print(
            f"[FAIL] Local Voice Edge probe: {type(exc).__name__}: {exc}",
            file=sys.stderr,
        )
        return 2
    return 0


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--url", default=os.getenv("VOICE_EDGE_URL", ""))
    p.add_argument(
        "--token-file",
        default=os.getenv(
            "VOICE_EDGE_TOKEN_FILE",
            str(Path.home() / ".config/HomeAIAgent/voice_edge.token"),
        ),
    )
    p.add_argument('--voice', choices=['vivian','yue'], default=os.getenv('VOICE_EDGE_VOICE','vivian'))
    p.add_argument("--speak-test", action="store_true", help="test selected voice + SenseVoice loopback")
    a = p.parse_args()
    if not a.url:
        p.error("请通过 --url 或 VOICE_EDGE_URL 指定本机回环入口，例如 http://127.0.0.1:18791")
    return asyncio.run(run(a))


if __name__ == "__main__":
    raise SystemExit(main())
