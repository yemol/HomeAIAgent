#!/usr/bin/env python3
"""Offline local Voice Edge adapter contract tests; no Air server required."""
import asyncio
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import wave

import httpx
import voice_edge_tts as ve


def wav_audio(duration=0.25, rate=24000):
    buff = io.BytesIO()
    with wave.open(buff, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes((b"\x00\x10" * int(duration * rate)))
    return buff.getvalue()


class VoiceEdgeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        token = Path(self.temp.name) / "voice_edge.token"
        token.write_text("test-only-token-0123456789-abcdefghij\n")
        token.chmod(0o600)
        self.cfg = ve.VoiceEdgeSettings(
            base_url="http://127.0.0.1:18791", token_file=token, tts_cache_max_bytes=0
        )

    def client_mock(self, handler):
        real_client = httpx.AsyncClient
        transport = httpx.MockTransport(handler)
        def factory(**kw):
            return real_client(transport=transport, **kw)
        return patch.object(httpx, "AsyncClient", side_effect=factory)

    def test_token_file_validation(self):
        self.cfg.validate()
        self.cfg.token_file.chmod(0o644)
        with self.assertRaisesRegex(ve.VoiceEdgeError, "600"):
            self.cfg.validate()

    def test_native_rate_guard(self):
        bad = ve.VoiceEdgeSettings(
            base_url=self.cfg.base_url,
            token_file=self.cfg.token_file,
            output_rate=16000,
        )
        with self.assertRaisesRegex(ve.VoiceEdgeError, "24kHz"):
            bad.validate()

    def test_voice_guard(self):
        with self.assertRaises(ve.VoiceEdgeError):
            ve.VoiceEdgeSettings(
                base_url=self.cfg.base_url,
                token_file=self.cfg.token_file,
                voice="serena",
            ).validate()

    def test_text_split_not_truncated(self):
        inp = "今天我们来测试。" * 60
        parts = ve.split_text(inp, 180)
        self.assertTrue(len(parts) > 2)
        self.assertEqual("".join(parts), inp)
        low = ve.split_text_low_latency(inp[:160], 28, 48)
        self.assertEqual("".join(low), inp[:160])
        self.assertLessEqual(len(low[0]), 28)

    def test_wav_format_rejection(self):
        with self.assertRaises(ve.VoiceEdgeError):
            ve.decode_voice_wav(b"a" * 100)
        with self.assertRaises(ve.VoiceEdgeError):
            ve.decode_voice_wav(wav_audio(rate=16000))

    def test_valid_stream_synth_health_and_asr(self):
        """Simulate actual P0.9 source: WAV/16k accepted, 24k rejected."""
        seen = []
        def handler(request):
            self.assertEqual(
                request.headers.get("authorization"),
                "Bearer test-only-token-0123456789-abcdefghij",
            )
            seen.append(request.url.path)
            if request.url.path == "/v1/health":
                return httpx.Response(200, json={"ok": True, "backend": "resident"})
            if request.url.path == "/v1/tts/stream":
                self.assertEqual(json.loads(request.content)["voice"], "vivian")
                return httpx.Response(
                    200,
                    headers={"Content-Type": "audio/wav", "X-Voice-Used": "vivian"},
                    content=wav_audio(),
                )
            if request.url.path == "/v1/asr":
                self.assertEqual(request.headers["content-type"], "audio/wav")
                with wave.open(io.BytesIO(request.content), "rb") as w:
                    self.assertEqual(w.getframerate(), 16000)
                    self.assertEqual(w.getnchannels(), 1)
                    self.assertEqual(w.getsampwidth(), 2)
                    self.assertTrue(0.2 <= w.getnframes() / w.getframerate() <= 20.0)
                return httpx.Response(200, json={"text": "早上好"})
            raise AssertionError(request.url.path)
        with self.client_mock(handler):
            health = asyncio.run(ve.voice_edge_health(self.cfg))
            pcm, rate = asyncio.run(ve.voice_edge_tts_pcm("早上好", self.cfg))
            text = asyncio.run(ve.voice_edge_asr(ve.pcm16_to_wav(pcm, rate), self.cfg))
        self.assertTrue(health["ok"])
        self.assertEqual(rate, 24000)
        self.assertEqual(text, "早上好")
        self.assertEqual(seen, ["/v1/health", "/v1/tts/stream", "/v1/asr"])

    def test_actual_p09_only_wav_no_negotiation(self):
        seen = []
        def handler(request):
            seen.append(request.headers["content-type"])
            self.assertEqual(request.headers["content-type"], "audio/wav")
            with wave.open(io.BytesIO(request.content), "rb") as w:
                self.assertEqual(w.getframerate(), 16000)
            return httpx.Response(200, json={"text": "契约匹配"})
        with self.client_mock(handler):
            self.assertEqual(asyncio.run(ve.voice_edge_asr(wav_audio(), self.cfg)), "契约匹配")
            self.assertEqual(asyncio.run(ve.voice_edge_asr(wav_audio(), self.cfg)), "契约匹配")
        self.assertEqual(seen, ["audio/wav", "audio/wav"])

    def test_device_native_16k_wav_passes_unchanged(self):
        source = wav_audio(duration=2.0, rate=16000)
        seen = []
        def handler(request):
            seen.append(request.content)
            return httpx.Response(200, json={"text": "麦克风"})
        with self.client_mock(handler):
            self.assertEqual(asyncio.run(ve.voice_edge_asr(source, self.cfg)), "麦克风")
        self.assertEqual(seen, [source])

    def test_supported_air_44k1_and_48k_wav_passthrough(self):
        seen = []
        def handler(request):
            with wave.open(io.BytesIO(request.content), "rb") as w:
                seen.append(w.getframerate())
            return httpx.Response(200, json={"text": "可识别"})
        with self.client_mock(handler):
            for rate in (44100, 48000):
                self.assertEqual(asyncio.run(ve.voice_edge_asr(wav_audio(rate=rate), self.cfg)), "可识别")
        self.assertEqual(seen, [44100, 48000])

    def test_24k_asr_only_resample_does_not_affect_tts(self):
        source = wav_audio(duration=0.5, rate=24000)
        prepared, src_rate, out_rate = ve._prepare_p09_asr_wav(source)
        self.assertEqual((src_rate, out_rate), (24000, 16000))
        with wave.open(io.BytesIO(prepared), "rb") as wav:
            self.assertEqual(wav.getframerate(), 16000)
            self.assertEqual(wav.getnchannels(), 1)
            self.assertEqual(wav.getsampwidth(), 2)
            self.assertAlmostEqual(wav.getnframes() / 16000, 0.5, delta=0.002)
        with wave.open(io.BytesIO(source), "rb") as wav:
            self.assertEqual(wav.getframerate(), 24000)
        self.assertEqual(self.cfg.output_rate, 24000)

    def test_stereo_native_and_24k_downmix(self):
        stereo = io.BytesIO()
        with wave.open(stereo, "wb") as w:
            w.setnchannels(2)
            w.setsampwidth(2)
            w.setframerate(24000)
            w.writeframes((b"\x10\x00\xf0\xff" * 12000))
        prepared, source_rate, sent_rate = ve._prepare_p09_asr_wav(stereo.getvalue())
        self.assertEqual((source_rate, sent_rate), (24000, 16000))
        with wave.open(io.BytesIO(prepared), "rb") as w:
            self.assertEqual(w.getnchannels(), 1)
            self.assertEqual(w.getframerate(), 16000)
            self.assertAlmostEqual(w.getnframes()/16000, 0.5, delta=0.002)
        stereo48 = io.BytesIO()
        with wave.open(stereo48, "wb") as w:
            w.setnchannels(2);w.setsampwidth(2);w.setframerate(48000)
            w.writeframes(b"\x00\x00\x00\x00" * 12000)
        same, src, rate = ve._prepare_p09_asr_wav(stereo48.getvalue())
        self.assertEqual((src, rate), (48000,48000))
        self.assertEqual(same, stereo48.getvalue())

    def test_asr_rejects_too_short_too_long_or_unsupported_rates(self):
        for duration in (0.1, 20.1):
            with self.subTest(duration=duration), self.assertRaisesRegex(ve.VoiceEdgeError, "0.2～20"):
                ve._prepare_p09_asr_wav(wav_audio(duration, 24000))
        with self.assertRaisesRegex(ve.VoiceEdgeError, "不支持"):
            ve._prepare_p09_asr_wav(wav_audio(rate=32000))

    def test_asr_400_reports_server_actual_error(self):
        calls = []
        def handler(request):
            calls.append(request)
            return httpx.Response(400, json={"error": "只支持0.2～20秒，16k/44.1k/48k，1-2声道 WAV"})
        with self.client_mock(handler):
            with self.assertRaisesRegex(ve.VoiceEdgeError, "HTTP 400.*16k/44.1k/48k"):
                asyncio.run(ve.voice_edge_asr(wav_audio(), self.cfg))
        self.assertEqual(len(calls), 1)

    def test_asr_415_single_request_error(self):
        calls = []
        def handler(request):
            calls.append(request.headers["content-type"])
            return httpx.Response(415, json={"error": "ASR需audio/wav"})
        with self.client_mock(handler):
            with self.assertRaisesRegex(ve.VoiceEdgeError, "HTTP 415"):
                asyncio.run(ve.voice_edge_asr(wav_audio(), self.cfg))
        self.assertEqual(calls, ["audio/wav"])

    def test_asr_auth_failure_fails_fast(self):
        calls = []
        def handler(request):
            calls.append(1)
            return httpx.Response(401)
        with self.client_mock(handler):
            with self.assertRaisesRegex(ve.VoiceEdgeError, "token 被拒绝"):
                asyncio.run(ve.voice_edge_asr(wav_audio(), self.cfg))
        self.assertEqual(len(calls), 1)

    def test_asr_empty_recognition_semantics(self):
        def handler(request):
            return httpx.Response(200, json={"text": ""})
        with self.client_mock(handler):
            with self.assertRaisesRegex(ve.VoiceEdgeError, "空文本"):
                asyncio.run(ve.voice_edge_asr(wav_audio(rate=16000), self.cfg))
            self.assertEqual(asyncio.run(ve.voice_edge_asr(
                wav_audio(rate=16000), self.cfg, allow_empty=True,
            )), "")

    def test_raw_pcm_stream_supported(self):
        data = b"\x01\x00" * 4000
        def handler(request):
            return httpx.Response(
                200,
                headers={"Content-Type": "application/octet-stream", "X-Sample-Rate": "24000"},
                content=data,
            )
        with self.client_mock(handler):
            pcm, rate = asyncio.run(ve.voice_edge_tts_piece_pcm("测试", self.cfg))
        self.assertEqual(pcm, data)
        self.assertEqual(rate, 24000)

    def test_long_text_sends_multiple_stream_requests(self):
        texts = []
        def handler(request):
            texts.append(json.loads(request.content)["text"])
            return httpx.Response(
                200,
                headers={"Content-Type": "audio/wav", "X-Voice-Used": "vivian"},
                content=wav_audio(0.05),
            )
        text = "中文长句继续。" * 70
        with self.client_mock(handler):
            pcm, rate = asyncio.run(ve.voice_edge_tts_pcm(text, self.cfg))
        self.assertEqual("".join(texts), text)
        self.assertTrue(len(texts) > 1)
        self.assertEqual(rate, 24000)

    def test_wrong_voice_rejected(self):
        def handler(request):
            return httpx.Response(
                200,
                headers={"Content-Type": "audio/wav", "X-Voice-Used": "piper"},
                content=wav_audio(),
            )
        with self.client_mock(handler):
            with self.assertRaisesRegex(ve.VoiceEdgeError, "音色"):
                asyncio.run(ve.voice_edge_tts_pcm("测试", self.cfg))

    def test_401_rejected(self):
        def handler(request):
            return httpx.Response(401, json={"error": "unauthorized"})
        with self.client_mock(handler):
            with self.assertRaises(ve.VoiceEdgeError):
                asyncio.run(ve.voice_edge_tts_pcm("测试", self.cfg))

    def test_large_response_rejected(self):
        def handler(request):
            return httpx.Response(
                200,
                headers={"Content-Type": "application/octet-stream"},
                content=b"x" * 1000,
            )
        cfg = ve.VoiceEdgeSettings(
            base_url=self.cfg.base_url,
            token_file=self.cfg.token_file,
            max_wav_bytes=256,
        )
        with self.client_mock(handler):
            with self.assertRaisesRegex(ve.VoiceEdgeError, "上限"):
                asyncio.run(ve.voice_edge_tts_pcm("测试", cfg))

    def test_direct_air_lan_url_rejected(self):
        cfg = ve.VoiceEdgeSettings(
            base_url="http://192.0.2.10:8765", token_file=self.cfg.token_file
        )
        with self.assertRaisesRegex(ve.VoiceEdgeError, "回环"):
            cfg.validate()


if __name__ == "__main__":
    unittest.main(verbosity=2)
