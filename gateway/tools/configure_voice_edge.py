#!/usr/bin/env python3
"""Configure HomeAIAgent for strict local Voice Edge speech.

Fail-closed enable flow:
1) optionally read the Air token over the existing SSH/Tailscale identity;
2) open a temporary loopback SSH forward to Air:127.0.0.1:8765;
3) verify /v1/health;
4) synthesize a real Vivian phrase through /v1/tts/stream at native 24 kHz;
5) convert native Vivian 24k WAV to ASR-only 16k WAV and require SenseVoice output;
6) only then install the token and atomically switch BOTH ASR/TTS to voice_edge;
7) remove stale VOLCENGINE_* settings from the active persistent config.

No cloud speech fallback is configured or used.
"""
from __future__ import annotations

import argparse
import asyncio
from datetime import datetime
import os
from pathlib import Path
import re
import shutil
import stat
import sys
import tempfile
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from voice_edge_tts import (
    VoiceEdgeSettings,
    pcm16_to_wav,
    voice_edge_asr,
    voice_edge_health,
    voice_edge_tts_piece_pcm,
)

try:
    import asyncssh  # type: ignore
except Exception:
    asyncssh = None  # type: ignore


def read_key(contents: str, key: str) -> str | None:
    matches = re.findall(
        r"^\s*(?:export\s+)?" + re.escape(key) + r"=(.*)$",
        contents,
        flags=re.M,
    )
    return matches[-1].strip() if matches else None


def remove_prefix_keys(text: str, prefixes: tuple[str, ...]) -> str:
    kept = []
    for line in text.splitlines(keepends=True):
        m = re.match(r"^\s*(?:export\s+)?([A-Z0-9_]+)=", line)
        if m and any(m.group(1).startswith(prefix) for prefix in prefixes):
            continue
        kept.append(line)
    return "".join(kept)


def update_keys(text: str, values: dict[str, str]) -> str:
    for key, value in values.items():
        if not re.fullmatch(r"[A-Z0-9_]+", key):
            raise ValueError("invalid config key")
        if "\n" in value or "\r" in value:
            raise ValueError("invalid config value")
        lines = text.splitlines(keepends=True)
        matches = []
        for i, line in enumerate(lines):
            if re.match(r"^\s*(?:export\s+)?" + re.escape(key) + r"=", line):
                matches.append(i)
        if matches:
            for i in reversed(matches):
                del lines[i]
        text = "".join(lines)
        if text and not text.endswith("\n"):
            text += "\n"
        text += f"{key}={value}\n"
    return text


