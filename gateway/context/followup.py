from __future__ import annotations

import json
import re
import secrets
import time
from dataclasses import dataclass, field
from typing import Any


@dataclass
class FollowUpTurn:
    user: str
    assistant: str


@dataclass
class FollowUpState:
    """Ephemeral in-memory continuation state for one companion connection.

    This object never creates or owns an OpenClaw conversation. It only gates
    whether a no-wake utterance is allowed to enter the already-existing voice
    conversation.
    """

    turns: list[FollowUpTurn] = field(default_factory=list)
    armed: bool = False
    expires_at: float = 0.0
    arm_started_at: float = 0.0
    arm_id: str = ""
    last_reason: str = "boot"
    max_turns: int = 4

    def reset_chain(self, reason: str = "reset") -> None:
        self.turns.clear()
        self.armed = False
        self.expires_at = 0.0
        self.arm_started_at = 0.0
        self.arm_id = ""
        self.last_reason = reason

    def close_window(self, reason: str = "closed") -> None:
        self.armed = False
        self.expires_at = 0.0
        self.arm_started_at = 0.0
        self.arm_id = ""
        self.last_reason = reason

    def record_turn(self, user: str, assistant: str) -> None:
        user_text = str(user or "").strip()
        assistant_text = str(assistant or "").strip()
        if not user_text or not assistant_text:
            return
        self.turns.append(FollowUpTurn(user=user_text, assistant=assistant_text))
        if len(self.turns) > max(1, int(self.max_turns)):
            del self.turns[: len(self.turns) - int(self.max_turns)]

    def arm(
        self,
        timeout_sec: float,
        *,
        now: float | None = None,
        arm_id: str | None = None,
    ) -> str:
        current = time.monotonic() if now is None else float(now)
        timeout = max(0.0, float(timeout_sec))
        self.armed = bool(self.turns) and timeout > 0.0
        self.arm_started_at = current if self.armed else 0.0
        self.expires_at = current + timeout if self.armed else 0.0
        token = str(arm_id or "").strip() or secrets.token_hex(8)
        self.arm_id = token if self.armed else ""
        self.last_reason = "armed" if self.armed else "arm_skipped"
        return self.arm_id

    def authorize_latched_candidate(
        self,
        arm_id: str,
        *,
        arrival_grace_sec: float,
        now: float | None = None,
    ) -> tuple[bool, str]:
        """Authorize a follow-up that was latched on-device before expiry.

        The companion deliberately uploads only after Mic/I2S has stopped. A
        long utterance can therefore reach Gateway after the 10-second *start*
        window has expired. The one-shot arm id proves which window the device
        latched locally; a bounded arrival grace prevents indefinitely stale
        uploads from being accepted.
        """
        incoming = str(arm_id or "").strip()
        if not self.armed or not self.arm_id:
            return False, "not_armed"
        if not incoming or incoming != self.arm_id:
            return False, "arm_id_mismatch"

        current = time.monotonic() if now is None else float(now)
        grace = max(0.0, float(arrival_grace_sec))
        if current > self.expires_at + grace:
            self.close_window("latched_candidate_too_late")
            return False, "arrival_grace_expired"

        self.close_window("candidate_started")
        return True, "latched_arm_match"

    def is_active(self, *, now: float | None = None) -> bool:
        if not self.armed:
            return False
        current = time.monotonic() if now is None else float(now)
        if current >= self.expires_at:
            self.close_window("expired")
            return False
        return True

    def remaining_sec(self, *, now: float | None = None) -> float:
        if not self.is_active(now=now):
            return 0.0
        current = time.monotonic() if now is None else float(now)
        return max(0.0, self.expires_at - current)

    def context_payload(self) -> list[dict[str, str]]:
        return [
            {"user": turn.user, "assistant": turn.assistant}
            for turn in self.turns
        ]


def _compact_voice_command(transcript: str) -> str:
    """Only normalize insignificant punctuation/space, never paraphrase ASR."""
    return re.sub(r"[\s，。,.！？?!！：:；;、\"“”‘’（）()]+", "", str(transcript or "")).lower()


def is_semantically_empty_utterance(transcript: str) -> bool:
    """SenseVoice can return a period for silence. Do not submit it to LLM."""
    return not bool(re.search(r"[\u4e00-\u9fffA-Za-z0-9]", str(transcript or "")))


