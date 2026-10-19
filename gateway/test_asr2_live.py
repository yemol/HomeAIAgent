#!/usr/bin/env python3
"""Manual live check of the saved device WAV through local SenseVoice.

Run when Gateway owns the local 18791 SSH tunnel and Voice Edge is healthy.
Never sends the recording to a cloud speech provider.
"""
import asyncio
import os
from pathlib import Path
from voice_edge_tts import VoiceEdgeSettings, voice_edge_asr

wav_path = Path(os.getenv("HOMEAI_ASR_TEST_WAV", str(Path.home()/".local/share/HomeAIAgent/debug/latest_input.wav"))).expanduser()
if not wav_path.exists():
    raise SystemExit(f"No WAV at {wav_path}; capture a test utterance and set HOMEAI_ASR_TEST_WAV")

async def main():
    cfg = VoiceEdgeSettings.from_environment()
    transcript = await voice_edge_asr(wav_path.read_bytes(), cfg)
    if not transcript:
        raise RuntimeError("SenseVoice returned empty transcript")
    print(f"[OK] SenseVoice local transcript={transcript!r}")

if __name__ == "__main__":
    asyncio.run(main())
