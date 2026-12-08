"""OpenClaw Chat SSE -> bounded text/TTS/playback pipeline (Python 3.9+).

No OpenClaw tool results, reasoning or commentary are sent to speech.  The
request owner is responsible for user/session routing, notification fences,
terminal audio ACKs and failure reporting.  Never retry a partially executed
agent turn here: it may already have performed side-effecting tool calls.
"""
from __future__ import annotations

import asyncio
import json
import math
import struct
import time
from dataclasses import dataclass
from typing import Any, AsyncIterable, Awaitable, Callable, AsyncIterator


class StreamVoiceError(RuntimeError):
    pass


class SentenceBuffer:
    def __init__(self, comma_chars: int = 32):
        self.pending = ""
        self.comma_chars = comma_chars

    def feed(self, delta: str) -> list[str]:
        phrases = []
        for char in delta:
            self.pending += char
            visible = len(self.pending.strip())
            hard = char in "。！？!?；;\n" and visible >= 2
            # A numeric comma might be a thousands separator (1,299), even
            # when the SSE delta ends exactly after the comma. Wait for a real
            # sentence boundary rather than splitting the number here.
            numeric_comma = (char == "," and len(self.pending) >= 2
                             and self.pending[-2].isdigit())
            soft = char in "，,、" and visible >= self.comma_chars and not numeric_comma
            if hard or soft:
                phrase = self.pending.strip()
                if phrase:
                    phrases.append(phrase)
                self.pending = ""
        return phrases

    def finish(self) -> str:
        phrase = self.pending.strip()
        self.pending = ""
        return phrase


async def iter_chat_text(lines: AsyncIterable[str]):
    """Read SSE with strict [DONE]/finish semantics; no speculative tool speech."""
    data_lines: list[str] = []
    event = ""
    done_seen = False
    finished = False
    response_text_seen = False

    def parse(payload: str, label: str) -> tuple[list[str], bool]:
        nonlocal finished, response_text_seen
        if payload == "[DONE]":
            return [], True
        try:
            body = json.loads(payload)
        except (ValueError, TypeError) as exc:
            raise StreamVoiceError("invalid OpenClaw SSE JSON") from exc
        if not isinstance(body, dict):
            raise StreamVoiceError("OpenClaw SSE event is not an object")
        if label in {"error", "response.failed"} or body.get("error"):
            raise StreamVoiceError("OpenClaw SSE failed: {}".format(str(body.get("error", body))[:180]))
        parts = []
        choices = body.get("choices") or []
        for choice in choices:
            if not isinstance(choice, dict) or choice.get("index", 0) != 0:
                continue
            reason = choice.get("finish_reason")
            if reason in {"length", "content_filter"}:
                raise StreamVoiceError("OpenClaw SSE incomplete: {}".format(reason))
            if reason == "tool_calls":
                raise StreamVoiceError("unexpected external tool call in voice stream")
            if reason == "stop":
                finished = True
            delta = choice.get("delta") or {}
            if not isinstance(delta, dict):
                continue
            if delta.get("tool_calls") or delta.get("function_call"):
                raise StreamVoiceError("unexpected external tool metadata in voice stream")
            text = delta.get("content")
            if isinstance(text, str) and text:
                parts.append(text)
                response_text_seen = True
            elif isinstance(text, list):
                for item in text:
                    if isinstance(item, dict) and item.get("type") in {"text", "text_delta"}:
                        text_part = item.get("text", "")
                        if isinstance(text_part, str) and text_part:
                            parts.append(text_part)
                            response_text_seen = True
        return parts, False

    async for raw in lines:
        line = raw.rstrip("\r\n")
        if line.startswith(":"):
            continue
        if line.startswith("event:"):
            event = line[6:].strip()
            continue
        if line.startswith("data:"):
            data_lines.append(line[5:].lstrip(" "))
            continue
        if line or not data_lines:
            continue
        parts, is_done = parse("\n".join(data_lines), event)
        data_lines.clear()
        event = ""
        for part in parts:
            yield part
        if is_done:
            done_seen = True
            break
    if data_lines and not done_seen:
        parts, is_done = parse("\n".join(data_lines), event)
        for part in parts:
            yield part
        done_seen = is_done
    if not done_seen or not finished or not response_text_seen:
        raise StreamVoiceError("OpenClaw SSE did not finish a nonempty assistant reply")


