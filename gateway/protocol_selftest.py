#!/usr/bin/env python3
"""Offline regression for the local Voice Edge speech contract.

No network request is made here. Real authenticated ASR/TTS is exercised by
configure_voice_edge.py and the Gateway --check preflight.
"""
import io
import wave

from voice_edge_tts import (
    VoiceEdgeError,
    decode_voice_wav,
    pcm16_to_wav,
    split_text,
    split_text_low_latency,
)

# Native quality is fixed at PCM16 mono 24 kHz.
pcm = (b"\x01\x00\xff\xff" * 1200)
wav = pcm16_to_wav(pcm, 24000)
roundtrip, rate = decode_voice_wav(wav)
assert rate == 24000
assert roundtrip == pcm

with wave.open(io.BytesIO(wav), "rb") as wf:
    assert wf.getnchannels() == 1
    assert wf.getsampwidth() == 2
    assert wf.getframerate() == 24000

# First response phrase is deliberately shorter than following phrases.
text = "你好，这是第一句。接下来我们测试本地语音引擎的低延迟分段和连续播放能力，而且不能丢字。"
pieces = split_text_low_latency(text, 18, 28)
assert "".join(pieces) == text
assert len(pieces[0]) <= 18
assert all(pieces)

full = split_text(text * 4, 80)
assert "".join(full) == text * 4

try:
    decode_voice_wav(pcm)
except VoiceEdgeError:
    pass
else:
    raise AssertionError("raw PCM must not be accepted as WAV")

print("HomeAIAgent local Voice Edge speech contract self-test: PASS")
