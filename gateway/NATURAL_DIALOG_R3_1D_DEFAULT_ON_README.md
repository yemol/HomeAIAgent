# R3.1d｜主 HomeAgent 默认连续对话（Gateway Only）

## 为什么改

实机 ASR 曾将「开启连续对话模式」识别成「开启联系对话模式」，导致模式命令落到 OpenClaw，之后追问仍进入独立 Context Judge，12 秒后 `ReadTimeout`、正确识别的完整问题被丢弃。这与用户希望「只唤醒一次，之后可不断追问、自然换话题」相悖。

## R3.1d 默认操作

- **不再需要说「开启连续对话模式」**。主 HomeAgent (`homeai-agent-main-01`) 正常唤醒/按钮启动一次语音问答后，Gateway 自动启用自然连续对话。
- **每次完整播放回答之后**重新发放一个有限时长（默认 30 秒）的免唤醒窗口和新的一次性 `arm_id`。在该窗口内开始说话即可；无需在 30 秒内完成 ASR/OpenClaw/Vivian 处理。
- 在连续追问中，经过基础 ASR、有效授权令牌和噪声过滤后，**直接进入原 OpenClaw 用户会话**，不额外调用 12 秒的独立 Follow-up Context Judge。可以纠正或自然切换话题。
- 不限制累计轮数和整个聊天的累计时长（默认 `HOMEAI_NATURAL_DIALOG_MAX_SEC=0`）；**单次录音长度仍由当前主终端固件决定**，本版本未调整。
- 30 秒内没有再说话，**只是免唤醒机会关闭**，不是持续录音。下次用唤醒词/按钮重新说话会自动开启新一场滚动对话，无须重新说模式命令。
- 说「退出连续对话模式」会结束**当场**的免唤醒接话窗口。因为常驻策略为默认开启，**下次主动唤醒又会恢复**；如希望长期关闭，使用配置开关。
- 仅对完成 `device.hello` 的主 HomeAgent companion 生效。Mini、Dock Speaker、厨房端、资讯计划任务、OpenClaw SSH、设备认证与动态 Vivian 播放保持原先架构。

## 配置和回退

在现有持久化配置 `~/.config/HomeAIAgent/gateway.env` 中可配置：

```sh
HOMEAI_NATURAL_DIALOG_DEFAULT_ON=true
HOMEAI_NATURAL_DIALOG_LISTEN_SEC=30
HOMEAI_NATURAL_DIALOG_MAX_SEC=0
```

即使没有添加以上三行，本版**默认开启主机自动连续对话**。不要覆写整个 `gateway.env`，只在需要时单独新增/修改上述选项。修改后正常重启 Gateway。

若不喜欢这种交互，希望退回 R3.1c 的**需要手动开启模式**行为，仅设置：

```sh
HOMEAI_NATURAL_DIALOG_DEFAULT_ON=false
```

其余语音、认证功能无需回滚或重新部署。自定义接话窗口范围为 10～60 秒。

## 验收

启动配置应含：

```text
[CFG] natural_dialog=default-on device=homeai-agent-main-01 listen=30.0s max=0s ... judge=bypass_after_wake
```

第一次正常唤醒后：

```text
[NATURAL-DIALOG] auto-start device=homeai-agent-main-01 trigger=wake_word ...
[FOLLOWUP] armed ... timeout=30.0s ... turns=1
[NATURAL-DIALOG] armed ... window=30.0s remaining_max=unlimited
```

每次新的追问：

```text
[NATURAL-DIALOG] bypass_judge ...
[FOLLOWUP-JUDGE] decision=continue reason='natural_dialog_opt_in' elapsed=0ms ...
```

`FOLLOWUP-JUDGE` 在这里**仅作状态日志**，`natural_dialog_opt_in` 代表跳过了 OpenClaw 的独立 Judge，不是进行了耗时判断。继续任意 5～10 轮，确认每轮生成新 `arm_id`，且不会再出现 `judge_error:ReadTimeout`。

## 安全边界和已知限制

- **不是常开麦克风/整晚录音**；仅设备在已有的 follow-up 有限窗口内发送录音。长时间闲置后必须再次主动唤醒。
- 用户每次完整回复后 30 秒内若环境有足够清晰的他人说话，可能被现有设备 VAD 当成追问，因此建议用于较安静的个人空间。本版没有新增声纹认证，也没有改设备端 VAD 或录音上限。
- 这消除了**独立 Follow-up Judge 的 12 秒超时**，不代表 OpenClaw 主回答、Voice Edge ASR/TTS 或网络永远不会有其他超时。OpenClaw 对话上下文容量仍取决于其自身模型和管理策略。
- 如果主 HomeAgent 设备从未收到 `device.hello`，默认自动模式不会启动，这是针对身份错误/未初始化连接的保护。正常设备会按现有协议上报 hello。

## 变更范围

以已提供 R3.1c 完整 Gateway 包为基线，仅对 `companion_gateway.py` 增加默认策略及诊断日志、对 `context/natural_dialog.py` 补充一个实机 ASR 误识别命令、增加 `test_natural_dialog_r31d_default_on.py` 和本文档。其余工程保持不变。无需改 HomeAgent 或 NetworkSpeaker 固件。
