#!/usr/bin/env python3
"""Offline tests for fail-closed local Voice Edge configuration changes."""
import importlib.util
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

BASE = Path(__file__).resolve().parent
SPEC = importlib.util.spec_from_file_location(
    "voice_edge_configure_tested", BASE / "tools" / "configure_voice_edge.py"
)
mod = importlib.util.module_from_spec(SPEC)
assert SPEC.loader
SPEC.loader.exec_module(mod)


class ConfigureVoiceEdgeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.cfg = root / "gateway.env"
        self.cfg.write_text(
            "ASR_PROVIDER=volcengine\n"
            "TTS_PROVIDER=voice_edge\n"
            "TTS_FALLBACK=volcengine\n"
            "VOLCENGINE_API_KEY=secret-old-key\n"
            "VOLCENGINE_TTS_VOICE=legacy\n"
            "HOMEAI_SECURITY_MODE=observe\n"
            "OPENCLAW_SSH_USER=yuanxiang\n"
            "OPENCLAW_SSH_HOST=air.tailnet.test\n"
            "OPENCLAW_LOCAL_PORT=18790\n"
            "OPENCLAW_REMOTE_PORT=18789\n",
            encoding="utf-8",
        )
        self.cfg.chmod(0o600)
        self.token = root / "voice_edge.token"
        self.token.write_text(
            "test-token-0123456789-abcdefghijklmnopqrstuvwxyz\n", encoding="utf-8"
        )
        self.token.chmod(0o600)

    def argv(self, action="enable"):
        return [
            "configure_voice_edge.py", action,
            "--config-file", str(self.cfg),
            "--token-file", str(self.token),
        ]

    def probe(self):
        return None, {
            "backend": "resident",
            "pcm_bytes": 8192,
            "sample_rate": 24000,
            "asr_chars": 4,
            "asr_preview": "本地测试",
        }

    def test_probe_failure_leaves_gateway_config_unchanged(self):
        original = self.cfg.read_bytes()
        async def broken(**kwargs):
            raise RuntimeError("simulated probe failure")
        with patch.object(mod, "prepare_probe", broken), patch.object(sys, "argv", self.argv()):
            rc = mod.main()
        self.assertEqual(rc, 2)
        self.assertEqual(self.cfg.read_bytes(), original)

    def test_success_switches_both_speech_paths_and_removes_volc(self):
        async def ok(**kwargs):
            return self.probe()
        with patch.object(mod, "prepare_probe", ok), patch.object(sys, "argv", self.argv()):
            rc = mod.main()
        self.assertEqual(rc, 0)
        text = self.cfg.read_text(encoding="utf-8")
        self.assertIn("ASR_PROVIDER=voice_edge", text)
        self.assertIn("ASR_FALLBACK=none", text)
        self.assertIn("TTS_PROVIDER=voice_edge", text)
        self.assertIn("TTS_FALLBACK=none", text)
        self.assertIn("VOICE_EDGE_OUTPUT_SAMPLE_RATE=24000", text)
        self.assertIn("VOICE_EDGE_STRICT_STREAM=true", text)
        self.assertIn("VOICE_EDGE_TUNNEL_ENABLED=true", text)
        self.assertNotIn("VOLCENGINE_", text)
        self.assertIn("HOMEAI_SECURITY_MODE=observe", text)
        self.assertIn("OPENCLAW_LOCAL_PORT=18790", text)

    def test_check_does_not_write(self):
        original = self.cfg.read_bytes()
        async def ok(**kwargs):
            return self.probe()
        with patch.object(mod, "prepare_probe", ok), patch.object(sys, "argv", self.argv("check")):
            rc = mod.main()
        self.assertEqual(rc, 0)
        self.assertEqual(self.cfg.read_bytes(), original)


if __name__ == "__main__":
    unittest.main(verbosity=2)
