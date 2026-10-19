# HomeAIAgent Gateway 2026-10-19｜Local Native Voice

相对 2026-10-18 Voice Edge SSH 兼容版：

- **改变**：ASR 从豆包改为 Air SenseVoiceSmall INT8；TTS 使用 Air Qwen3-TTS Vivian INT4，并保持 24kHz mono PCM16。
- **移除活动回退**：`ASR_FALLBACK=none`、`TTS_FALLBACK=none`，不再要求 Volcengine API Key；配置工具清理旧 `VOLCENGINE_*` 环境项。
- **延迟优化**：原整段先合成后播放改为主 Agent/Mini 的短首句合成、播放与下一句生成并行。不是 PCM 帧级真正流式播放，保留设备已知长度分段协议。
- **保留**：18790/18791 单 SSH 双转发、Token 600、安全回环地址、A6 observe、终端语音路由、Kitchen、提醒和白噪音路径。
- **交付**：完整 Gateway ZIP，非补丁；本轮无 Air/Mac mini 现场权限，离线模拟通过并不等于跨机器实测通过。

## 2026-10-19 ASR HTTP 415 兼容修复版

- 修复：`/v1/asr` 不再只发送 WAV/multipart/PCM；增加 JSON/Base64 封装候选并缓存首个成功模式。
- 改进：错误输出涵盖每个尝试模式的 HTTP 状态，不再只显示 `pcm_body HTTP 415`；401/403 明确报认证失败。
- 严格不变：Voice Edge 独占 ASR/TTS、24kHz Vivian、无豆包回退、双 SSH 隧道、安全 Token，以及其他 Gateway 业务功能。
- 真实性：新增封装通过 mock HTTP 回归，尚未与用户 Air 的 P0.9 真实服务器确认其 JSON 字段契约。

## 2026-10-19 P0.9 ASR 服务端源码契约确认（替代上一 JSON/Base64 猜测版）

- 已核对用户提供的实际 `voice_air_p09/voice_edge.py`：`/v1/asr` 仅接受 `audio/wav`，输入仅可为16k/44.1k/48kHz、0.2～20秒、1～2声道。
- 修复根因：配置工具把 Vivian 24kHz 语音作为 ASR 回环输入；目前**仅 ASR 输入**转换为16kHz WAV，Vivian 24kHz TTS 播放仍原生不变。
- 移除11种猜测封装和协商缓存，所有 ASR 仅发一次二进制 WAV；400时提取服务端安全错误详情。
- 更新回归测试，模拟与真实 P0.9 完全一致的 `Content-Type` 和采样率验证；仍需用户设备上实机验证。

## 2026-10-19 FollowupQuick R1 → Voice Edge Performance R2

- 增加首 PCM HTTP 音频块到达时间及短句完整接收时间测量，区分模型延迟/数据传输与音箱播放。
- 加入时限/容量可配置的短句 PCM 进程内缓存；默认 12MiB/600 秒/28 字，禁用开关 `VOICE_EDGE_TTS_CACHE_MB=0`。
- 整轮回复中的分句复用同一个本地 Voice Edge HTTP 客户端，减少重复连接开销。
- 未更改 ASR 服务端契约、OpenClaw 主请求、A6、安全策略、小K或 NetworkSpeaker 音频协议。
- 新增 `tools/benchmark_vivian_r2.sh`：需运行中的 18791 隧道，进行不发送到喇叭的真实 Air TTS 测速。
- 本次本地测试不等于真实 Air / NetworkSpeaker 性能已改善；首次生成新文本仍依赖 Qwen 推理。
