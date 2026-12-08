"""Explicit, device-scoped, rolling natural voice conversation mode.

This is ONLY an authorization state.  It does not record ambient audio, bypass
hardware follow-up arm tokens, or create another OpenClaw conversation.
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass


def _compact(text: str) -> str:
    return re.sub(r"[\s，。,.！？?!！：:；;、\"“”‘’（）()]+", "", str(text or "")).lower()


def natural_dialog_intent(text: str, *, active: bool) -> str | None:
    """Narrow opt-in / opt-out commands, never inferred from topical chat."""
    value = _compact(text)
    for prefix in ("逐光同学", "逐光"):
        if value.startswith(prefix):
            value = value[len(prefix):]
            break
    for prefix in ("请你", "请", "帮我", "我们", "咱们", "现在", "你"):
        if value.startswith(prefix):
            value = value[len(prefix):]
            break
    if value in {
        "开启连续对话", "开启连续对话模式", "开始连续对话",
        "进入连续对话模式", "开启长对话", "开启长对话模式",
        "进入长对话模式", "开始长对话", "开启自然对话模式",
        "开始自然对话", "进入自然对话模式", "开启持续对话模式",
        # SenseVoice can confuse 连续 with 联系, as observed on the real device.
        "开启联系对话模式", "开启联系对话", "进入联系对话模式",
    }:
        return "start"
    if active and value in {
        "结束连续对话", "结束连续对话模式", "退出连续对话",
        "退出连续对话模式", "结束长对话", "退出长对话模式",
        "退出自然对话模式", "关闭连续对话模式", "停止连续对话",
    }:
        return "stop"
    return None


def natural_dialog_explicit_continuation(text: str) -> bool:
    """Only unmistakable controls to continue *this* reply bypass semantic AI.

    Short deictics (e.g. 那昨天呢) and ordinary new questions need the Context
    Judge: they are not proof that the device was addressed. This is a small
    command optimization, not a topical keyword classifier.
    """
    value = _compact(text)
    for prefix in ("逐光同学", "逐光"):
        if value.startswith(prefix):
            value = value[len(prefix):]
            break
    for prefix in ("请你", "请", "你", "帮我", "麻烦你"):
        if value.startswith(prefix):
            value = value[len(prefix):]
            break
    return value in {
        "继续说", "继续讲", "接着说", "接着讲",
        "接着说吧", "接着讲吧", "继续说下去", "继续讲下去",
        "继续刚才的话题", "继续刚才的内容",
        "再详细一点", "说详细一点", "再具体一点",
        "展开说说", "详细讲讲",
    }


def natural_dialog_voice_quality(text: str, snr_db: float) -> bool:
    """Only reject clear low-SNR junk, not ordinary short conversational turns."""
    value = _compact(text)
    if snr_db < 7.0:
        return False
    # Reject single-character fragments like '我。'. Preserve free-form
    # two-character replies when the acoustic signal is especially clean;
    # do not impose a topical keyword whitelist on a genuine conversation.
    return len(value) >= 3 or (len(value) >= 2 and snr_db >= 12.0)


@dataclass
class NaturalDialogState:
    active: bool = False
    started_at: float = 0.0
    max_duration_sec: float = 0.0  # 0 = no cumulative deadline; each listening window still expires
    noise_strikes: int = 0
    last_reason: str = "boot"

    def start(self, max_duration_sec: float, *, now: float | None = None) -> None:
        self.active = True
        self.started_at = time.monotonic() if now is None else now
        self.max_duration_sec = max(0.0, float(max_duration_sec))
        self.noise_strikes = 0
        self.last_reason = "user_start"

    def stop(self, reason: str) -> None:
        self.active = False
        self.started_at = 0.0
        self.noise_strikes = 0
        self.last_reason = reason

    def is_active(self, *, now: float | None = None) -> bool:
        if not self.active:
            return False
        current = time.monotonic() if now is None else now
        if self.max_duration_sec > 0 and current - self.started_at >= self.max_duration_sec:
            self.stop("maximum_duration")
            return False
        return True

    def noise_retry(self, *, limit: int = 2) -> bool:
        if not self.is_active():
            return False
        self.noise_strikes += 1
        if self.noise_strikes > limit:
            self.stop("repeated_low_quality")
            return False
        return True

    def accepted_turn(self) -> None:
        self.noise_strikes = 0
