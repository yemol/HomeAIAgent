# HomeAIAgent Voice Edge | 连续语音 R1 优化说明

## 目标与边界

此版本以 2026-10-19 已通过 Mac mini 和 Air 实机联调的 Gateway P0.9 ASR ContractFix 版为起点。
仅针对识别后响应及无唤醒追问做小步改进：维持 SenseVoice INT8、Vivian INT4 原生 PCM16/24k、现有 NetworkSpeaker 双槽播放器和独立 18790/18791 隧道。**不更换模型，不新增云端语音，不变更 A6 observe，不改终端固件。**

## 主要变更

1. **说一遍/重复一下立即重播**：保留单个设备连接上的最近一次播放成功的 PCM（最大 3 MiB、有效 180s）。用户在有效追问窗口内说“再说一次”时直接播放缓存，不再请求 OpenClaw、不再次调用 Vivian。支持 Main / Mini 对应原音频路由；不能把 Mini 播到 Main。完整播完才缓存，未成功播放的回复不会污染缓存。缓存只在进程内，不落盘，不跨设备，不跨重启。
2. **有限的无 LLM 快速追问判断**：对“继续说”“再详细一点”“那为什么呢”等少数高确定短句，以及高信噪比、与最近回复共享明确主题词的“那……？”问句，直接继续；其余问题仍交给隔离 OpenClaw Context Judge，默认 fail-closed。不允许涉及购买、删除、设置、转账等执行性请求通过主题词快判。
3. **标点噪声过滤**：ASR 返回“。”等纯标点时，直接结束本轮，不调用 Context Judge 或 OpenClaw，减少误触发。
4. **可选的 15 秒追问窗口**：新工程默认值从 10 秒调整为 15 秒；旧的持久化 gateway.env 会覆盖默认值，须用工具显式更新（工具会备份并保留全部其他参数）。设备固件对超时的实际支持仍需实机确认。
5. **可诊断日志**：新增 `[FOLLOWUP-FAST]`、`[VOICE-REPLAY]`、`[ASR-FILTER]`，Context Judge 打印 `elapsed=...ms`，便于查追问是否走快路。

## Mac mini 安装（整个 gateway 包）

先 Ctrl+C 结束旧 Gateway，不要在正在运行时覆盖。请先进入 Mac mini 上实际的 HomeAIAgent 项目根目录。**不需重新执行 Voice Edge enable**，现有 gateway.env 和 Voice Edge token 留在用户家目录。

```bash
cd "/path/to/HomeAIAgent"
mv gateway "gateway.backup_followup_$(date +%Y%m%d_%H%M%S)"
unzip -q "$HOME/Downloads/HomeAIAgent_Gateway_VoiceEdge_FollowupQuick_R1_2026-10-19.zip" -d .
cd gateway
python3 tools/tune_followup_window.py --seconds 15
bash check_speech.sh
./run_full.sh
```

**请先确认 ZIP 的实际下载位置**。备份目录可恢复，不能同时启动新旧 Gateway。旧环境如须保留 10 秒，跳过 `tune_followup_window.py`；旧配置继续按原值工作。

## 重点实机验收

1. HomeAgent 问“只回复你好”，播报结束后自然接一句“再说一次”；日志应有 `[FOLLOWUP-FAST] action=repeat`、`[VOICE-REPLAY] hit`、`[TTS:CACHED-REPLAY]`，不应再有该轮 `[STAGE] OpenClaw begin` 或 Vivian 合成调用。重播长度为上一句音频时长，整体仍需等待播放结束。
2. 接着说“继续说”或“再详细一点”，日志应有 `[FOLLOWUP-FAST] action=continue`。这类问题仍需要 OpenClaw 生成新内容和 Vivian 合成，因此不能承诺达到重播速度。
3. 说“今天金价有什么变化”，回答后问“那预计高位会到多少？”；若最近回复含“高位”，且估计 SNR≥10dB，可命中本地快判。否则走旧 Context Judge，旧的 12 秒超时限制仍存在。
4. 电视音或无效拾音只识别“。”，应打印 `[ASR-FILTER]`，不进入 OpenClaw。
5. 测 Main + NetworkSpeaker、Mini + Dock，并确认白噪音、提醒、A6 observe、小K均正常。

## 技术限制（重要）

- 此次不修改 Air 上 Qwen3-TTS 推理引擎。**普通新问题的 Vivian 首句 4～7 秒、OpenClaw 偶发十几秒至更长的延迟不保证消失**。此次最大的可量化改善是重复播报的全链路省时以及常见追问跳过上下文模型判断。
- 24k 原音频缓存最高约 65 秒；更长的回复不缓存。断线重连/进程重启后缓存消失，退回标准语音流程。
- 追问快判只作用于已被终端正确授权的 follow_up；复杂追问仍然 fail-closed。加长拾音窗口可能略增环境声候选的数量，须观察误触发。
- `turn_total` 包括音箱完整播报，**不等同于首声延迟**；判断快慢时应结合 `agent`、`tts_first_ready` 和终端实际听感。
