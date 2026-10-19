# HomeAIAgent Gateway R3.1 — Python 3.9 Stream Fix

日期：2026-10-19
基线：HomeAIAgent_Gateway_FULL_R3_DYNAMIC_VIVIAN_GATEWAY_ONLY_20261019.zip
适用：Mac mini Gateway Python 3.9 + OpenClaw SSE + Vivian 24k + NetworkSpeaker 动态缓冲。

## 修复原因

实机日志：

```text
[VOICE-STREAM] enabled for companion turn
[VOICE-STREAM-ERROR] no replay or retry error=NameError: name 'anext' is not defined
```

原因：`companion_gateway.py::_send_dynamic_voice_pcm()` 直接使用了 Python 3.10 才引入的 `anext(iterator)` 和 `anext(iterator, default)`，但当前 Gateway 实际由 Python 3.9 运行。预启动配置检查不会执行这些代码，因此配置及设备连接正常，只有首次进入动态语音播放时失败。

修复：改用 Python 3.9 即支持的 `await iterator.__anext__()`，并捕获 `StopAsyncIteration` 处理第二段不存在的正常情况。空音频仍报错，不会发送无效语音。其余流式会话、SSE、Vivian 合成、动态预缓冲、设备路由、播放事件及通知保护**未改动**。

## 升级和验收

1. 在 Mac mini 上停止唯一 Gateway，备份当前完整的 `gateway` 目录；**保留** `~/.config/HomeAIAgent/gateway.env`、安全设备注册表与密钥、`~/.local/share/HomeAIAgent/` 运行数据。
2. 解压本完整 ZIP 并将其中的 `gateway/` 覆盖部署到现有工程。此包不包含活动 `gateway.env`、SSH 凭据或令牌。
3. 在 Gateway 目录运行：

   ```bash
   cd /Volumes/yemol_HDDisk/HomeAIAgent/gateway
   chmod u+x ./run_full.sh
   ./run_full.sh
   ```

4. 现有配置 `OPENCLAW_VOICE_INCREMENTAL=true`、`OPENCLAW_VOICE_DYNAMIC_PLAYBACK=true` 在外部 `gateway.env` 中保存，无需再次运行开关脚本。确认启动输出这两项为 `True`。
5. 先说一个**无副作用**的测试请求，例如“逐光，用一百五十字介绍一下你的语音功能。”确认：`[VOICE-DYNAMIC] prefill=2`、`[VOICE-DYNAMIC] PASS`、`[VOICE-STREAM] ... mode=continuous`、最终正常完成播放；听取是否有欠载、明显停顿或截断。
6. 此版本未在实际 Mac mini Python 3.9 + 喇叭上验收，测试结果仅覆盖离线模拟及 Python 3.9 语法静态解析。

## 原请求注意

之前“在秋季 Steam 新品节找 5–10 个游戏并放到 Obsidian 根目录”这一轮可能已经通过 OpenClaw 执行了部分文件操作，Gateway 在尝试播放时才失败。请先检查 Obsidian 根目录是否已有该文件，避免重新发出写入命令造成重复或覆盖。音频错误**不能**证明 OpenClaw 工具调用没有执行。

## 回退

若仍异常，在停止 Gateway 后执行：

```bash
cd /Volumes/yemol_HDDisk/HomeAIAgent/gateway
python3 tools/toggle_openclaw_voice_dynamic.py off
./run_full.sh
```

此回退使用 R2 整轮连续播放，代价是首音更慢；不要自动重试已包含文件写入或设备控制的用户请求。

## 离线验证

- `python -m unittest -q test_r3_python39_compat test_voice_dynamic_r3 test_openclaw_stream_gateway_integration test_openclaw_voice_stream`：38 项通过。
- `ast.parse(..., feature_version=(3,9))`：通过。
- Python 源码编译/完整 ZIP 校验：通过。
- 未改任何 ESP32、Mini、Dock 或 Voice Edge 服务文件。
