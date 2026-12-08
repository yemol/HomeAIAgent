# Gateway × Voice Edge 全本地语音版｜离线回归报告

**日期：2026-10-19**

## 继承的既有实机事实（上一版本，非本轮验证）

- 2026-10-18，用户在 Mac mini 对 18790 OpenClaw / 18791 Voice Edge 双隧道、`/v1/health` 与 Vivian **16kHz 兼容模式**实机预检通过。
- 本版本基于前一版完整 Gateway ZIP，**将 ASR 切换为本地 SenseVoice、TTS 切换为 Vivian 24kHz 短句低延迟模式并取消豆包自动回退**；这些新路径没有实机日志，因此不能继承上一版的实机 PASS 结论。

## 本轮离线测试

- 初始候选版 28 项 Voice Edge/双隧道/配置/分句流水线专项 unittest PASS（模拟 HTTP 和 SSH）：本地语音服务接入、Token/音色/格式校验、ASR、配置原子替换、错误不落云、18791 故障不关闭 18790、SSH 重连恢复、播放时提前合成后续分句。
- 21 个原 Gateway 独立回归脚本 PASS：Sticky route、多终端路由、NetworkSpeaker transport、提醒路由、Kitchen 音频/结束烹饪/单实例/定时器/进度/语音快路径、A6 auth/security、通知监听、OpenClaw loopback、防双进程、长语音分段、Mini Dock、白噪音、终端隔离等。
- `protocol_selftest.py` PASS；Python UTF-8/3.9 AST 解析 PASS；`precommit_static_audit.py` PASS。

## 源码更新摘要

- `companion_gateway.py`：配置守卫强制 `ASR_PROVIDER=voice_edge`、`TTS_PROVIDER=voice_edge`、两个 fallback 都为 `none`；ASR 调用 Voice Edge；主 Agent/Mini 分段合成与播放重叠。
- `voice_edge_tts.py`：Vivian `24kHz PCM16 mono`；`/v1/tts/stream` 单句合成；SenseVoice `/v1/asr`；Bearer Token、回环 URL、数据格式和体积限制。
- `tools/configure_voice_edge.py`：Air Token SSH/SFTP 同步，TTS→ASR 本地闭环预检通过后才更新配置，移除活动 `VOLCENGINE_*` 配置键。
- SSH 双隧道 `18790/18791`、A6、Kitchen、提醒、NetworkSpeaker 和白噪音源码路径沿用上一版。

## 2026-10-19 HTTP 415 现场反馈与本次修复

- 用户运行上一候选版全本地配置工具时，Voice Edge /v1/asr 对其已尝试的二进制/表单封装不接受，最终错误 `pcm_body HTTP 415`。配置工具符合 fail-closed 设计，**未改动持久环境配置**。
- 新版 ASR 适配器增加 JSON/Base64 WAV/PCM 封装探测，兼容原二进制形式，并仅在成功时缓存其请求模式；401/403 立即失败，禁止任何云端回退。
- 额外 4 项模拟测试覆盖 JSON/Base64 成功、协商缓存、415 全格式诊断及认证失败；JSON/Base64 是根据 415 推断的修复方向，**目前缺少 Air P0.9 实际 ASR 请求 schema，尚不能宣称已经在 Air 上修好**。
- 若真实接口仍拒绝新版请求，日志会列出每种封装的 HTTP 状态，请在 Air 上检查 `voice_air_p09` 服务端 `/v1/asr` 代码契约。

## 本轮无法验证/不可宣称

- 不能直接访问用户设备或 Air 的 Voice Edge P0.9 实例，ASR 请求封装与 TTS stream MIME 仅经模拟 HTTP 测试。
- 未证明 Voice Edge 在 Apple M1 8GB 环境下同时常驻 ASR/TTS 的多轮并发负载表现。
- 没有真实 ESP32 24kHz I2S 波形、失真/齿音对比、网络首声测时。
- 现方案 **不是逐 PCM 帧播放**：每个短句仍等该句音频生成完整，短句之间并行生成/播放以降低体感首声等待。若终端硬件不支持动态 24kHz，将需要终端固件验证或有意识的兼容策略；不得谎称 Gateway alone 已实现硬件无损播放。
- `test_followup_gateway_integration.py` 依赖包外 `../src/main.cpp`，本包没有该兄弟目录，无法离线完整执行该测试。

**结论：本地完整工程候选构建，离线专项/回归通过；部署前须先保留已稳定 SSH 版本，按说明执行全本地 ASR/TTS 真机预检。**

## 2026-10-19 P0.9 ASR HTTP 400 根因修复（新完整包）

依据用户提供的 Air `voice_air_p09/voice_edge.py`、`tests/test_p09.py` 与 `voice_chat.py` 实际输出（而非臆测）：

- `do_POST` 对 `/v1/asr` 要求 `Content-Type: audio/wav`；非 WAV 得 HTTP 415。
- `engine.asr()` 对采样率限定 16000/44100/48000 Hz，时长 0.2..20 秒，声道 1..2，其他 WAV 得 HTTP 400。
- Gateway 上一版用 Vivian 24000Hz 合成 WAV 做回环 ASR 测试，因此正确 MIME 仍得 400。
- 本轮代码仅在需要时将 **ASR 输入的 24kHz PCM16** 转 16kHz WAV；正常录音16k，以及44.1/48k WAV 直通。Vivian原生24kHz TTS播放不变。
- 严格依照源码仅请求一次 `audio/wav`，移除猜测型 JSON/Base64、multipart、PCM 11次轮询；HTTP400向用户呈现服务端 error 字段以便诊断。

**本轮验证：**本地 34 项专项测试 PASS；另外 21 项现有 Gateway 脚本回归 PASS；源文件 UTF-8、Python 3.9 兼容 AST、`protocol_selftest.py` 和 `precommit_static_audit.py` PASS；0.2 秒 / 20 秒上限和 16/24/44.1/48k WAV 的样本验证 PASS。

**仍未现场验收：**Mac mini↔Air 的本轮 ASR 真机 POST、HomeAgent/Mini/Dock 24kHz I2S 实际听感、句间播放连贯性和首声延迟。上一版 Gateway 16k TTS 的实机结果不可自动充当新版设备验收。Air 上 `run_voice_chat.sh` 曾出现后续 OpenClaw HTTP 408；该 Agent 超时是独立问题，**不是**此次 ASR HTTP415/400 根因，也没有在本包中修改 OpenClaw。
