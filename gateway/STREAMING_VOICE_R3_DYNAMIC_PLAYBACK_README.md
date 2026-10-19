# HomeAIAgent Gateway R3：Vivian 动态缓冲连续播放

日期：2026-10-19。**仅修改 Gateway**，基于原 R2 完整工程。已用用户 2026-10-19 实测的 NetworkSpeaker 固件协议：`segment_total=2000000000` 动态流 + `playback.slot_ready` + 最后段 `segment_total=<最终序号>` + `playback.done`。该独立测试的主网络喇叭返回 `PASS ... slots=2 done=1`，证明**协议兼容**，不是本 R3 代码已经经过实机验收。

## 改动与机制

- 保留 R2 OpenClaw SSE 文本、Vivian 24 kHz 合成、自然句合组与组间静音裁剪；不改变 LLM 的提示词、会话、工具使用、思考模式。
- `OPENCLAW_VOICE_DYNAMIC_PLAYBACK=true` 时，**只对音频路由已选为 speaker 的 companion 语音回复**启用 R3。Main 可保持主网络喇叭，Mini 使用 Dock。切至 Main 本地扬声器时仍走 R2。
- 每组 Vivian PCM 一到就向长度固定的音频块流逐步提供音频（默认约 4 秒/块，受现有设备分段上限约束），只保留尾部 900ms 供相邻组的保守静音修剪。
- 收到前两个音频块即按动态长度协议预填两个缓冲槽。`playback.slot_ready` 来后依次补充新 PCM 块，不等待整段回答生成和合成完成。最后发送已有协议的短无声结束标记并等待 `playback.done`。
- **同一轮只选择一次 sink**，不会因为中途出错切换到另一个喇叭；不重新提交 OpenClaw 请求（可能已执行有副作用的工具调用）。不修改通知 / 路由 / A6 认证 / 小K / 白噪音 / Voice Edge 服务与任何设备固件。
- 保留 `OPENCLAW_VOICE_DYNAMIC_PLAYBACK=false`（默认）时完整 R2 行为，以及 `OPENCLAW_VOICE_SMOOTH_PLAYBACK` 等原有回退选项。

## 升级方法

1. 先在 Mac mini 停止**唯一** Gateway（Ctrl+C），备份现在的 R2 `gateway/` 工程目录。
2. 使用压缩包的 **完整 `gateway/` 文件夹**替换原工程。**不要覆盖 / 删除外部配置和运行数据**：`~/.config/HomeAIAgent/gateway.env`、`~/.config/HomeAIAgent/security/`、`~/.local/share/HomeAIAgent/` 及 SSH / Voice Edge token 等。
3. 在原 `gateway` 目录执行：

   ```bash
   cd /Volumes/yemol_HDDisk/HomeAIAgent/gateway
   python3 tools/toggle_openclaw_voice_incremental.py status
   python3 tools/toggle_openclaw_voice_dynamic.py on
   chmod u+x ./run_full.sh
   ./run_full.sh
   ```

4. 检查启动日志：

   ```text
   [CFG] OpenClaw voice incremental=True (companion-only)
   [CFG] OpenClaw voice dynamic_playback=True (R3 network-speaker only)
   ```

   如果第一条仍为 `False`，停止 Gateway，执行 `python3 tools/toggle_openclaw_voice_incremental.py on`，然后重启唯一 Gateway；否则 R3 不会生效。

## 第一轮实机测试（先 Main 后 Mini）

1. 主 HomeAgent 路由到主网络喇叭。要求连续讲解一件事，建议 150～250 汉字。
2. 留意：开口是否比 R2 更早、句组之间是否出现突然 2 秒以上死寂，最后是否完整结束，不应该意外重播。
3. 观察同一轮日志：

   ```text
   [VOICE-DYNAMIC] prefill=2 rate=24000 speaker=speaker-network-01 ...
   [VOICE-DYNAMIC] PASS speaker=speaker-network-01 segments=... elapsed_ms=...
   [VOICE-STREAM] ... playback_sequences=1 mode=continuous sink=speaker-network-01
   [LATENCY-STREAM] ... first_play_submit=...ms ...
   ```

4. 主喇叭验收以后再尝试 Mini Dock。普通提示音测试通过**不等同于**长语音无欠载测试；一旦仍有句间长停顿，应回传完整 `[VOICE-DYNAMIC]`、`[VOICE-STREAM]`、`[TTS-PIPE]` 和 `[LATENCY-STREAM]` 片段继续分析。

## 回退

默认配置就是 R2。发现卡顿、音频被截断或任意异常，请先按 Ctrl+C 停止唯一 Gateway，再执行：

```bash
cd /Volumes/yemol_HDDisk/HomeAIAgent/gateway
python3 tools/toggle_openclaw_voice_dynamic.py off
./run_full.sh
```

如果希望连 SSE 都关闭：

```bash
python3 tools/toggle_openclaw_voice_incremental.py off
```

执行命令后均须重启唯一 Gateway 才生效。切换脚本会给 `gateway.env` 生成 0600 权限的备份，不打印 token。

## 验证范围与限制

- 在隔离环境完成 Python 编译、对协议、短/长语音分块、流式 SSE、模拟 ACK、单设备路由及相关模块的离线回归测试。
- 尚未在你的 Mac mini + MacBook Air + 两台 ESP32-C3 上验收本 R3。当前不宣称“零停顿”“首字时间一定小于某数字”。
- 真实 Vivian 产音慢于播放速率、网络波动、极短语音、意外断线以及异步通知抢占等仍可能造成间断，若发生应按日志再调预缓冲或回退，不建议忽视明显卡顿长期运行。
