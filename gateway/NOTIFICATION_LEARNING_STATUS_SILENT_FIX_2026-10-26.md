# OpenClaw 后台自学状态静音修复（2026-10-26）

## 本次修复

以用户提供的 `gateway(3).zip` 为唯一代码基线，**只修改 Gateway 的异步通知逻辑**，不更改 OpenClaw 自学、记忆、模型、设备固件、Voice Edge、连续对话或小K功能。

实际问题：OpenClaw 会把后台自学进度 `💾 Learned: updated ...` 写进助手会话历史；Gateway 通知监听器将所有未关联当前语音请求的助手行当作提醒，误送去 TTS。

改动说明（`companion_gateway.py`）：

- 识别**异步通知开头**的内部状态 `💾 Learned: ...` 或 `Learned: ...`，不入提醒队列、不进入播报。学习内容仍保留在 OpenClaw 原始会话与日志，不删除知识。
- 已经记入旧 `notification_queue.json` 的相同状态项，在重新载入时会排除并从队列文件清理；播报调度前也再检查一次，避免历史遗留误播报。
- 不使用泛化关键词规则：不会过滤含“学习”“更新”或中间包含 `Learned: updated` 的正常提醒；不修改普通语音对话的回答文本。
- 丢弃时出现 `[NOTIFY-SILENT]` 本地诊断记录，但不发送 TTS。

## 升级步骤（完整目录包）

1. **先停止当前 Gateway**（在正在运行 `./run_full.sh` 的终端按 `Ctrl+C`）；OpenClaw 服务本身不必关闭。
2. 在 Mac 上备份现有 `HomeAIAgent/gateway` 文件夹；解压本 ZIP，里面是一整个 `gateway` 文件夹，用它替换原文件夹。不要在运行中覆盖文件。
3. 你的机器专属配置仍按原有机制放在 `~/.config/HomeAIAgent/gateway.env`，不包含在本 ZIP；勿复制真实密钥到工程文件。
4. 在新的 `gateway` 目录运行：

   ```bash
   chmod u+x ./run_full.sh
   python3 test_notification_learning_status_silence.py
   python3 test_notification_listener_offline.py
   ./run_full.sh
   ```

5. 下次 OpenClaw 后台自学产生状态时，Gateway 日志应出现 `[NOTIFY-SILENT]`，但不应播放“Learned updated”。正式提醒仍应正常播报。

## 回退方式

停止 Gateway，将备份的原 `gateway` 目录恢复并重新执行 `./run_full.sh`。机器配置目录及 OpenClaw 学习数据均无需修改。

## 验证范围

- 离线新测试：多种 `Learned` 状态写法、非状态正常提醒、主机与 Mini 双会话独立、旧队列清理、播报前兜底，均 PASS。
- 原通知监听、提醒路由、自然连续对话、流式 OpenClaw、Voice Edge 路由、A6 设备认证、小K关键测试均 PASS。
- 未实际连接用户的 Mac、OpenClaw 自学任务或硬件进行现场试听；如果上游换成其他状态前缀，需根据实时消息样本调整判断。
- 原工程包含一项依赖上层 `src/main.cpp` 固件源码的集成测试，仅提供 `gateway` 目录的 ZIP 不含该文件，因此此测试未能执行；原静态检查也因既有历史文档含绝对路径与原版 Kitchen 标记不符而报错。这些不是本补丁新产生的问题，本次未越界改动。
