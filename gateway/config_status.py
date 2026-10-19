#!/usr/bin/env python3
from pathlib import Path
import os
from dotenv import dotenv_values

path = Path(
    os.getenv(
        "HOMEAI_CONFIG_FILE",
        str(Path.home() / ".config" / "HomeAIAgent" / "gateway.env"),
    )
).expanduser()

print(f"config={path}")
print(f"exists={path.exists()}")
if not path.exists():
    raise SystemExit(1)

cfg = dotenv_values(path)
for key in [
    "GATEWAY_HOST", "GATEWAY_PORT", "GATEWAY_PATH",
    "HOMEAI_SECURITY_MODE", "HOMEAI_SECURITY_ALLOW_ENFORCE",
    "ASR_PROVIDER", "ASR_FALLBACK", "TTS_PROVIDER", "TTS_FALLBACK",
    "OPENCLAW_BASE_URL", "OPENCLAW_MODEL", "OPENCLAW_USER",
    "OPENCLAW_SSH_USER", "OPENCLAW_SSH_HOST",
    "OPENCLAW_LOCAL_PORT", "OPENCLAW_REMOTE_PORT",
    "VOICE_EDGE_URL", "VOICE_EDGE_VOICE", "VOICE_EDGE_OUTPUT_SAMPLE_RATE",
    "VOICE_EDGE_FIRST_CHUNK_CHARS", "VOICE_EDGE_STREAM_CHUNK_CHARS",
    "VOICE_EDGE_STRICT_STREAM",
    "VOICE_EDGE_TUNNEL_ENABLED", "VOICE_EDGE_LOCAL_PORT", "VOICE_EDGE_REMOTE_PORT",
]:
    print(f"{key}={cfg.get(key, '')}")
print(f"OPENCLAW_TOKEN={'SET' if cfg.get('OPENCLAW_TOKEN') else 'MISSING'}")
print(f"VOLCENGINE_KEYS_PRESENT={any(str(k).startswith('VOLCENGINE_') for k in cfg.keys())}")

voice_token = cfg.get("VOICE_EDGE_TOKEN_FILE")
if voice_token:
    token_path = Path(os.path.expanduser(str(voice_token)))
    mode = oct(token_path.stat().st_mode & 0o777) if token_path.exists() else "MISSING"
    print(f"VOICE_EDGE_TOKEN_FILE={token_path} ({mode}; content hidden)")
