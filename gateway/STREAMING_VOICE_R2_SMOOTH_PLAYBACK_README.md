# HomeAIAgent Gateway R2 — Vivian 连续播放修复

日期：2026-10-19。基线：用户提供的最新版 Gateway，以及已交付的 R1 OpenClaw SSE 增量语音工程。**本次只更改主 Agent/Mini 的 R1 流式语音播放策略**，不修改小K/库存、A6 认证、资讯、通知、Follow-up、固件或 Voice Edge 服务。

## 问题根因

R1 在 `openclaw_voice_stream.py` 将模型分句后，分别调用 `play()`，每一句都通过 `send_pcm_for_playback()` 单独执行 `tts.start -> tts.end -> playback.done`。设备队列只能在单个 `tts.start(segment_total=N)` 序列内无缝填充；句与句之间必须等待最后 ACK、再开启一个新序列并传输音频。即使前方 TTS 已预合成，也会产生明显的**句间空白**。部分 TTS 语音段还包含前后静音。

## R2 修正

- 保留 OpenClaw 的 SSE 文本流和原有 24kHz Vivian 合成，模型持续输出时，可按自然句末把若干句合成一组（默认约 72 字），提前在内存中合成音频。
- 不逐句调用 `send_pcm_for_playback`。等待模型这轮文字输出正常结束、所有 TTS 分组合成完成，然后保守修剪句组间超过自然停顿的近静音 PCM，最终**整个答复只调用一次原有喇叭播放 API**。
- 一次播放内部仍由 `split_pcm_for_device` 按设备段大小分段、通过既有两个缓冲槽和 ACK 无缝续播；路由、断线重连、状态回执继续由原实现负责。
- `OPENCLAW_VOICE_SMOOTH_PLAYBACK=true` 为新默认，仅当 `OPENCLAW_VOICE_INCREMENTAL=true` 的 HomeAgent companion 语音请求有效。旧 R1 一句一播可切回。
- SSE 无 `[DONE]`、流异常或工具控制事件异常时，不开始播报未完成的中间答复，避免播报错误且绝不重试已经提交的 Agent 工具操作。

**明确的取舍**：设备固件目前不提供可预先未知总长度、且可动态封尾的连续音频序列接口。为了在不修改固件、不改变成熟的 ACK/网络路由协议下消除句间播放队列重置，R2 会等这一轮**全部声音准备完毕后再开始播放**。相比 R1 首句边生成边播，**首次开口可能更晚**，但已把 TTS 合成与模型 SSE 接收重叠，因此未简单退回“模型回答完成后才启动 TTS”的旧链路。想同时做到句间真正无空白和更早首句播放，下一阶段需要设备固件支持动态长度连续序列/安全封尾及端到端测试。

## 部署

1. 在 Mac mini 备份当前工程和外置配置（密钥不要打包到对外文件）。停止唯一 Gateway 进程。
2. 用本包内 **完整 `gateway/` 目录**部署代码，保留 `~/.config/HomeAIAgent/gateway.env`、`~/.local/share/HomeAIAgent`、Voice Edge token 与既有 virtualenv。
3. 修复被 ZIP 解压器剥掉的执行位（本包已保存脚本权限）：

   ```bash
   cd /Volumes/yemol_HDDisk/HomeAIAgent/gateway
   chmod u+x ./run_full.sh
   ./run_full.sh
   ```

4. 检查启动日志：

   ```text
   [CFG] OpenClaw voice incremental=True (companion-only)
   [CFG] OpenClaw voice smooth_playback=True (R2 gapless reply-level)
   ```

5. 用主 HomeAgent 连续说三至五句话的请求，检查每轮 `VOICE-STREAM`：`mode=smooth ... playback_sequences=1`；听取衔接，并记录到第一声耗时。

回退句间策略（保留流式文本，其余能力不改）：

```bash
python3 tools/toggle_openclaw_voice_smooth.py off
# 按原流程重启唯一 Gateway；后续可 on 恢复
```

完全退回 R1 以前的非流式回答：

```bash
python3 tools/toggle_openclaw_voice_incremental.py off
# 按原流程重启唯一 Gateway
```

## 验收状态

离线针对性测试通过，涵盖 SSE 正常/错误/提前终止、音频合并与静音边界、单次设备播放、原生 24kHz 校验、音频路由、通知、认证及厨房相关回归。**未在实际 ESP32 / 两台 Mac / 24k Vivian 模型上试听或测量延迟**。部署前不能宣称已实机修复完成。
