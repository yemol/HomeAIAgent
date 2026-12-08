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
    timeout_retry_used: bool = False

    def reset_chain(self, reason: str = "reset") -> None:
        self.turns.clear()
        self.armed = False
        self.expires_at = 0.0
        self.arm_started_at = 0.0
        self.arm_id = ""
        self.timeout_retry_used = False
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
        # A completed user/assistant turn begins a new recovery budget.
        self.timeout_retry_used = False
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

    def rearm_after_judge_timeout(self, timeout_sec: float) -> str:
        """Allow ONE new no-wake window after a transient Judge timeout.

        A failed decision never enters the primary conversation; a fresh arm
        token is required so the old one cannot be replayed. On a second
        timeout the window stays closed, avoiding an indefinite listen loop.
        """
        if self.timeout_retry_used or not self.turns or self.armed:
            return ""
        self.timeout_retry_used = True
        token = self.arm(timeout_sec)
        if token:
            self.last_reason = "judge_timeout_retry"
        return token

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
    # A narrow explicit correction can bypass the separate Judge only when
    # the mistaken expression is grounded in the LAST turn. Otherwise the
    # semantic Judge remains authoritative; this is not a topic whitelist.
    if estimated_snr_db >= 12.0 and recent_turns and len(compact) <= 100:
        correction = re.fullmatch(
            r"(?:我(?:刚才|之前)?(?:说|问|指)的?(?:是)?|刚才我(?:说|问)的?(?:是)?|我想说的是)"
            r"(?P<intended>[^，,。！？?!]{2,32})[，,]\s*(?:而)?不是"
            r"(?P<mistaken>[^，,。！？?!]{2,32})"
            r"(?:[。！？?!，,](?P<tail>.*))?",
            str(transcript or "").strip(),
        )
        if correction:
            intended = _compact_voice_command(correction.group("intended"))
            mistaken = _compact_voice_command(correction.group("mistaken"))
            tail = _compact_voice_command(correction.group("tail") or "")
            simple_restate = not tail or bool(re.fullmatch(
                r"(?:请|麻烦|帮我|你)?(?:重新|再|按这个)(?:说|讲|回答)"
                r"(?:一遍|一下|一次|吧)?", tail,
            ))
            last_turn = recent_turns[-1]
            last_context = _compact_voice_command(
                str(last_turn.get("user") or "") + " " +
                str(last_turn.get("assistant") or "")
            )
            if (simple_restate and intended != mistaken and
                    len(mistaken) >= 2 and mistaken in last_context):
                return "correction"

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
    # A focused context reduces Judge latency without replacing the LLM's
    # semantic judgment with brittle topic keywords. Preserve both ends of
    # long tool-heavy responses for references and corrections.
    def compact_context(text: str, limit: int) -> str:
        text = str(text or "").strip()
        if len(text) <= limit:
            return text
        head = limit // 2
        return text[:head] + " … " + text[-(limit - head):]

    compact_turns = []
    for item in turns[-3:]:
        user = compact_context(item.get("user"), 240)
        assistant = compact_context(item.get("assistant"), 680)
        if user and assistant:
            compact_turns.append({"user": user, "assistant": assistant})

    context_json = json.dumps(compact_turns, ensure_ascii=False, separators=(",", ":"))
    candidate_json = json.dumps(str(candidate or "").strip(), ensure_ascii=False)
    return f"""你是 HomeAIAgent Follow-up Context Judge，负责判断一段免唤醒候选语音是否值得继续当前对话。

目标：保持自然、适度宽松的多轮交流，只拦截明显脱离上下文的语音。候选语音发生在上一轮回答后的短暂追问窗口内，不要求重复唤醒词。

判断原则（理解语义，不使用固定关键词或严格的字面匹配）：
1. 如果候选语音能够自然承接最近的提问、回答或正在进行的任务，就 continue。允许省略主语、代词指代、简短追问、补充条件、表示赞同/反对、纠正，以及围绕同一件事转向相邻角度；不必每句都直接引用上一轮的词。
2. 自然延伸也算继续：例如聊完金价后问是否适合买入；聊完游戏推荐后问有没有适合女生玩的；聊完菜谱后问食材能否替换。它们不必与上一句严格同题，但应存在能解释清楚的具体对话联系。
3. 如果上一轮助手提出选择或确认问题，用户针对该问题的简短回答也 continue。对没有提问背景的“嗯”“好”等纯背景应声，不能仅凭声音存在就 continue。
4. 如果候选语音明显是独立的新话题、旁人闲聊、电视台词、与当前任务无关的陈述/指令，或者完全找不到可解释的关联，就 ignore。不能因为同一宽泛领域、几个重复词或句子本身是个合理问题而自动放行。
5. 对边界情况不要过分苛刻：只要能说明具体、合理的承接关系，且没有明显无关证据，优先 continue；如果只能牵强附会、完全缺少联系，选择 ignore。文本无法可靠识别说话人，不要假装能辨认声纹。
6. 只做判定，不回答候选语音，不调用工具，不改动已有会话。

最近对话（按时间先后排列，最后一条最接近当前）：
{context_json}

候选语音：
{candidate_json}

只输出一行合法 JSON，不要 Markdown。两种输出格式示例：
{{"decision":"continue","reason":"与上轮回答中的价格判断自然相关"}}
或者
{{"decision":"ignore","reason":"独立闲聊，与当前话题无关"}}
"""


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