def followup_quick_action(
    transcript: str,
    *,
    has_context: bool,
    has_replay_audio: bool,
    estimated_snr_db: float = 99.0,
    recent_turns: list[dict[str, str]] | None = None,
) -> str | None:
    """Strictly limited, safe no-LLM intent shortcuts for *armed* follow-ups.

    Caller MUST have already checked the device's one-shot arm authorization.
    This helper does not authorize a fresh PTT or an unrelated new topic.
    Less clear text still goes through the isolated OpenClaw Context Judge.
    """
    if not has_context or estimated_snr_db < 6.0:
        return None
    compact = _compact_voice_command(transcript)
    if has_replay_audio and compact in {
        "再说一次", "再说一遍", "再讲一遍", "重复一遍", "重复一下", "再重复一次",
        "重新说一遍", "重新讲一遍", "没听清再说一遍", "没听清再说一次",
        "刚才没听清再说一遍", "刚才没听清再说一次", "你再说一遍", "你再说一次",
    }:
        return "repeat"
    if compact in {
        "继续说", "继续讲", "接着说", "接着讲", "接着说吧", "接着讲吧",
        "继续刚才的话题", "继续刚才的内容", "继续说下去", "继续讲下去",
        "再详细一点", "说详细一点", "再具体一点", "展开说说", "详细讲讲",
        "那为什么呢", "为什么会这样", "那然后呢", "接下来呢",
        "那昨天呢", "那前天呢", "那明天呢", "那之前呢", "上一条呢",
    }:
        return "continue"

    # Longer no-wake questions are normally judged by an isolated LLM. For a
    # very narrow subset, a strong topical anchor in the *last spoken reply*
    # is enough to avoid a flaky 12-second judge round-trip. Explicit actions,
    # low-SNR input, unrelated topics, and uncertain references still go to
    # the original fail-closed Context Judge.
    if estimated_snr_db < 10.0 or not recent_turns or not 7 <= len(compact) <= 44:
        return None
    if not compact.startswith(("那", "那么", "所以")):
        return None
    if not (
        str(transcript or "").rstrip().endswith(("？", "?", "吗", "呢"))
        or compact.endswith(("多少", "多高", "多久", "怎么", "为什么", "哪里"))
    ):
        return None
    if any(term in compact for term in (
        "转账", "支付", "付款", "下单", "购买", "删除", "清空", "关机", "注销",
        "发邮件", "发送", "设置", "修改", "改成", "锁门", "开门", "记住", "保存",
        "执行", "解锁", "重置", "上传", "下载", "启动", "关闭", "打开",
    )):
        return None

    last_reply = _compact_voice_command(str(recent_turns[-1].get("assistant") or ""))
    # Two-character anchors are intentionally conservative, not a general
    # keyword-matching ASR gate. Unrelated questions go to the LLM Judge.
    salient_anchors = (
        "高位", "低位", "金价", "股价", "利率", "价格", "涨幅", "跌幅",
        "续航", "电量", "电池", "功耗", "时长", "配方", "菜谱", "备菜",
        "天气", "温度", "音量", "模型", "音质", "语音", "舵机", "设备",
        "流程", "报告", "课程", "学生", "老师", "股票", "游戏", "版本",
    )
    if any(anchor in compact and anchor in last_reply for anchor in salient_anchors):
        return "continue"
    return None


def build_followup_judge_prompt(
    turns: list[dict[str, str]],
    candidate: str,
) -> str:
    compact_turns = []
    for item in turns[-4:]:
        user = str(item.get("user") or "").strip()
        assistant = str(item.get("assistant") or "").strip()
        if user and assistant:
            compact_turns.append({"user": user, "assistant": assistant})

    context_json = json.dumps(compact_turns, ensure_ascii=False, separators=(",", ":"))
    candidate_json = json.dumps(str(candidate or "").strip(), ensure_ascii=False)
    return f"""你是 HomeAIAgent A5.0 Follow-up Context Judge。\n\n任务：判断“候选语音”是否是当前会话上下文的自然延续。\n\n硬规则：\n1. 只允许语义上依赖、追问、补充、修正、指代或继续执行当前上下文的内容。\n2. 任何新主题、旁人说话、电视/环境语音、无法确定指向、纯闲聊插入，全部 ignore。\n3. 不要因为候选语音本身是一个合理问题就 continue。它必须和当前上下文存在明确逻辑关系。\n4. 有歧义时选择 ignore。\n5. 不回答候选语音本身，不调用工具，不扩展任务。\n\n当前会话最近轮次：\n{context_json}\n\n候选语音：\n{candidate_json}\n\n只输出一行 JSON，不要 Markdown：\n{{\"decision\":\"continue\"|\"ignore\",\"reason\":\"简短原因\"}}\n"""


def parse_followup_decision(raw: Any) -> tuple[str, str]:
    text = str(raw or "").strip()
    if not text:
        return "ignore", "empty_judge_output"

    # Accept strict JSON, fenced JSON, or a response containing one object.
    text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\s*```$", "", text)
    start = text.find("{")
    end = text.rfind("}")
    if start >= 0 and end > start:
        text = text[start : end + 1]

    try:
        payload = json.loads(text)
    except Exception:
        return "ignore", "invalid_judge_json"

    if not isinstance(payload, dict):
        return "ignore", "invalid_judge_shape"

    decision = str(payload.get("decision") or "").strip().lower()
    reason = str(payload.get("reason") or "").strip()[:160]
    if decision != "continue":
        return "ignore", reason or "judge_rejected"
    return "continue", reason or "context_continuation"
