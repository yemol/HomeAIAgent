# HomeAIAgent Gateway × Voice Edge 全本地语音接入说明

**版本：2026-10-19 候选包（需实机验收）**。修改基于用户 2026-10-18 上传的最新版 `gateway(1).zip`，在上次已通过实机预检的 SSH 双隧道版本上续作。部署只替换 **Mac mini Gateway**，不更改 Air 的 Voice Edge P0.9、终端固件、A6 权限配置或小K业务文件。

## 1. 工作方式与边界

- **ASR**：Air Voice Edge `SenseVoiceSmall INT8`，通过 `/v1/asr`，不再请求火山/豆包 ASR。
- **TTS**：Air Voice Edge `Qwen3-TTS 0.6B / Vivian / INT4`，使用 `/v1/tts/stream`；保留 24kHz、16-bit、单声道原始采样率，无 24→16kHz 降采样。
- **本地故障行为**：`ASR_FALLBACK=none`、`TTS_FALLBACK=none`。Voice Edge 故障时报告错误，不再发起任何云端语音回退；上次的豆包兼容版 ZIP 应保留作为**人工工程回滚**，不是自动 TTS 回退。
- **首声优化**：主 Agent / Mini / NetworkSpeaker 走首短句（28 字左右）分段生成，播放本句时并行生成下一句。`/v1/tts/stream` 在每个短句内部仍会等待该句 PCM 完整可用后才派送；这不等价于逐 PCM 帧实时传输。旧 ESP32 双槽的 `tts.start` 协议需要事先知道段长度，所以不在未验收的情况下发送无限长度流。
- **限制**：24kHz 是 Gateway 出口的真实采样率；终端解码、I2S 或喇叭本身能否无重采样保真播放 24k，尚未通过本轮实机测试。`speaker-network-01` 仍按用户计划留在 A6 `observe`，不要更改认证模式。
- 其他设备音频源（白噪音、提示音、媒体文件）仍遵循它们原有的声道/采样率逻辑，不被全局强制改成 24kHz。

```text
Mac mini 127.0.0.1:18790 -> 同一 AsyncSSH/Tailscale -> Air 127.0.0.1:18789 OpenClaw
Mac mini 127.0.0.1:18791 -> 同一 AsyncSSH/Tailscale -> Air 127.0.0.1:8765  Voice Edge
Air      127.0.0.1:8766 -> Qwen 底层模型；严禁监听 0.0.0.0
```

18790 为主隧道，18791 为辅助隧道。18791 建立失败时不主动关闭 OpenClaw 18790，SSH 断连恢复后自动重建。Voice Edge 与底层 Qwen 服务继续仅在 Air 回环地址监听；不要配置 Tailscale Serve 或开放 LAN 8765/8766。

## 2. Air 端检查（不需要改服务）

```bash
lsof -nP -iTCP:8765 -sTCP:LISTEN
lsof -nP -iTCP:8766 -sTCP:LISTEN
ls -l /absolute/path/to/VoiceEdge/voice_air_p09/.voice_token
chmod 600 /absolute/path/to/VoiceEdge/voice_air_p09/.voice_token
```

应看到 `127.0.0.1:8765` 和 `127.0.0.1:8766`，不能是 `*:8765`、`*:8766` 或 `0.0.0.0`。上述 Token 路径来自用户在本次实机日志里确认的实际路径；若迁移了文件，以 Air 当前路径为准。不要上传或粘贴 Token 内容。

## 3. Mac mini 完整工程部署

先关闭正在运行的旧 Gateway（终端 Ctrl+C 或原运维方式），再完整备份：

```bash
cd /path/to/HomeAIAgent
cp -a gateway "gateway.backup_before_local_speech_$(date +%Y%m%d_%H%M%S)"
```

下载本版完整 ZIP，将其中完整 `gateway/` 目录部署到 `/path/to/HomeAIAgent/gateway`，不要与旧目录混杂复制。`~/.config/HomeAIAgent/gateway.env` 和 A6 Registry 在工程外，按原样保留。

**只在已停止 Gateway，18790/18791 都未被占用时运行**配置命令。它通过现有 SSH 身份建立临时随机 loopback 隧道，SFTP 读取 Token，先做 health、Vivian 24k WAV/PCM 及仅 ASR 输入端 24k→16k 的 SenseVoice 识别闭环测试，全部通过后才备份并写 `gateway.env`。

```bash
cd /path/to/HomeAIAgent/gateway
chmod 600 ~/.config/HomeAIAgent/gateway.env
bash tools/configure_voice_edge.sh enable \
  --remote-token-file '/absolute/path/to/VoiceEdge/voice_air_p09/.voice_token'
```