def _edge_silence_bytes(pcm: bytes, *, trailing: bool, rate: int = 24000,
                        frame_ms: int = 10, threshold: int = 220,
                        max_scan_ms: int = 900) -> int:
    """Count only truly quiet PCM16 frames at an edge; never scan mid-speech.

    The fixed threshold is intentionally conservative (~-43 dBFS RMS), so
    quiet consonants/noisy endings are kept rather than clipped.
    """
    frame_size = (rate * frame_ms // 1000) * 2
    if not pcm or frame_size <= 0:
        return 0
    count = min(len(pcm) // frame_size, max_scan_ms // frame_ms)
    quiet_bytes = 0
    for i in range(count):
        pos = len(pcm) - (i + 1) * frame_size if trailing else i * frame_size
        frame = pcm[pos:pos + frame_size]
        samples = struct.unpack('<{}h'.format(len(frame) // 2), frame)
        # RMS is more reliable than a single-sample peak for breathing/noise.
        rms = math.sqrt(sum(int(x) * int(x) for x in samples) / len(samples))
        if rms > threshold:
            break
        quiet_bytes += frame_size
    return quiet_bytes


def join_pcm_smooth(parts: list[bytes], *, rate: int = 24000) -> bytes:
    """Join separately synthesized Vivian utterances without excessive padding.

    The terminal still receives ONE stable tts.start/end sequence for the
    entire reply. Keep a modest natural gap (90 ms trailing + 20 ms leading)
    and never remove terminal silence after the final phrase.
    """
    if not parts:
        return b''
    if any(not item or len(item) % 2 for item in parts):
        raise StreamVoiceError('invalid PCM part while joining Vivian speech')
    if len(parts) == 1:
        return parts[0]
    combined = bytearray(parts[0])
    for part in parts[1:]:
        trailing_quiet = _edge_silence_bytes(combined, trailing=True, rate=rate)
        leading_quiet = _edge_silence_bytes(part, trailing=False, rate=rate)
        keep_tail = rate * 2 * 90 // 1000
        keep_head = rate * 2 * 20 // 1000
        trim_tail = max(0, trailing_quiet - keep_tail)
        trim_head = max(0, leading_quiet - keep_head)
        if trim_tail:
            del combined[-trim_tail:]
        combined.extend(part[trim_head:])
    return bytes(combined)


async def iter_continuous_pcm_blocks(
    parts: AsyncIterable[tuple[bytes, int]],
    *,
    rate: int = 24000,
    segment_seconds: float = 4.0,
    retain_ms: int = 900,
) -> AsyncIterator[bytes]:
    """Join Vivian groups while emitting bounded PCM chunks before TTS ends.

    Retaining the final 900ms of the current group allows trimming redundant
    sentence-edge quiet *before* that region is sent to an irreversible speaker.
    The emitted chunks are byte-perfect contiguous slices of the joined PCM.
    """
    segment_bytes = (int(round(rate * segment_seconds)) * 2) & ~1
    retain_bytes = (int(round(rate * retain_ms / 1000.0)) * 2) & ~1
    if segment_bytes < 1024 or retain_bytes >= segment_bytes:
        raise ValueError("bad PCM streaming segment/retention")
    buffered = bytearray()
    seen = False
    async for pcm, sample_rate in parts:
        if sample_rate != rate or not pcm or len(pcm) % 2:
            raise StreamVoiceError("invalid Vivian PCM stream piece")
        if seen and buffered:
            buffered = bytearray(join_pcm_smooth([bytes(buffered), pcm], rate=rate))
        else:
            buffered.extend(pcm)
            seen = True
        while len(buffered) >= segment_bytes + retain_bytes:
            yield bytes(buffered[:segment_bytes])
            del buffered[:segment_bytes]
    if not seen:
        raise StreamVoiceError("Vivian yielded no PCM")
    while buffered:
        size = min(segment_bytes, len(buffered)) & ~1
        if not size:
            break
        yield bytes(buffered[:size])
        del buffered[:size]


@dataclass
class StreamVoiceResult:
    full_text: str
    spoken_text: str
    pcm: bytes
    phrase_count: int
    first_delta_ms: int | None
    first_phrase_ms: int | None
    first_pcm_ms: int | None
    first_play_submit_ms: int | None
    model_done_ms: int
    playback_done_ms: int
    sample_rate: int = 24000
    playback_sequences: int = 0


async def process_streamed_voice(
    lines: AsyncIterable[str],
    synthesize: Callable[[str], Awaitable[tuple[bytes, int]]],
    play: Callable[[bytes, int, bool], Awaitable[None]],
    *,
    max_chars: int = 600,
    queue_size: int = 3,
    playback_mode: str = "incremental",
    smooth_group_chars: int = 72,
    play_continuous: Callable[[AsyncIterable[tuple[bytes, int]], Callable[[], None]], Awaitable[None]] | None = None,
) -> StreamVoiceResult:
    """Produce SSE text, synthesize ahead, and play sequentially.

    synthesize may run while playback of the previous phrase is active.  Only
    one playback coroutine runs for a turn. The surrounding Gateway still owns
    exclusive device handling, audio-route failover and turn completion.
    """
    if max_chars < 1 or queue_size < 1:
        raise ValueError("invalid voice stream limits")
    if playback_mode not in {"incremental", "smooth", "continuous"}:
        raise ValueError("invalid voice playback mode")
    if playback_mode == "continuous" and play_continuous is None:
        raise ValueError("continuous playback requires a dynamic speaker callback")
    if not 20 <= smooth_group_chars <= 180:
        raise ValueError("invalid smooth grouping limit")
    started = time.perf_counter()
    text_queue: asyncio.Queue[str | None] = asyncio.Queue(maxsize=queue_size)
    pcm_queue: asyncio.Queue[tuple[bytes, int] | None] = asyncio.Queue(maxsize=queue_size)
    raw_chunks: list[str] = []
    pcm_segments: list[bytes] = []
    first_delta_ms = None
    first_phrase_ms = None
    first_pcm_ms = None
    first_play_submit_ms = None
    model_done_ms = 0
    phrase_count = 0
    playback_sequences = 0

    def since_start() -> int:
        return int((time.perf_counter() - started) * 1000)

    async def emit(segment: str):
        nonlocal first_phrase_ms
        segment = segment.strip()
        if not segment:
            return
        if first_phrase_ms is None:
            first_phrase_ms = since_start()
        await text_queue.put(segment)

    async def producer():
        nonlocal first_delta_ms, model_done_ms
        segmenter = SentenceBuffer()
        count = 0
        trimmed = False
        raw_count = 0
        smooth_pending = ""

        async def submit_segment(sentence: str):
            nonlocal smooth_pending
            if playback_mode == "incremental":
                await emit(sentence)
                return
            # Retain natural complete-sentence boundaries, but avoid generating
            # a separate TTS request for every 8-20-character sentence.
            smooth_pending += sentence
            if len(smooth_pending) >= smooth_group_chars:
                await emit(smooth_pending)
                smooth_pending = ""

        async for delta in iter_chat_text(lines):
            raw_chunks.append(delta)
            raw_count += len(delta)
            if first_delta_ms is None:
                first_delta_ms = since_start()
            if count < max_chars:
                available = delta[:max_chars - count]
                count += len(available)
                for phrase in segmenter.feed(available):
                    await submit_segment(phrase)
            if raw_count > max_chars:
                trimmed = True
        model_done_ms = since_start()
        full = "".join(raw_chunks).strip()
        if not full:
            raise StreamVoiceError("OpenClaw emitted whitespace only")
        tail = segmenter.finish()
        if trimmed:
            if tail:
                await submit_segment(tail.rstrip() + "。")
            elif playback_mode == "incremental":
                # Legacy mode preserves its original end-of-turn marker.
                await emit("。")
            elif smooth_pending and smooth_pending[-1] not in "。！？!?；;":
                smooth_pending += "。"
        elif tail:
            await submit_segment(tail)
        if playback_mode in {"smooth", "continuous"} and smooth_pending:
            await emit(smooth_pending)
        await text_queue.put(None)

    async def tts_worker():
        nonlocal first_pcm_ms
        while True:
            phrase = await text_queue.get()
            try:
                if phrase is None:
                    await pcm_queue.put(None)
                    return
                pcm, rate = await synthesize(phrase)
                if rate != 24000 or not pcm or len(pcm) % 2:
                    raise StreamVoiceError("Vivian returned invalid native 24k PCM")
                if first_pcm_ms is None:
                    first_pcm_ms = since_start()
                await pcm_queue.put((pcm, rate))
            finally:
                text_queue.task_done()

    async def playback_worker():
        nonlocal first_play_submit_ms, phrase_count, playback_sequences
        if playback_mode == "continuous":
            assert play_continuous is not None

            def playback_started() -> None:
                nonlocal first_play_submit_ms
                if first_play_submit_ms is None:
                    first_play_submit_ms = since_start()

            async def parts():
                nonlocal phrase_count
                while True:
                    part = await pcm_queue.get()
                    try:
                        if part is None:
                            return
                        phrase_count += 1
                        pcm_segments.append(part[0])
                        yield part
                    finally:
                        pcm_queue.task_done()

            await play_continuous(parts(), playback_started)
            playback_sequences += 1
            return
        pending_pcm: list[bytes] = []
        while True:
            part = await pcm_queue.get()
            try:
                if part is None:
                    if playback_mode == "smooth" and pending_pcm:
                        # Single tts.start -> device slot refills -> final ACK.
                        # No per-sentence playback.done / queue reset dead air.
                        pcm = join_pcm_smooth(pending_pcm)
                        first_play_submit_ms = since_start()
                        await play(pcm, 24000, True)
                        pcm_segments.append(pcm)
                        playback_sequences += 1
                    return
                pcm, rate = part
                phrase_count += 1
                if playback_mode == "smooth":
                    pending_pcm.append(pcm)
                    continue
                if first_play_submit_ms is None:
                    first_play_submit_ms = since_start()
                await play(pcm, rate, phrase_count == 1)
                pcm_segments.append(pcm)
                playback_sequences += 1
            finally:
                pcm_queue.task_done()

    tasks = [asyncio.create_task(producer()), asyncio.create_task(tts_worker()), asyncio.create_task(playback_worker())]
    try:
        done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_EXCEPTION)
        for item in done:
            if not item.cancelled() and item.exception() is not None:
                raise item.exception()
        if pending:
            await asyncio.gather(*pending)
        raw_text = "".join(raw_chunks).strip()
        spoken_text = raw_text[:max_chars].rstrip() + "。" if len(raw_text) > max_chars else raw_text
        return StreamVoiceResult(
            full_text=raw_text, spoken_text=spoken_text,
            pcm=(join_pcm_smooth(pcm_segments) if playback_mode == "continuous" else b"".join(pcm_segments)), phrase_count=phrase_count,
            first_delta_ms=first_delta_ms, first_phrase_ms=first_phrase_ms,
            first_pcm_ms=first_pcm_ms, first_play_submit_ms=first_play_submit_ms,
            model_done_ms=model_done_ms, playback_done_ms=since_start(),
            playback_sequences=playback_sequences,
        )
    except BaseException:
        for task in tasks:
            if not task.done():
                task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        raise
