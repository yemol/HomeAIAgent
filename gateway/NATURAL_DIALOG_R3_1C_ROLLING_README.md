# Gateway R3.1c｜不限轮数的滚动连续对话

## 目标（对齐用户的需求）

一次只说 12～15 秒可以；重要的是回答结束后立刻重新开放下一次提问，让同一场对话可以几十、几百轮不断深入，不需要每轮重复唤醒，也不要被独立的 12 秒 Context Judge 卡住或被一小时的累计计时器打断。

**与 R3.1b 相比，仅删除默认 60 分钟累计硬上限。** 保留 R3.1b 的显式激活、30 秒开始追问窗口、每次播放结束刷新新令牌、声学质量过滤、Mini 与小K隔离、语音退出，以及已经实测顺畅的 Vivian 24k 动态播放。不更改固件的单次录音长度（旧日志提示约20秒上限）。

## 使用方式

1. 正常唤醒说「逐光，开启连续对话模式」。这是本次会话唯一需要的显式开启操作。
2. 第一次语音确认播放结束以后，30 秒内说下一句。开始录音即会消耗当前一次性令牌，不会要求在 30 秒内完成整个问答。
3. 回答播放完成以后，Gateway 重新发完整 30 秒窗口和新令牌；只要不断接话，没有累计时长与轮数上限。可以更换话题，并沿用原 OpenClaw 对话会话。
4. 闲置超过窗口时间，免唤醒接话就会失效；此时可以正常重新唤醒并再次开启。主动说「退出连续对话模式」退出。不会因为「60分钟」自动中断。
5. 普通模式继续使用 15 秒、Context Judge 与超时重新发放策略；不变。

**重要区分**：30 秒是*回答结束到下一次发言开始*的窗口；设备的**一次录音时长**由固件控制，当前抓到过约 20 秒录音。本包不承诺把录音改为12或15秒，也不修改设备端固件。

## 配置

默认 `HOMEAI_NATURAL_DIALOG_MAX_SEC=0` 意味着没有累计时长限制；如果用户自主希望设定硬上限，仍可在外部 `~/.config/HomeAIAgent/gateway.env` 加正整数秒数。`HOMEAI_NATURAL_DIALOG_LISTEN_SEC` 默认 30 秒，可设 10～60 秒。普通追问窗口 `HOMEAI_FOLLOWUP_TIMEOUT_SEC` 仍是 15 秒。

## 验收日志

```
[CFG] natural_dialog=voice-opt-in ... listen=30.0s max=0s (0=unlimited) ...
[NATURAL-DIALOG] start ... max_sec=0 (0=unlimited)
[NATURAL-DIALOG] bypass_judge ...
[VOICE-DYNAMIC] PASS ...
[NATURAL-DIALOG] armed ... window=30.0s remaining_max=unlimited
```

重复提问 5～10 轮，观察每轮 `arm_id` 更新、不出现独立 Follow-up Context Judge 的 `ReadTimeout`。OpenClaw 或 TTS 自身仍可能慢，非同一个超时源。

## 安全和部署

显式开启只作用于主 HomeAgent。音频输入仍受设备窗口一次性授权和基本声音质量检查约束，不是常开录音；环境中其他有效讲话也可能误触发，因此建议只在私密安静环境启用。闲置超过当前30秒窗口后不能无唤醒追问。

部署以已实机验证的 R3.1a/R3.1b 为来源：停现有 Gateway，备份完整 `gateway` 目录，替换整个 ZIP 中的 `gateway` 目录，保留外部配置/密钥/运行数据，然后 `./run_full.sh`。默认自动启用已有的 `OPENCLAW_VOICE_DYNAMIC`（如 gateway.env 之前设置）。
