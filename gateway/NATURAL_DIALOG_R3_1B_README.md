# Gateway R3.1b｜长时间自然对话模式（基于已部署 R3.1a）

## 问题根因

2026-10-19 日志中已经确认：普通 Follow-up 窗口可正常更新为新 `arm_id`；第二次追问长达 19.48 秒、ASR 得到 87 个汉字，随后**独立 OpenClaw Context Judge 达到 12 秒 `ReadTimeout`**，请求被丢弃。不是 4 轮累计长度限制，亦不是 15 秒原监听计时器超时。R3.1a 会在超时后重发一次 15 秒机会，但**不会保存并重做那段已经说完的追问**。

## 这版方案（默认仍为普通模式，必须主动打开）

只针对主 HomeAgent `homeai-agent-main-01` 提供临时、设备级的显式对话模式：

1. 先通过通常的语音唤醒说：**「逐光，开启连续对话模式」**。逐光本地回应“好的，连续对话已经开启……”，不经过 OpenClaw，之后给主 HomeAgent 一次新的 30 秒免重复唤醒监听机会。
2. 在 30 秒内开始说话，原固件的单次一次性 `arm_id` 授权仍然有效。**只有被硬件窗口授权、识别有效、达到基本音频质量的语音**可以进入 OpenClaw 原主会话；在这个显式模式里，**绕过每轮独立的 12 秒 Context Judge**。新话题也可直接聊，不会因为与上句不相干而被拒绝。
3. 每次**回答完整播放结束后**才发新的 `arm_id` 和完整 **30 秒**窗口；说话、识别、模型思考与播放不会持续消耗先前的 30 秒计时。语音连续聊的轮次数量不设置硬性限制；Gateway 仅保留最近 4 轮给普通 Judge，**OpenClaw 原对话会话不因这一点被截断**。
4. 最多保持显式模式 **60 分钟**；设备断线后自然消失。30 秒无新发言，设备的免唤醒监听窗口到期，后续需要正常唤醒。说「退出连续对话模式」会由 Gateway 本地确认并立刻结束，不会再重新开启免唤醒窗口。监听窗口到期后再次正常唤醒会回到普通模式；若仍在有效窗口内，显式唤醒也可继续本次对话或说退出命令。
5. ASR 标点/空串、明显低信噪比、单个字等伪语音不送给 OpenClaw；连续低质量两次可以再获得一个全新的临时令牌，第三次会关闭，避免噪声无限续时。Mini、小K、NetworkSpeaker、Vivian 24kHz、认证、提醒、白噪音均未改变。
6. **普通模式完全保留 R3.1a 的 15 秒 Follow-up + 独立 Context Judge + 超时一次重新发放窗口**，不进行全局免审。

### 可调参数（已有 `gateway.env` 可选增加；默认无需修改）

- `HOMEAI_NATURAL_DIALOG_LISTEN_SEC=30`：长对话模式每轮结束后的免唤醒窗口。可设 10～60 秒。首次实机以默认 30 秒验收，若设备固件对窗口长度有限制，以硬件实际行为为准。
- `HOMEAI_NATURAL_DIALOG_MAX_SEC=3600`：长对话模式最长保持 60 分钟；可设 300～7200 秒。
- 原普通模式仍是 `HOMEAI_FOLLOWUP_TIMEOUT_SEC=15` 和 `HOMEAI_FOLLOWUP_JUDGE_TIMEOUT_SEC=12`。

**不要把窗口调整为无限时长。** 主 HomeAgent 不应永久保持对环境语音无语义过滤。显式模式下，30 秒窗口中的第三方语音可能被当作用户说话，因此建议只在安静私人的对话场景开启。

## 部署

- 在目前 **R3.1a 实机版** 上备份整个 `gateway` 目录，再用本完整 ZIP 中的 `gateway/` 目录替换。
- 安装包不包含或更改外部配置 `~/.config/HomeAIAgent/gateway.env`、设备注册、密钥、运行数据。
- 停止 Gateway 后正常启动：

```bash
cd /Volumes/yemol_HDDisk/HomeAIAgent/gateway
chmod u+x ./run_full.sh
./run_full.sh
```

- 预期 `[CFG] natural_dialog=voice-opt-in ... listen=30.0s max=3600s ...`。R3 动态缓冲开关仍按原 `gateway.env` 生效。

## 真实验收

1. 唤醒：**逐光，开启连续对话模式** → 预期 `[NATURAL-DIALOG] start ...` 和 `[NATURAL-DIALOG] armed ... window=30.0s`。
2. 不重复说“逐光”，直接讲 10～20 秒评论，待播放结束 → 预期 `[NATURAL-DIALOG] bypass_judge` + `[VOICE-DYNAMIC] PASS` + 新的 `arm_id`。
3. 继续自然追问，或自然换个话题，至少连续 5 轮，观察没有 `[FOLLOWUP-JUDGE-WARN] ReadTimeout`；普通 OpenClaw 请求如果自己很慢则仍可能有模型超时，这属于不同故障。
4. 最后直接说 **退出连续对话模式** → `[NATURAL-DIALOG] stop reason=user_stop` 且不再有后续 `followup.arm`。
5. 在普通模式试一次普通追问，仍经过 Context Judge。

## 注意与回退

- 旧日志中曾出现 `AUDIO captured ... (20.00s)`，提示**单次录音可能有大约 20 秒的设备侧限制**。这不代表累计聊天只能 20 秒；本包不修改固件或单次录音上限。真正需要用户一次说超过 20 秒，后续应单独检查硬件 VAD/PTT 逻辑。
- 本次有模拟运行的真实 Gateway `process_utterance` 集成测试，证明显式开启→绕过 Judge→连续播放路径仍使用原 OpenClaw 会话→显式退出，此外有普通模式判定与噪声保护测试。
- 尚未在用户 Mac mini + StickS3 上验收。尤其 30 秒 `followup.arm` 的设备行为必须实测。
- 回退：停止 Gateway，恢复备份的 R3.1a 完整目录即可，不用改变外部配置/固件。
