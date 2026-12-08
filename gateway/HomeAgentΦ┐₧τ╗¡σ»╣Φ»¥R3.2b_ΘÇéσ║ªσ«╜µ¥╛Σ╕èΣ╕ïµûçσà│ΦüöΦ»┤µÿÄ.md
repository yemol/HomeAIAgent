# HomeAgent 连续对话 R3.2b（适度宽松上下文关联）

## 版本基线
- 唯一基线：用户 2026-10-24 上传的 `归档.zip`（原压缩包根目录是 Gateway 文件）。
- 与前次 R3.2 比较：原用户版本未包含 R3.2 的上下文语义判断；除 `companion_gateway.py`、`context/followup.py`、`context/natural_dialog.py` 和两份自然对话测试之外，原有同路径代码与 R3.2 一致。
- 本包保留用户实际上传代码的其他文件，只在必要处合入 R3.2 连接判定机制，并将语义 Judge 提示调整为「合理上下文延伸可继续，明显无关才忽略」。

## 行为
- 唤醒或按键开始，回答后滚动开启 30 秒追问窗口；不需要连续重复唤醒词。
- 免唤醒追问首先检查音频质量；仅极少数明确控制指令走原有快速通道，其余交隔离的 OpenClaw Context Judge。
- Judge 采用适度宽松的语义判断：简短省略、代词、追问细节、同一任务相邻角度或合理延伸，优先 continue；与当前问答明显没有关系的新主题、闲聊、环境语音 ignore。
- 误判拒绝后最多静默重新监听两次；第三次结束当前免唤醒链。有效追问会重置计数。
- 明确重新唤醒或按键仍允许开启全新话题。
- 被拒绝语音不会进入正常 OpenClaw 会话历史；判断器为隔离的临时 session。

## 配置
持久环境配置位于 `~/.config/HomeAIAgent/gateway.env`（不包含在本包）：

```ini
HOMEAI_NATURAL_DIALOG_DEFAULT_ON=true
HOMEAI_NATURAL_DIALOG_CONTEXT_GATE=true
HOMEAI_NATURAL_DIALOG_LISTEN_SEC=30
```

默认 `HOMEAI_NATURAL_DIALOG_CONTEXT_GATE=true`。若以前测试曾将其设为 false，请改回 true，否则免唤醒语音仍会只凭音频质量直接放行。

## 部署
1. 停止现有 Gateway，备份当前整个 `gateway` 目录。
2. 用本 ZIP 中的 `gateway/` **完整替换**已有目录，不要把它的内容套在另一个 `gateway/gateway/` 里。注意该包已根据你刚上传的最新文件合并，不要回退到旧交付包。
3. 保留 Gateway 外部的持久数据与环境配置。进入正确的 Gateway 目录后执行：

```bash
xattr -dr com.apple.quarantine .
chmod -R u+rwX .
./run_full.sh
```

4. 检查启动日志 `judge=context_gate gate=on`；如为 `gate=off`，检查持久 `gateway.env`。

## 实机验收
- 问「最近黄金价格怎么样？」→「那昨天呢？」→「现在买合适吗？」：应保持连续对话。
- 问「推荐点游戏」→「有没有适合女生玩的？」：应当延续。
- 上一轮在聊游戏，30 秒内对旁人说「晚上去超市买牛奶」：应当静默忽略。
- 无关声音误触后，如果主人马上补一句真正追问，在剩余的重试窗口内应仍有机会被接受。
- 观察 `[FOLLOWUP-JUDGE] decision=continue` / `decision=ignore` 和 `elapsed=...ms`。

## 边界与测试
- 判定模型只能阅读文本上下文，无法辨识声纹、说话方向或者音频是否来自电视。巧合地承接当前上下文的旁人语音仍有误接可能。
- 非明确控制的追问多一次独立模型判定，可能增加首答时间；保留原 TTS/ASR/30 秒追问机制。
- 本地代码与模拟外部服务测试：49 tests + 4 subtests 通过；没有在用户真实 Mac、麦克风或 OpenClaw 服务端实测模型判定质量。
