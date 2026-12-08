# HomeAIAgent Gateway R3.1a — 连续提问计时与超时恢复

**严格基线：已实机通过的 R3.1（Python 3.9 / Vivian 24kHz / Gateway-only 动态播放）。** 本包不是从尚未部署的 R3.2 累积而来。

## 为什么改

Gateway 中有两套独立时限：

- **连续提问监听窗口：15 秒**（`HOMEAI_FOLLOWUP_TIMEOUT_SEC`）。开始第二次提问并通过一次性 arm_id 验证后，旧窗口立即关闭；录音 / 识别 / AI 判断过程不会因这个旧窗口到期而被取消。**回答成功播放完毕后**才为下一轮重新发放完整 15 秒窗口和新的 arm_id。这在 R3.1 中已经有正确机制，保持不变。
- **AI Context Judge：12 秒**（`HOMEAI_FOLLOWUP_JUDGE_TIMEOUT_SEC`）。这是单独一次 OpenClaw 请求超时，不是上面的 15 秒监听窗口。更改监听超时时间不能解决 Judge `ReadTimeout`。

## R3.1a 新增

1. Judge 发生 `ReadTimeout` / `ConnectTimeout` 等网络超时后，原语音请求仍未被批准、不会送入 OpenClaw 主会话。系统保留上一轮对话，只向设备发送**新的 15 秒一次性 arm_id**，允许用户不用唤醒词再说一次。只允许**一次恢复**，再次超时即关闭以免无限监听；显式唤醒或成功新回答会重置此预算。
2. 具有可核对上一轮内容的明确纠错（例如“我说的是沪深指数，而不是恒生指数，帮我重新说一下”），可在验证有效连续提问令牌、较高音频信噪比、上下文实际出现被纠正词、没有夹带其他操作后免除独立 Judge。其它模糊追问仍由 AI 判断，不是关键词批量放行。
3. Context Judge 使用最近 3 轮的短上下文（长内容保留首尾），减少独立判断负担；临时 Judge 会话的删除请求转入受跟踪的异步任务，不额外阻塞用户。
4. 日志新增：`[FOLLOWUP-REARM] reason=judge_error:ReadTimeout ... timeout=15.0s arm_id=... retries=1`。超时第二次会出现 `exhausted`，不会重复创建无穷的监听窗口。

## 部署

1. 停止运行中的 Gateway：在前台终端按 Ctrl+C。
2. **先备份当前 R3.1 完整 Gateway 文件夹**，然后用本 ZIP 的完整 `gateway/` 文件夹替换原工程。
3. 不覆盖 `/Users/yemol/.config/HomeAIAgent/gateway.env`、设备注册/密钥、运行数据。无需重新配置 Vivian / SenseVoice / R3 动态缓冲。
4. 按原流程启动：

```bash
cd /Volumes/yemol_HDDisk/HomeAIAgent/gateway
chmod u+x ./run_full.sh
./run_full.sh
```

## 验收

- 让逐光解释一段内容，收到回答后 15 秒内自然追问；追问回答播完后应看到新的 `[FOLLOWUP] armed ... timeout=15.0s arm_id=...`，且 arm_id 和上一轮不同。
- 尝试明确纠错；期望 `[FOLLOWUP-FAST] action=correction`、`decision=continue`。
- 如果出现 `FOLLOWUP-JUDGE-WARN ... ReadTimeout`：应随后看到 `[FOLLOWUP-REARM] ... retries=1`；此时原问题**没有被回答**，可直接重新提问一次。重试成功后才会重新建立通常的连续对话窗口。
- R3 动态播放仍应有 `[VOICE-DYNAMIC] PASS` 和 `playback_sequences=1 mode=continuous`。

## 回退

停止 Gateway，恢复之前备份的 R3.1 完整工程即可；无需改固件和外部配置。

## 限制

R3.1a 不能消除远端模型繁忙造成的全部 `ReadTimeout`；可明确纠错时规避一次额外的 Judge 调用，并在 Judge 网络超时时提供一次受限的无唤醒重试。不允许不相关语音在失败时直接进入用户的主对话会话。
