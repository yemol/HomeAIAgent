# HomeAIAgent Voice Edge 软件性能优化 R2（2026-10-19）

本次仅替换 Mac mini Gateway 完整工程。基于 **FollowupQuick R1** 原版，不修改 Air 的 P0.9 `voice_edge.py`／Qwen 常驻服务，也不改终端固件、A6、安全规则、小K、夜间白噪音、设备音频格式或 SSH 隧道。

## 更改

1. **Vivian 短句 PCM 内存缓存**。对于相同且较短的语音文本，命中后直接返回先前有效的 24kHz PCM，不必重新向 Air 请求合成。默认最多 12MiB、有效 600 秒、最多 28 字（含标点），包含数字、斜线、`@` 的句子不缓存，超过单项缓存上限或完整 24k 验证未通过的语音不缓存。只存进程内，不落盘，不保存 Token；进程重启自动清空；先做配置/Token 权限验证，不能绕过安全检查。已有 FollowupQuick R1 **整句重播**路径仍保持优先、独立工作。
2. **复用单次回答中的 Voice Edge HTTP 连接**。一条较长回答中的短句由同一 AsyncClient 处理，减少连接建立与释放开销。仍一次只提交当前需要合成的短句；可以在前一段语音播放时生成后一段，与 R1 的并发边界相同。
3. **增加 TTS 实际接收首个音频块的统计**。新增 `[VOICE-EDGE-PERF]` 日志：`header_ms`、`first_pcm_ms`、`full_phrase_ms`、`blocks`、`audio_s`。这里的 `first_pcm_ms` 表示 **Gateway 收到 /v1/tts/stream 第一个 HTTP 音频块** 的时刻，不是远程 Qwen 模型内部 first-token，也不是用户耳朵听到第一声；`first_phrase_ready` 表示可交给 ESP 的整个短句已经到齐。只有通过对照两者，才能判断后续是否值得改逐 PCM 播放。
4. **不触碰音色/音质**。Vivian、INT4 模型、24kHz PCM16、拼接顺序、句间连接、两槽队列、NetworkSpeaker 重连策略不变；无豆包或外网 fallback。

## 限制

- 对第一次出现的新问题，仍需 OpenClaw 生成和 Vivian 合成，不能保证首句 4–7 秒立即消失；缓存只对**同一进程中重复出现的相同短句**有效。
- R2 仅做 Gateway 端开销控制和测量。MacBook Air 的模型生成器能否进一步加快 TTFA，需要检查 `voice_air_p09` 和模型服务的完整源码后，在 Air 上独立对照测试。
- 不要把 `turn_total` 当首声延迟；它包含播放全部音频及部分等待。
- 单次语音会话请求可能包含隐私文本；缓存最多存 10 分钟于进程内内存。对更严格隐私要求，可完全关闭缓存，Gateway 其他功能不受影响。

## 持久化配置（可选；不填采用内置默认）

```ini
VOICE_EDGE_TTS_CACHE_MB=12
VOICE_EDGE_TTS_CACHE_TTL_SEC=600
VOICE_EDGE_TTS_CACHE_MAX_CHARS=28
```

设 `VOICE_EDGE_TTS_CACHE_MB=0` 关闭短句缓存。**不需要重新运行** `configure_voice_edge.sh enable`，此前成功写入的 `gateway.env` 和 Token 原样沿用。初次部署不要乱调分句字数，保留 28/48 基线。

## 观察和基准测试

启动唯一 Gateway 进程后，另开 Mac mini 终端：

```bash
cd <HOMEAI_ROOT>/gateway
bash tools/benchmark_vivian_r2.sh --rounds 3
bash tools/benchmark_vivian_r2.sh --rounds 3 --with-cache
```

这两个命令使用运行中 Gateway 的 `127.0.0.1:18791` 隧道，只生成测试 PCM **不发到任何实体音箱**、不修改 MacBook Air 的服务。`--with-cache` 同一句第二次起理论上出现 `[VOICE-EDGE-CACHE] hit`，实际节约时长应看同机的 BENCH 日志。

自然对话中，请观察：
- 首次语句 `[VOICE-EDGE-PERF] first_pcm_ms=... full_phrase_ms=...`
- 缓存短句 `[VOICE-EDGE-CACHE] hit ...`
- 最后 `[LATENCY] asr=... agent=... tts_first_ready=... turn_total=...`

若 `first_pcm_ms` 本来就慢，需要优先优化 **Air 端模型的流式生成**；若 `first_pcm_ms` 很短、`full_phrase_ms` 很长，才值得结合终端协议考虑真正渐进播放。两者不可混为一谈。

## 安装和回滚

1. Ctrl+C 停止正在运行的 Gateway，保留旧工程完整备份（**不要**同时运行两个 Gateway）。
2. 将本次 ZIP 解压得到完整 `gateway/`，替换旧工程目录。`gateway.env`、设备 registry 和 Token 在项目外，无需迁移。
3. 执行 `bash check_speech.sh` 检查，再执行 `./run_full.sh`。
4. 若有异常，停止新进程后恢复备份目录。请在日志中提供 `VOICE-EDGE-PERF` / `VOICE-EDGE-CACHE` / `LATENCY` 与设备端播放结果。

**验收边界：本地模拟请求与静态测试不等同于 Mac mini + Air + ESP 实机验收。**
