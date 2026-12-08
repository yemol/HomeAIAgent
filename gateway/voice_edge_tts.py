"""Local Voice Edge speech provider for HomeAIAgent Gateway.

Voice Edge is the only speech engine in the local-native profile:
- ASR: SenseVoiceSmall through /v1/asr
- TTS: Qwen3-TTS Vivian INT4 through /v1/tts/stream
- TTS audio: native PCM16 mono 24 kHz; ASR inputs adapt to 16k when required

The Air service remains loopback-only. The Mac mini reaches it through the
managed AsyncSSH/Tailscale forward (normally 127.0.0.1:18791).
"""
from __future__ import annotations

import asyncio
from collections import OrderedDict
from contextlib import asynccontextmanager
import threading
import time
import io
import json
import os
from dataclasses import dataclass
from pathlib import Path
import re
import stat
import wave
from urllib.parse import urlsplit

import httpx

from tts_number_normalizer import normalize_for_tts


class VoiceEdgeError(RuntimeError):
    """Connection, configuration, authentication, or invalid-audio failure."""


@dataclass(frozen=True)
class VoiceEdgeSettings:
    base_url: str = ""
    token_file: Path = Path.home() / ".config" / "HomeAIAgent" / "voice_edge.token"
    voice: str = "vivian"
    # Qwen3-TTS P0.9 is natively PCM16 mono 24 kHz. Do not downsample.
    output_rate: int = 24000
    # Full-buffer consumers such as KitchenTerminal can still synthesize a long
    # answer in punctuation-aware pieces.
    chunk_chars: int = 180
    # Companion/NetworkSpeaker low-latency path starts with a short phrase and
    # then uses moderately sized phrases while the previous phrase is playing.
    first_chunk_chars: int = 28
    stream_chunk_chars: int = 48
    connect_timeout: float = 4.0
    read_timeout: float = 120.0
    asr_timeout: float = 30.0
    max_wav_bytes: int = 24 * 1024 * 1024
    strict_stream: bool = True
    # R2 direct-replacement: enabled by default; env can explicitly disable.
    normalize_numbers: bool = True
    # Short utterances only; volatile in-memory PCM, never written to disk.
    tts_cache_max_bytes: int = 12 * 1024 * 1024
    tts_cache_ttl_sec: int = 600
    tts_cache_max_chars: int = 28

    @classmethod
    def from_environment(cls) -> "VoiceEdgeSettings":
        return cls(
            base_url=os.getenv("VOICE_EDGE_URL", "").strip().rstrip("/"),
            token_file=Path(os.path.expanduser(os.getenv(
                "VOICE_EDGE_TOKEN_FILE", "~/.config/HomeAIAgent/voice_edge.token"
            ))),
            voice=os.getenv("VOICE_EDGE_VOICE", "vivian").strip().lower(),
            output_rate=int(os.getenv("VOICE_EDGE_OUTPUT_SAMPLE_RATE", "24000")),
            chunk_chars=int(os.getenv("VOICE_EDGE_CHUNK_CHARS", "180")),
            first_chunk_chars=int(os.getenv("VOICE_EDGE_FIRST_CHUNK_CHARS", "28")),
            stream_chunk_chars=int(os.getenv("VOICE_EDGE_STREAM_CHUNK_CHARS", "48")),
            connect_timeout=float(os.getenv("VOICE_EDGE_CONNECT_TIMEOUT", "4")),
            read_timeout=float(os.getenv("VOICE_EDGE_READ_TIMEOUT", "120")),
            asr_timeout=float(os.getenv("VOICE_EDGE_ASR_TIMEOUT", "30")),
            strict_stream=os.getenv("VOICE_EDGE_STRICT_STREAM", "true").strip().lower()
            in {"1", "true", "yes", "on"},
            normalize_numbers=os.getenv("VOICE_EDGE_TTS_NORMALIZE_NUMBERS", "true").strip().lower()
            in {"1", "true", "yes", "on"},
            tts_cache_max_bytes=int(os.getenv("VOICE_EDGE_TTS_CACHE_MB", "12")) * 1024 * 1024,
            tts_cache_ttl_sec=int(os.getenv("VOICE_EDGE_TTS_CACHE_TTL_SEC", "600")),
            tts_cache_max_chars=int(os.getenv("VOICE_EDGE_TTS_CACHE_MAX_CHARS", "28")),
        )

    def validate(self) -> None:
        parts = urlsplit(self.base_url)
        if (parts.scheme not in {"http", "https"} or not parts.hostname
                or parts.username or parts.password or parts.path not in {"", "/"}
                or parts.query or parts.fragment or not parts.port):
            raise VoiceEdgeError("VOICE_EDGE_URL 需明确配置为 http(s)://回环地址:端口")
        if parts.hostname not in {"127.0.0.1", "localhost", "::1"}:
            raise VoiceEdgeError("VOICE_EDGE_URL 必须使用本机回环地址，禁止直连 Air 局域网地址")
        if self.voice not in {"vivian", "yue"}:
            raise VoiceEdgeError("Voice Edge 主音色仅支持 vivian 或 yue")
        if self.output_rate != 24000:
            raise VoiceEdgeError("本地原生高音质模式固定使用 Voice Edge 24kHz，不允许下采样")
        if not 50 <= self.chunk_chars <= 240:
            raise VoiceEdgeError("VOICE_EDGE_CHUNK_CHARS 需为50～240")
        if not 12 <= self.first_chunk_chars <= 80:
            raise VoiceEdgeError("VOICE_EDGE_FIRST_CHUNK_CHARS 需为12～80")
        if not 20 <= self.stream_chunk_chars <= 120:
            raise VoiceEdgeError("VOICE_EDGE_STREAM_CHUNK_CHARS 需为20～120")
        if not 0 < self.connect_timeout <= 30 or not 0 < self.read_timeout <= 300:
            raise VoiceEdgeError("Voice Edge timeout 配置非法")
        if not 0 < self.asr_timeout <= 120:
            raise VoiceEdgeError("VOICE_EDGE_ASR_TIMEOUT 配置非法")
        if not 0 <= self.tts_cache_max_bytes <= 64 * 1024 * 1024:
            raise VoiceEdgeError("Voice Edge 短句缓存上限需为0～64MiB")
        if not 0 <= self.tts_cache_ttl_sec <= 3600:
            raise VoiceEdgeError("Voice Edge 短句缓存时间需为0～3600秒")
        if not 0 <= self.tts_cache_max_chars <= 80:
            raise VoiceEdgeError("Voice Edge 短句缓存字符限制需为0～80")
        if self.token_file.is_symlink() or not self.token_file.is_file():
            raise VoiceEdgeError("VOICE_EDGE_TOKEN_FILE 不存在或为符号链接，请安全复制服务器令牌")
        st = self.token_file.stat()
        if st.st_uid != os.getuid() or stat.S_IMODE(st.st_mode) & 0o077:
            raise VoiceEdgeError("VOICE_EDGE_TOKEN_FILE 必须由当前用户拥有且权限为600")
        if len(self.token_file.read_text(encoding="utf-8").strip()) < 32:
            raise VoiceEdgeError("VOICE_EDGE_TOKEN_FILE 无效")

    def bearer(self) -> str:
        self.validate()
        return "Bearer " + self.token_file.read_text(encoding="utf-8").strip()