def atomic_write_text(path: Path, value: str) -> None:
    fd, tmp = tempfile.mkstemp(prefix=".voiceedge-env-", dir=str(path.parent), text=True)
    try:
        os.chmod(tmp, 0o600)
        with os.fdopen(fd, "w", encoding="utf8") as f:
            f.write(value)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def atomic_write_bytes(path: Path, value: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".voiceedge-token-", dir=str(path.parent))
    try:
        os.chmod(tmp, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(value)
        os.replace(tmp, path)
        path.chmod(0o600)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def validate_token_bytes(data: bytes) -> str:
    if not (32 <= len(data) <= 4096):
        raise ValueError("Voice Edge Token 长度异常")
    try:
        text = data.decode("utf-8").strip()
    except UnicodeDecodeError as exc:
        raise ValueError("Voice Edge Token 不是 UTF-8 文本") from exc
    if len(text) < 32 or any(ch.isspace() for ch in text):
        raise ValueError("Voice Edge Token 内容格式异常")
    return text


async def fetch_remote_token(conn: Any, remote_path: str) -> bytes:
    if not remote_path.startswith("/"):
        raise ValueError("--remote-token-file 必须使用 Air 上的绝对路径")
    sftp = await conn.start_sftp_client()
    attrs = await sftp.stat(remote_path)
    permissions = getattr(attrs, "permissions", None)
    size = getattr(attrs, "size", None)
    if permissions is None or not stat.S_ISREG(permissions):
        raise ValueError("Air 上的 Voice Edge Token 不是普通文件")
    if stat.S_IMODE(permissions) & 0o077:
        raise ValueError("Air 上的 Voice Edge Token 权限过宽，必须仅属主可读写（建议600）")
    if size is not None and not (32 <= int(size) <= 4096):
        raise ValueError("Air 上的 Voice Edge Token 文件大小异常")
    async with sftp.open(remote_path, "rb") as f:
        data = await f.read(4097)
    validate_token_bytes(data)
    return data


async def local_speech_probe(cfg: VoiceEdgeSettings) -> dict[str, Any]:
    health = await voice_edge_health(cfg)
    phrase = "你好，这是本地语音链路测试。"
    pcm, rate = await voice_edge_tts_piece_pcm(phrase, cfg)
    if not pcm or rate != 24000:
        raise RuntimeError("本地24k语音探测返回无效 PCM")
    wav = pcm16_to_wav(pcm, rate)
    transcript = await voice_edge_asr(wav, cfg)
    if not transcript.strip():
        raise RuntimeError("SenseVoice 对本地测试语音返回空文本")
    return {
        "backend": str(health.get("backend", "unknown")),
        "pcm_bytes": len(pcm),
        "sample_rate": rate,
        "asr_chars": len(transcript.strip()),
        "asr_preview": transcript.strip()[:40],
    }


async def prepare_probe(
    *,
    local_token: Path,
    remote_token_file: str,
    ssh_user: str,
    ssh_host: str,
    remote_port: int,
    connect_timeout: float,
    voice: str = 'vivian',
) -> tuple[bytes | None, dict[str, Any]]:
    if asyncssh is None:
        raise RuntimeError("缺少 asyncssh；请通过 tools/configure_voice_edge.sh 运行")

    conn = await asyncio.wait_for(
        asyncssh.connect(
            ssh_host,
            username=ssh_user,
            keepalive_interval=30,
            keepalive_count_max=3,
        ),
        timeout=connect_timeout,
    )
    listener = None
    staged_path: Path | None = None
    staged_bytes: bytes | None = None
    try:
        if remote_token_file:
            staged_bytes = await fetch_remote_token(conn, remote_token_file)
            local_token.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(
                prefix=".voiceedge-token-probe-", dir=str(local_token.parent)
            )
            os.chmod(tmp, 0o600)
            with os.fdopen(fd, "wb") as f:
                f.write(staged_bytes)
            staged_path = Path(tmp)
            probe_token = staged_path
        else:
            probe_token = local_token

        listener = await conn.forward_local_port(
            "127.0.0.1", 0, "127.0.0.1", remote_port
        )
        local_port = int(listener.get_port())
        if local_port <= 0:
            raise RuntimeError("临时 Voice Edge SSH 转发未获得有效本地端口")
        cfg = VoiceEdgeSettings(
            base_url=f"http://127.0.0.1:{local_port}",
            token_file=probe_token,
            voice=voice,
            output_rate=24000,
            first_chunk_chars=28,
            stream_chunk_chars=48,
            strict_stream=True,
        )
        cfg.validate()
        result = await local_speech_probe(cfg)
        return staged_bytes, result
    finally:
        if listener is not None:
            listener.close()
            await listener.wait_closed()
        conn.close()
        await conn.wait_closed()
        if staged_path is not None and staged_path.exists():
            staged_path.unlink()


def validate_config_file(path: Path) -> None:
    if not path.is_file() or path.is_symlink():
        raise ValueError("当前 Gateway 配置文件不存在或为符号链接")
    st = path.stat()
    if st.st_uid != os.getuid():
        raise ValueError("配置文件不是当前用户拥有")
    if stat.S_IMODE(st.st_mode) & 0o077:
        raise ValueError("配置文件权限过宽；先 chmod 600")


def main() -> int:
    p = argparse.ArgumentParser(
        description="HomeAIAgent 本地 Voice Edge 全语音切换：SenseVoice ASR + Vivian/Yue 24k TTS，无云端回退"
    )
    p.add_argument("action", choices=["enable", "check"])
    p.add_argument(
        "--token-file",
        default="~/.config/HomeAIAgent/voice_edge.token",
        help="Mac mini 本地 Token 文件（600）",
    )
    p.add_argument(
        "--remote-token-file",
        default="",
        help="Air 上实际 Token 的绝对路径；enable 时可通过现有 SSH 身份安全同步",
    )
    p.add_argument('--voice', choices=['vivian','yue'], default=None)
    p.add_argument("--ssh-user", default="")
    p.add_argument("--ssh-host", default="")
    p.add_argument("--local-port", type=int, default=18791)
    p.add_argument("--remote-port", type=int, default=8765)
    p.add_argument("--connect-timeout", type=float, default=10.0)
    p.add_argument(
        "--config-file",
        default=os.getenv("HOMEAI_CONFIG_FILE", "~/.config/HomeAIAgent/gateway.env"),
    )
    a = p.parse_args()

    file = Path(a.config_file).expanduser()
    try:
        validate_config_file(file)
    except ValueError as exc:
        p.error(str(exc))
    if not (1024 <= a.local_port <= 65535):
        p.error("--local-port 非法")
    if a.remote_port != 8765:
        p.error("--remote-port 必须保持 8765")

    original = file.read_text(encoding="utf8")
    voice = a.voice or read_key(original, 'VOICE_EDGE_VOICE') or 'vivian'
    if voice not in ('vivian', 'yue'): p.error('invalid VOICE_EDGE_VOICE')
    ssh_user = a.ssh_user or (read_key(original, "OPENCLAW_SSH_USER") or "")
    ssh_host = a.ssh_host or (read_key(original, "OPENCLAW_SSH_HOST") or "")
    if not ssh_user or not ssh_host:
        p.error("缺少 OPENCLAW_SSH_USER/OPENCLAW_SSH_HOST，无法复用现有 SSH/Tailscale 身份")

    token = Path(a.token_file).expanduser()
    if a.action == "check" and not token.exists():
        p.error("本地 Voice Edge Token 不存在，请先 enable")
    if a.remote_token_file and token.is_symlink():
        p.error("本地 Token 目标不能是符号链接")

    try:
        staged_bytes, probe = asyncio.run(
            prepare_probe(
                local_token=token,
                remote_token_file=a.remote_token_file if a.action == "enable" else "",
                ssh_user=ssh_user,
                ssh_host=ssh_host,
                remote_port=a.remote_port,
                connect_timeout=max(2.0, a.connect_timeout),
                voice=voice,
            )
        )
    except Exception as exc:
        print(
            "[FAIL] Local Voice Edge SSH/Tailscale 闭环实测未通过，配置保持不变："
            f"{type(exc).__name__}: {exc}"
        )
        return 2

    print(
        f"[OK] Local Voice Edge probe backend={probe['backend']} "
        f"{voice}={probe['pcm_bytes']}B/{probe['sample_rate']}Hz "
        f"SenseVoice_chars={probe['asr_chars']}"
    )
    print(f"[OK] SenseVoice loopback transcript={probe['asr_preview']!r}")

    if a.action == "check":
        print("[OK] check only；未修改 Gateway 配置。")
        return 0

    token_existed_before = token.exists()
    token_backup: Path | None = None
    token_installed = False
    try:
        if staged_bytes is not None:
            validate_token_bytes(staged_bytes)
            if token.exists():
                suffix = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
                token_backup = token.with_name(token.name + ".backup_" + suffix)
                shutil.copy2(token, token_backup)
                token_backup.chmod(0o600)
            atomic_write_bytes(token, staged_bytes)
            token_installed = True
            print(f"[OK] Voice Edge Token 已通过 SSH 安全同步到 {token}（600；内容不显示）")

        VoiceEdgeSettings(
            base_url=f"http://127.0.0.1:{a.local_port}",
            token_file=token,
            voice=voice,
            output_rate=24000,
            strict_stream=True,
        ).validate()

        updates = {
            "ASR_PROVIDER": "voice_edge",
            "ASR_FALLBACK": "none",
            "TTS_PROVIDER": "voice_edge",
            "TTS_FALLBACK": "none",
            "VOICE_EDGE_URL": f"http://127.0.0.1:{a.local_port}",
            "VOICE_EDGE_TOKEN_FILE": str(token),
            "VOICE_EDGE_VOICE": voice,
            "VOICE_EDGE_OUTPUT_SAMPLE_RATE": "24000",
            "VOICE_EDGE_CHUNK_CHARS": "180",
            "VOICE_EDGE_FIRST_CHUNK_CHARS": "28",
            "VOICE_EDGE_STREAM_CHUNK_CHARS": "48",
            "VOICE_EDGE_CONNECT_TIMEOUT": "4",
            "VOICE_EDGE_READ_TIMEOUT": "120",
            "VOICE_EDGE_ASR_TIMEOUT": "30",
            "VOICE_EDGE_STRICT_STREAM": "true",
            "VOICE_EDGE_TUNNEL_ENABLED": "true",
            "VOICE_EDGE_LOCAL_PORT": str(a.local_port),
            "VOICE_EDGE_REMOTE_PORT": "8765",
            "VOICE_EDGE_TUNNEL_RETRY_SEC": "3",
        }
        clean = remove_prefix_keys(original, ("VOLCENGINE_",))
        updated = update_keys(clean, updates)
        suffix = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        backup = file.with_name(file.name + ".backup_before_local_speech_" + suffix)
        shutil.copy2(file, backup)
        backup.chmod(0o600)
        atomic_write_text(file, updated)
    except Exception:
        if token_installed:
            if token_backup is not None and token_backup.exists():
                os.replace(token_backup, token)
                token.chmod(0o600)
            elif not token_existed_before and token.exists():
                token.unlink()
        raise

    print(f"[OK] 本地全语音配置已写入：{file}")
    print(f"[BACKUP] 原配置已保留：{backup}")
    print("[SPEECH] ASR=voice_edge/SenseVoice fallback=none")
    print(f"[SPEECH] TTS=voice_edge/{voice} PCM=24000Hz fallback=none")
    print("[SPEECH] VOLCENGINE_* 已从活动 gateway.env 清除")
    print(
        f"[TUNNEL] 127.0.0.1:{a.local_port} -> SSH/Tailscale -> "
        "Air 127.0.0.1:8765"
    )
    print("请按现有运维流程重启唯一 Gateway 进程后生效。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
