#!/usr/bin/env python3
"""Provider guard regression for strict local speech profile."""
import ast
import asyncio
from pathlib import Path
import unittest

source = Path(__file__).with_name("companion_gateway.py").read_text()
tree = ast.parse(source)
functions = {
    "_provider_enabled", "transcribe_with_provider", "synthesize_with_provider",
    "transcribe_audio", "synthesize_speech",
}
selected = [
    node for node in tree.body
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in functions
]
assert len(selected) == len(functions)
code = compile(ast.Module(body=selected, type_ignores=[]), "<gateway-local-provider>", "exec")


class GatewayProviderTests(unittest.TestCase):
    def env(self):
        async def tts(text, cfg):
            return b"\x00\x00" * 2400, 24000
        async def asr(wav, cfg):
            return "本地识别"
        return {
            "voice_edge_tts_pcm": tts,
            "voice_edge_asr": asr,
            "VOICE_EDGE_SETTINGS": object(),
            "ASR_PROVIDER": "voice_edge",
            "ASR_FALLBACK": "none",
            "TTS_PROVIDER": "voice_edge",
            "TTS_FALLBACK": "none",
        }

    def test_primary_local_tts(self):
        env = self.env()
        exec(code, env)
        pcm, rate, provider = asyncio.run(env["synthesize_speech"]("测试中文声音"))
        self.assertEqual((len(pcm), rate, provider), (4800, 24000, "voice_edge"))

    def test_primary_local_asr(self):
        env = self.env()
        exec(code, env)
        text, provider = asyncio.run(env["transcribe_audio"](b"RIFFfake"))
        self.assertEqual((text, provider), ("本地识别", "voice_edge"))

    def test_failure_does_not_call_cloud_fallback(self):
        async def broken(text, cfg):
            raise RuntimeError("offline")
        env = self.env()
        env["voice_edge_tts_pcm"] = broken
        exec(code, env)
        with self.assertRaisesRegex(RuntimeError, "offline"):
            asyncio.run(env["synthesize_speech"]("问候"))

    def test_provider_guard_rejects_cloud(self):
        env = self.env()
        exec(code, env)
        self.assertTrue(env["_provider_enabled"]("voice_edge", kind="TTS"))
        self.assertTrue(env["_provider_enabled"]("voice_edge", kind="ASR"))
        self.assertFalse(env["_provider_enabled"]("volcengine", kind="ASR"))
        self.assertFalse(env["_provider_enabled"]("volcengine", kind="TTS"))
        self.assertFalse(env["_provider_enabled"]("openai", kind="TTS"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