# Recognize likely atomic spoken spans, not arbitrary identifiers.  If one
# overlaps a chunk boundary, we move the cut without changing the actual text.
# A deliberately conservative, non-semantic safeguard for long spoken numbers.
_ATOMIC_NUMERIC = re.compile(
    r"(?<![A-Za-z0-9_])(?:"
    r"(?:19|20)\d{2}年(?:\d{1,2}月(?:\d{1,2}日)?)?"
    r"|\d{1,2}月\d{1,2}日"
    r"|\d{4}[-/]\d{1,2}[-/]\d{1,2}"
    r"|\d{1,2}:\d{2}(?::\d{2})?"
    r"|\d{1,3}(?:\.\d{1,3}){3}"
    r"|[¥￥]?[+-]?\d{1,3}(?:,\d{3})+(?:\.\d+)?(?:[%％元])?"
    r"|[¥￥]?[+-]?\d+(?:\.\d+)?(?:[%％元℃]|°C)?"
    r")(?![A-Za-z0-9_])"
)


def _is_numeric_punctuation(text: str, idx: int) -> bool:
    """Do not use thousands commas or time colons as sentence boundaries."""
    if not (0 < idx < len(text) - 1):
        return False
    return (text[idx] in ',:' and text[idx - 1].isdigit()
            and text[idx + 1].isdigit())