成功后应看到 `ASR=voice_edge/SenseVoice fallback=none`、`TTS=voice_edge/Qwen3-TTS Vivian native=24000Hz fallback=none`。工具会清除活动 `gateway.env` 里的 `VOLCENGINE_*` 配置行，但不修改 OpenClaw、A6、设备 ID、提醒、白噪音、小K等配置。

```ini
ASR_PROVIDER=voice_edge
ASR_FALLBACK=none
TTS_PROVIDER=voice_edge
TTS_FALLBACK=none
VOICE_EDGE_URL=http://127.0.0.1:18791
VOICE_EDGE_TOKEN_FILE=~/.config/HomeAIAgent/voice_edge.token
VOICE_EDGE_VOICE=vivian
VOICE_EDGE_OUTPUT_SAMPLE_RATE=24000
VOICE_EDGE_FIRST_CHUNK_CHARS=28
VOICE_EDGE_STREAM_CHUNK_CHARS=48
VOICE_EDGE_STRICT_STREAM=true
VOICE_EDGE_TUNNEL_ENABLED=true
VOICE_EDGE_LOCAL_PORT=18791
VOICE_EDGE_REMOTE_PORT=8765
```

## 4. 预检、启动、真机验证

停止状态下运行：

```bash
bash check_speech.sh
```

应显示双隧道 ready、`Voice Edge healthy`、`OpenClaw reachable`、ASR 与 TTS 都为 `voice_edge`，没有豆包密钥要求。

随后启动唯一进程：

```bash
./run_full.sh
```

另开终端：

```bash
lsof -nP -iTCP:18790 -sTCP:LISTEN
lsof -nP -iTCP:18791 -sTCP:LISTEN
cd /path/to/HomeAIAgent/gateway
bash tools/check_voice_edge.sh --speak-test
```

建议按 Main → Mini/Dock → NetworkSpeaker → 提醒 → KitchenTerminal → 白噪音 的顺序测试。重点检查主 Agent/Mini 是否完成 Speech-to-Text、OpenClaw 回答和 24kHz Vivian 播放，以及“句间断音、卡顿、速度、音高异常”。如需性能对比，在相同语句下记录首短句 ready (`first_phrase_ready`) 和第一声开始的实际时刻，后者需由用户在真实设备观察。

## 4.1 ASR 415/400 根因确认与契约修复（2026-10-19）

用户提供的 MacBook Air P0.9 `voice_edge.py` 源码（`engine.asr`, `do_POST`）已确认：

- `/v1/asr` 唯一合法封装是 POST **`Content-Type: audio/wav`**，请求体是完整 WAV 二进制；JSON/Base64、multipart、裸 PCM 均为 HTTP 415。
- WAV 音频长度 **0.2～20 秒**，采样率仅 **16000 / 44100 / 48000 Hz**，1～2 声道。超出则 `ValueError` 使 HTTP 400。
- 响应 JSON：`{"text": "识别结果", ...}`。
- Vivian TTS 原生 **24000 Hz**。上一版把 24kHz Vivian WAV 直接回灌给 ASR，导致正确 MIME 下仍然 HTTP 400。

**本修复严格分离 TTS 输出与 ASR 输入**：音箱继续收到原生 24kHz PCM，不损失合成音质；仅将用于 SenseVoice 的 24kHz WAV 输入用本机 PCM16 采样率转换到 16kHz 后上传。主 Agent/Mini 正常录得的 16kHz WAV 原样直通，44.1/48k WAV 也按服务端能力直通。所有 ASR 请求仅发送一次 `audio/wav`，删除未证实的 JSON/Base64/multipart 轮询，出错时保留 HTTP 状态和服务端错误原因。

`enable` 会先做 Vivian 24kHz TTS，再做 24k→16k ASR 回环测试，均通过后才写配置文件；无需在 Air 上修改模型或接口。测试通过前仍遵循 fail-closed，不绕过配置保护。

## 5. 故障说明与人工回滚

- Voice Edge 不可用：ASR/TTS 明确失败，不再调用豆包。18790 OpenClaw 隧道不应被 18791 的单独故障关闭。
- P0.9 如果不接受本版 `/v1/asr` 的任一安全输入封装或 `/v1/tts/stream` 的音频 MIME，请保留完整错误日志，**不要**为了继续使用而开放 Air 8765/8766 到 LAN 或关闭认证。本版是待实机验证的兼容实现。
- 当前原 2026-10-18 SSH 完整包以及 `gateway.env.backup_before_local_speech_*` 是人工回滚依据。回滚属于部署操作，不是运行时豆包回退。

**验收边界**：本轮验证包括本地模拟请求和离线回归；本轮尚未接触你的 Air/Mac mini/ESP32，不能宣称新版 ASR 协议、24kHz 硬件播音、首声耗时或实际连续稳定性通过。
