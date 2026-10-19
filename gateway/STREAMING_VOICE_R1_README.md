> 2026-10-19 R2 更新：已新增连续播放策略，见 `STREAMING_VOICE_R2_SMOOTH_PLAYBACK_README.md`。R1 文档作为原实现说明保留。

# HomeAIAgent Gateway R1：OpenClaw × Vivian 增量语音

基线：用户 2026-10-19 上传的 `gateway(1).zip`，保留整个 Gateway 目录。
实施范围：**仅 Main/Mini Companion 语音问答**；OpenClaw 模型、Thinking、Context、ASR、KitchenTerminal、Info Skill、A6 认证、通知及设备固件不变。

## 状态和安全开关

- **默认关闭**：`OPENCLAW_VOICE_INCREMENTAL=false`，未启用时完全走原来的非流式 `openclaw_chat()` + `synthesize_and_play_local_speech()`。
- 开启后：OpenClaw SSE → 严格读取 `choices[0].delta.content` → 完整短句入有界队列 → Vivian 24 kHz 合成 → 原 Gateway 固定音频路由、ACK 和网络重连机制播放。文本接收、下一句合成、当前句播放可同时进行。
- **不动**：Stable OpenClaw user/session、Voice Fence、通知监听、Follow-up、语音重复缓存、Mini Dock-only、厨房会话、白噪音暂停/恢复、设备认证和 ESP32 固件。
- SSE `error`、`finish_reason=length`、无 `[DONE]`、不支持的客户端工具事件会中止请求并报错；**不会自动重发 Agent 请求**，防止提醒/设备控制动作被执行两次。可能已播出的部分语音无法撤回。
- 服务端内置工具请求由 OpenClaw 自己完成；本 Gateway 不新增工具执行器。若目标 OpenClaw 版本以 SSE 向客户端输出未完成的中间文字，先关掉开关，不要继续启用。真正实机需在目标 OpenClaw 2026.9.6 上验收。
- **没有在你的 Mac mini、MacBook Air 和实际 ESP32 设备上跑过端到端测试**。离线单元/HTTP 模拟测试通过，不等于实机验收。

## 文件变化

新增：`openclaw_voice_stream.py`（SSE 解析、分句、双有界队列、异步 TTS/播放、异常/取消保护）；`test_openclaw_voice_stream.py`、`test_openclaw_stream_gateway_integration.py`（21 项离线测试）；`tools/toggle_openclaw_voice_incremental.py`（安全切换配置）。

修改：`companion_gateway.py`（仅加入可选 Main/Mini 流式调用以及独立时延日志）、`gateway.env.example`、`README.md`。其他文件保持用户最新版基线原样。

## 部署和启用

1. 首先备份正在运行的完整 HomeAIAgent 项目及持久化配置，然后部署本次完整 Gateway 目录。**不要覆盖** `~/.config/HomeAIAgent/gateway.env`、`~/.config/HomeAIAgent/security/`、`~/.local/share/HomeAIAgent/`，也不要更改 Air 端 VoiceEdge/现有终端固件。
2. 在 Mac mini Gateway 目录先运行：

   ```bash
   python3 -m py_compile companion_gateway.py openclaw_voice_stream.py
   python3 -m unittest test_openclaw_voice_stream test_openclaw_stream_gateway_integration test_voice_edge_low_latency_pipeline test_multi_device_router test_notification_listener_offline -v
   python3 tools/toggle_openclaw_voice_incremental.py status
   ```
3. 按现有流程确保只有一个 Gateway，再运行 `./run_full.sh`。默认 OFF 情况先检验主机、Mini、小K、音量、提醒等没有回退。
4. 在确认最新 OpenClaw 的 SSE 正常输出最终正文并且现有功能正常后，执行：

   ```bash
   python3 tools/toggle_openclaw_voice_incremental.py on
   ```

   该工具只修改 **Mac mini 的持久化** `gateway.env` 中的一项值，自动备份旧配置（权限 600）；不会重启、删除密钥、重置会话。采用你现有的单实例运行流程**重启 Gateway** 才生效。启动后检查 `[CFG] OpenClaw voice incremental=True`。
5. 回退只要运行：

   ```bash
   python3 tools/toggle_openclaw_voice_incremental.py off
   ```

   再按原单实例流程重启 Gateway；旧链路始终保留。

## 验收要点

- 正常对话：首句能在 OpenClaw 全文结束前开始合成/播放；查看 `[VOICE-STREAM] first_delta / first_phrase / first_pcm / first_play_submit / model_done / playback_done`。
- 注：`first_play_submit` 只是开始将音频交给现有播放链路的时间，不是物理喇叭实际发声时间。要测听到第一声的时间，需要终端确认/端侧时间戳。
- 工具问答：天气、金价、基金、提醒等不播报中间过程，不重复执行，功能正确；如果无法确认 2026.9.6 SSE 是否只给出可信正文，立即 OFF。
- 同一句话中的前后段必须完整按序播放，不能卡段、重段或与异步通知抢喇叭。网络喇叭掉线遵守现有固定路由的重连策略，Mini 不切换到自身发声。
- 每轮成功结束后，`session.followup.record_turn`、回复缓存和通知 Voice Fence 都保留；模型中途失败不会把本轮标记为成功。
- 厨房、小K、Info 资讯生成、Follow-up Judge 仍使用旧请求路径，未修改。

## 离线测试结果与限制

- 新增 21 项离线/SSE HTTP 模拟测试通过。
- 原工程选取的 Vivian、通知、Mini、Follow-up、厨房单实例和购物身份匹配等回归，总计 39 项通过。
- 无设备和密钥，无法验证真实 Air Qwen3-TTS/Vivian 声音、ESP32 ACK、实际 OpenClaw 2026.9.6 SSE 时序和端侧首声延迟。
- 全量 `unittest discover` 的若干旧用例会在没有真实 HTTP/本机音频和特定旧版 UI 标志时失败；这些不属于 R1 新增功能。交付未宣称全量通过。