def _split_one(text: str, limit: int) -> tuple[str, str]:
    if len(text) <= limit:
        return text.strip(), ""
    window = text[:limit]
    points = [m.end() for m in re.finditer(r"[。！？!?；;，,、：:\n]", window)
              if not _is_numeric_punctuation(text, m.start())]
    cut = points[-1] if points and points[-1] >= max(6, limit // 3) else 0
    if not cut:
        spaces = [m.end() for m in re.finditer(r"\s+", window)]
        cut = spaces[-1] if spaces and spaces[-1] >= max(6, limit // 3) else limit

    # The initial boundary might bisect a token, even when punctuation itself
    # was safe. Move before it when possible, otherwise after the entire token.
    # The rare over-limit atomic span is preferable to pronouncing half a date.
    for token in _ATOMIC_NUMERIC.finditer(text):
        if token.start() < cut < token.end():
            cut = token.start() if token.start() >= max(1, limit // 3) else token.end()
            break
    cut = max(1, cut)
    return text[:cut].strip(), text[cut:].lstrip()


def split_text(text: str, limit: int) -> list[str]:
    """Punctuation-aware splitting for full-buffer consumers."""
    text = str(text or "").strip()
    if not text:
        raise VoiceEdgeError("TTS 文本为空")
    if len(text) > 2400:
        raise VoiceEdgeError("TTS 文本过长（大于2400字符）")
    pieces: list[str] = []
    while text:
        piece, text = _split_one(text, limit)
        if piece:
            pieces.append(piece)
    return pieces


def split_text_low_latency(text: str, first_limit: int, next_limit: int) -> list[str]:
    """Create natural short phrases so the first phrase can speak early.

    We intentionally stream at the linguistic-chunk layer rather than sending an
    unknown-length raw PCM stream to ESP32 clients. This preserves the existing
    tts.start(bytes/segment_total) protocol and its validated reconnect logic.
    """
    text = str(text or "").strip()
    if not text:
        raise VoiceEdgeError("TTS 文本为空")
    if len(text) > 2400:
        raise VoiceEdgeError("TTS 文本过长（大于2400字符）")
    pieces: list[str] = []
    while text:
        limit = first_limit if not pieces else next_limit
        piece, text = _split_one(text, limit)
        if piece:
            pieces.append(piece)
    return pieces


def decode_voice_wav(data: bytes) -> tuple[bytes, int]:
    if len(data) < 44 or data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        raise VoiceEdgeError("Voice Edge 未返回有效 WAV")
    try:
        with wave.open(io.BytesIO(data), "rb") as wf:
            channels = wf.getnchannels()
            rate = wf.getframerate()
            if (wf.getcomptype() != "NONE" or channels != 1
                    or wf.getsampwidth() != 2 or rate != 24000):
                raise VoiceEdgeError("Voice Edge WAV 必须为 PCM16 单声道 24kHz")
            pcm = wf.readframes(wf.getnframes())
    except (EOFError, wave.Error) as exc:
        raise VoiceEdgeError("Voice Edge WAV 内容损坏") from exc
    if len(pcm) < 2 or len(pcm) % 2:
        raise VoiceEdgeError("Voice Edge 返回空音频或奇数字节 PCM")
    return pcm, rate


def pcm16_to_wav(pcm: bytes, rate: int) -> bytes:
    if not pcm or len(pcm) % 2:
        raise VoiceEdgeError("PCM16 数据无效")
    out = io.BytesIO()
    with wave.open(out, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(pcm)
    return out.getvalue()


def _input_wav_info(data: bytes) -> tuple[bytes, int, int]:
    try:
        with wave.open(io.BytesIO(data), "rb") as wf:
            if wf.getcomptype() != "NONE" or wf.getsampwidth() != 2:
                raise VoiceEdgeError("ASR 输入必须为 PCM16 WAV")
            channels = wf.getnchannels()
            if channels not in (1, 2):
                raise VoiceEdgeError("SenseVoice P0.9 仅支持1～2声道 WAV")
            rate = wf.getframerate()
            pcm = wf.readframes(wf.getnframes())
    except (EOFError, wave.Error) as exc:
        raise VoiceEdgeError("ASR 输入 WAV 损坏") from exc
    if not pcm or len(pcm) % (2 * channels):
        raise VoiceEdgeError("ASR 输入 PCM 无效")
    return pcm, rate, channels


async def voice_edge_health(cfg: VoiceEdgeSettings) -> dict:
    headers = {"Authorization": cfg.bearer()}
    timeout = httpx.Timeout(cfg.read_timeout, connect=cfg.connect_timeout)
    async with httpx.AsyncClient(timeout=timeout, trust_env=False) as client:
        response = await client.get(cfg.base_url + "/v1/health", headers=headers)
        response.raise_for_status()
        result = response.json()
    if not isinstance(result, dict) or result.get("ok") is not True:
        raise VoiceEdgeError("Voice Edge health 响应不正确")
    voices = result.get('voices')
    if cfg.voice == 'yue' and (result.get('backend') != 'apple' or not isinstance(voices, list) or 'yue' not in voices):
        raise VoiceEdgeError('Air 未启用 Apple Yue 后端')
    if isinstance(voices, list) and cfg.voice not in voices:
        raise VoiceEdgeError('Air 当前后端不支持配置音色')
    return result


def _extract_asr_text(obj: object) -> str:
    if isinstance(obj, str):
        return obj.strip()
    if not isinstance(obj, dict):
        return ""
    for key in ("text", "transcript"):
        value = obj.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    result = obj.get("result")
    if isinstance(result, str):
        return result.strip()
    if isinstance(result, dict):
        for key in ("text", "transcript"):
            value = result.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
    data = obj.get("data")
    if isinstance(data, dict):
        for key in ("text", "transcript"):
            value = data.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
    return ""


def _prepare_p09_asr_wav(wav_bytes: bytes) -> tuple[bytes, int, int]:
    """Honor the *actual* Air Voice Edge P0.9 /v1/asr contract.

    The Air P0.9 server accepts ``audio/wav`` only, with a 0.2..20 second,
    mono/stereo WAV sampled at 16000, 44100 or 48000 Hz. The Vivian voice is
    *natively* 24000 Hz, so our local TTS->ASR preflight needs a 24k->16k
    conversion only for ASR. TTS output and device playback remain 24k.

    Live device microphone PCM16/16k passes through unchanged.
    """
    pcm, source_rate, channels = _input_wav_info(wav_bytes)
    frame_count = len(pcm) // (2 * channels)
    if frame_count * 5 < source_rate or frame_count > source_rate * 20:
        raise VoiceEdgeError("SenseVoice P0.9 ASR 仅支持 0.2～20 秒音频")
    if source_rate in (16000, 44100, 48000):
        return wav_bytes, source_rate, source_rate
    if source_rate != 24000:
        raise VoiceEdgeError(
            f"SenseVoice P0.9 不支持 {source_rate}Hz 输入；"
            "当前仅支持16k/24k/44.1k/48k来源音频"
        )

    # The deployed Mac mini Gateway uses Python 3.9. audioop.ratecv is its
    # built-in, allocation-bounded PCM16 24k->16k converter. This runs only
    # on ASR inputs; the native 24k Vivian TTS is never downsampled.
    try:
        import audioop
    except ImportError as exc:
        raise VoiceEdgeError("当前 Python 无 PCM16 采样率转换器 audioop") from exc
    if channels == 2:
        pcm = audioop.tomono(pcm, 2, 0.5, 0.5)
    converted, _ = audioop.ratecv(pcm, 2, 1, source_rate, 16000, None)
    if not converted or len(converted) % 2:
        raise VoiceEdgeError("Voice Edge ASR 24k→16k 转换失败")
    return pcm16_to_wav(converted, 16000), source_rate, 16000


async def voice_edge_asr(
    wav_bytes: bytes,
    cfg: VoiceEdgeSettings,
    *,
    allow_empty: bool = False,
) -> str:
    """Use the P0.9 verified binary WAV API, never JSON/multipart guessing.

    Air source ``voice_edge.py`` explicitly requires ``Content-Type:
    audio/wav`` and returns ``{'text': ...}``. Reject invalid audio locally;
    use exactly one POST per utterance. No remote speech fallback exists.
    """
    cfg.validate()
    prepared, source_rate, upload_rate = _prepare_p09_asr_wav(wav_bytes)
    if len(prepared) > 4 * 1024 * 1024:
        raise VoiceEdgeError("SenseVoice P0.9 ASR WAV 超过 4MiB 服务端限制")
    headers = {
        "Authorization": cfg.bearer(),
        "Content-Type": "audio/wav",
    }
    timeout = httpx.Timeout(cfg.asr_timeout, connect=cfg.connect_timeout)
    async with httpx.AsyncClient(timeout=timeout, trust_env=False) as client:
        try:
            response = await client.post(
                cfg.base_url + "/v1/asr", headers=headers, content=prepared,
            )
        except (httpx.TimeoutException, httpx.TransportError) as exc:
            raise VoiceEdgeError(
                f"Voice Edge ASR 连接失败: {type(exc).__name__}: {exc}"
            ) from exc

    if response.status_code in (401, 403):
        raise VoiceEdgeError(f"Voice Edge ASR token 被拒绝 (HTTP {response.status_code})")
    if response.status_code != 200:
        detail = ""
        try:
            payload = response.json()
            if isinstance(payload, dict):
                message = payload.get("error")
                if isinstance(message, str):
                    detail = message[:180].replace("\n", " ").replace("\r", " ")
        except ValueError:
            pass
        raise VoiceEdgeError(
            f"Voice Edge P0.9 /v1/asr HTTP {response.status_code} "
            f"(audio/wav, source={source_rate}Hz, sent={upload_rate}Hz)"
            + (f": {detail}" if detail else "")
        )
    try:
        obj = response.json()
    except ValueError as exc:
        raise VoiceEdgeError("Voice Edge ASR 返回非 JSON") from exc
    text = _extract_asr_text(obj)
    if not text and not allow_empty:
        raise VoiceEdgeError("Voice Edge ASR 返回空文本（测试语音不应为空）")
    print(
        f"[VOICE-EDGE-ASR] mode=wav_body source={source_rate}Hz "
        f"uploaded={upload_rate}Hz chars={len(text)}"
    )
    return text


def _raw_pcm_rate(headers: httpx.Headers) -> int:
    for name in ("X-Sample-Rate", "X-Audio-Sample-Rate", "X-PCM-Sample-Rate"):
        value = headers.get(name)
        if value:
            try:
                return int(value)
            except ValueError:
                pass
    return 24000


# A small, bounded and process-local audio cache helps repeated natural short
# answers. It never writes speech/text to disk and never stores network secrets.
# The lock is thread-only: Gateway can be tested in multiple asyncio.run() loops.
_TTS_CACHE: "OrderedDict[tuple[str, str, int, str], tuple[bytes, float]]" = OrderedDict()
_TTS_CACHE_LOCK = threading.Lock()
_TTS_CACHE_BYTES = 0


def _tts_cache_key(text: str, cfg: VoiceEdgeSettings) -> tuple[str, str, int, str] | None:
    # Numeric IDs, quoted private text and long prose should not be cached.
    if (cfg.tts_cache_max_bytes <= 0 or cfg.tts_cache_ttl_sec <= 0
            or not 0 < len(text) <= cfg.tts_cache_max_chars
            or any(ch.isdigit() or ch in "@\\/" for ch in text)):
        return None
    return (cfg.base_url, cfg.voice, cfg.output_rate, text)


def _tts_cache_get(key: tuple[str, str, int, str] | None) -> bytes | None:
    global _TTS_CACHE_BYTES
    if key is None:
        return None
    now = time.monotonic()
    with _TTS_CACHE_LOCK:
        item = _TTS_CACHE.get(key)
        if item is None:
            return None
        data, expiry = item
        if now >= expiry:
            _TTS_CACHE.pop(key, None)
            _TTS_CACHE_BYTES -= len(data)
            return None
        _TTS_CACHE.move_to_end(key)
        return data


def _tts_cache_put(key: tuple[str, str, int, str] | None, pcm: bytes, cfg: VoiceEdgeSettings) -> None:
    global _TTS_CACHE_BYTES
    if key is None or not pcm or len(pcm) > cfg.tts_cache_max_bytes:
        return
    with _TTS_CACHE_LOCK:
        old = _TTS_CACHE.pop(key, None)
        if old:
            _TTS_CACHE_BYTES -= len(old[0])
        while _TTS_CACHE and _TTS_CACHE_BYTES + len(pcm) > cfg.tts_cache_max_bytes:
            _, (evicted, _) = _TTS_CACHE.popitem(last=False)
            _TTS_CACHE_BYTES -= len(evicted)
        _TTS_CACHE[key] = (pcm, time.monotonic() + cfg.tts_cache_ttl_sec)
        _TTS_CACHE_BYTES += len(pcm)


@asynccontextmanager
async def voice_edge_tts_batch_client(cfg: VoiceEdgeSettings):
    """Reuse one local SSH-forwarded HTTP connection across a whole reply.

    Caller owns the session and closes it after playback. The local TLS/token
    restrictions stay exactly the same; no parallel extra infer requests.
    """
    cfg.validate()
    timeout = httpx.Timeout(cfg.read_timeout, connect=cfg.connect_timeout)
    limits = httpx.Limits(max_connections=2, max_keepalive_connections=1)
    async with httpx.AsyncClient(timeout=timeout, limits=limits, trust_env=False) as client:
        yield client


async def voice_edge_tts_piece_pcm(
    text: str, cfg: VoiceEdgeSettings, *, client: httpx.AsyncClient | None = None
) -> tuple[bytes, int]:
    """Synthesize a phrase: measure first PCM, cache safe short replies.

    The original terminal protocol still requires a complete phrase before
    sending it. First-byte timing is diagnostic, *not* terminal first sound.
    """
    text = str(text or "").strip()
    if not text:
        raise VoiceEdgeError("TTS 文本为空")
    # The payload alone changes. Caller-visible transcripts/history remain intact.
    original_text = text
    if cfg.normalize_numbers:
        text = normalize_for_tts(text)
    cfg.validate()
    # Preserve original privacy policy: never cache utterances rewritten from
    # numeric or otherwise specially formatted source text.
    cache_key = _tts_cache_key(text, cfg) if text == original_text else None
    cached = _tts_cache_get(cache_key)
    if cached is not None:
        print(f"[VOICE-EDGE-CACHE] hit chars={len(text)} bytes={len(cached)} rate=24000", flush=True)
        return cached, 24000

    headers = {"Authorization": cfg.bearer(), "Content-Type": "application/json"}
    payload = {"text": text, "voice": cfg.voice}
    started = time.perf_counter()

    async def _request(http_client: httpx.AsyncClient) -> tuple[bytes, int]:
        endpoint = "/v1/tts/stream"
        try:
            async with http_client.stream(
                "POST", cfg.base_url + endpoint, headers=headers, json=payload
            ) as response:
                if response.status_code in {404, 405} and not cfg.strict_stream:
                    endpoint = "/v1/tts"
                else:
                    response.raise_for_status()
                    header_ms = round((time.perf_counter() - started) * 1000)
                    actual_voice = response.headers.get("X-Voice-Used", "").strip().lower()
                    if (actual_voice or cfg.voice == 'yue') and actual_voice != cfg.voice:
                        raise VoiceEdgeError("Voice Edge 使用的实际音色不匹配")
                    ctype = response.headers.get("Content-Type", "").split(";")[0].strip().lower()
                    audio = bytearray()
                    first_byte_ms = None
                    blocks = 0
                    async for block in response.aiter_bytes():
                        if block:
                            if first_byte_ms is None:
                                first_byte_ms = round((time.perf_counter() - started) * 1000)
                            audio.extend(block)
                            blocks += 1
                        if len(audio) > cfg.max_wav_bytes:
                            raise VoiceEdgeError("Voice Edge 流式音频超过安全上限")
                    data = bytes(audio)
                    if not data:
                        raise VoiceEdgeError("Voice Edge 返回空语音")
                    if data[:4] == b"RIFF" or ctype in {"audio/wav", "audio/x-wav"}:
                        pcm, rate = decode_voice_wav(data)
                    elif ctype in {
                        "application/octet-stream", "audio/pcm", "audio/l16",
                        "audio/x-pcm", "audio/raw", "application/x-pcm",
                    }:
                        if len(data) % 2:
                            raise VoiceEdgeError("Voice Edge 流式 PCM 为奇数字节")
                        pcm, rate = data, _raw_pcm_rate(response.headers)
                    else:
                        raise VoiceEdgeError(
                            f"Voice Edge /v1/tts/stream 返回未知 Content-Type={ctype or '<empty>'}"
                        )
                    if rate != 24000:
                        raise VoiceEdgeError(
                            f"Voice Edge 流式音频应为原生24kHz，实际={rate}Hz"
                        )
                    total_ms = round((time.perf_counter() - started) * 1000)
                    print(
                        f"[VOICE-EDGE-PERF] chars={len(text)} header_ms={header_ms} "
                        f"first_pcm_ms={first_byte_ms} full_phrase_ms={total_ms} "
                        f"blocks={blocks} audio_s={len(pcm)/48000:.2f} cache=miss",
                        flush=True,
                    )
                    _tts_cache_put(cache_key, pcm, cfg)
                    return pcm, rate
        except httpx.HTTPStatusError as exc:
            raise VoiceEdgeError(
                f"Voice Edge TTS stream HTTP {exc.response.status_code}"
            ) from exc
        except (httpx.TimeoutException, httpx.TransportError) as exc:
            raise VoiceEdgeError(f"Voice Edge TTS 连接失败: {type(exc).__name__}: {exc}") from exc

        # Same local engine diagnostic compatibility only; no cloud fallback.
        if endpoint == "/v1/tts":
            response = await http_client.post(cfg.base_url + endpoint, headers=headers, json=payload)
            response.raise_for_status()
            actual_voice = response.headers.get('X-Voice-Used', '').strip().lower()
            if (actual_voice or cfg.voice == 'yue') and actual_voice != cfg.voice:
                raise VoiceEdgeError('Voice Edge 使用的实际音色不匹配')
            pcm, rate = decode_voice_wav(response.content)
            _tts_cache_put(cache_key, pcm, cfg)
            return pcm, rate
        raise VoiceEdgeError("Voice Edge TTS endpoint selection failed")

    if client is not None:
        return await _request(client)
    async with voice_edge_tts_batch_client(cfg) as owned_client:
        return await _request(owned_client)


async def voice_edge_tts_pcm(text: str, cfg: VoiceEdgeSettings) -> tuple[bytes, int]:
    """Full-buffer local TTS for Kitchen/audio-cache and diagnostic consumers."""
    # Numeric-aware split_text keeps dates, times and amounts whole; each
    # completed piece is normalized just before its TTS HTTP request.
    pieces = split_text(text, cfg.chunk_chars)
    chunks: list[bytes] = []
    async with voice_edge_tts_batch_client(cfg) as tts_client:
        for piece in pieces:
            chunk, rate = await voice_edge_tts_piece_pcm(piece, cfg, client=tts_client)
            if rate != 24000:
                raise VoiceEdgeError("Voice Edge TTS sample rate drift")
            chunks.append(chunk)
    pcm = b"".join(chunks)
    if not pcm:
        raise VoiceEdgeError("Voice Edge 返回空语音")
    print(
        f"[VOICE-EDGE-TTS] voice={cfg.voice} endpoint=stream "
        f"pieces={len(pieces)} bytes={len(pcm)} rate=24000"
    )
    return pcm, 24000
