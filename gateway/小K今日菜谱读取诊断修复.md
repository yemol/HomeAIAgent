# HomeAIAgent Gateway｜小K今日菜谱读取诊断修复（2026-10-21）

## 基线与边界

- 基于用户当天提供的完整 `gateway(2).zip`，维持原有 R50.10b 小K单实例与 A6 认证实现；保留 2026-10-19 的 Voice Edge/连续对话更新。
- **只调整** `companion_gateway.py` 的小K今日菜谱诊断与首页错误反馈；新增只读离线回归 `test_kitchen_today_diagnostic_20261021.py`。
- 不改变 `kitchen_menu.py` 的原有 Kitchen Schema v1 解析规则、不增设第二菜单缓存、不创建新菜谱、不更改 OpenClaw、库存、提醒、A6 密钥、设备身份。

## 发现的确定问题

原 `_kitchen_show_home()` 在读取失败时捕获 `KitchenMenuError` 后直接丢弃错误，并把界面当作没有菜单。结果：文件丢失、路径不对、Markdown 解析失败等症状在首页无法区分。现改为：首页手动获取时显示错误原因并写 `[KITCHEN-TODAY-WARN]`；`/kitchen/health` 增加只读 `today_menu` 诊断。

由于交付包没有包含实际使用的 `~/.config/HomeAIAgent/gateway.env` 和 Obsidian 当天菜谱 `YYYY-MM-DD.md`，**尚不能断言 Mac 现场实际失败是哪一类**。本包提供明确证据，不擅自重写或扫描迁移用户数据。

## 安装

1. 停止当前 Gateway；备份正在使用的完整 Gateway 目录。
2. 解压本 ZIP，用其中完整 `gateway/` 目录替换旧 Gateway（不要仅覆盖单个 Python 文件）。`~/.config/HomeAIAgent/gateway.env`、`~/.local/share/HomeAIAgent` 位于 Gateway 目录外，保持原样。
3. 在新的 Gateway 目录运行：

```bash
xattr -dr com.apple.quarantine .
chmod -R u+rwX .
./run_full.sh
```

4. iPad 上刷新小K页面，点击首页的「获取今日菜谱」。若失败，首页会明确提示原因。

## 一条诊断命令

打开 Mac 上另一个终端执行：

```bash
curl -fsS http://127.0.0.1:8765/kitchen/health | python3 -c 'import sys,json; d=json.load(sys.stdin)["today_menu"]; print("date:",d["date"]); print("status:",d["status"]); print("dishes:",d["dishes"]); print("path:",d["path"]); print("error:",d["error"] or "无")'
```

结果：

- `status: ok`：指定文件可正常解析，`dishes` 为菜品数量。
- `status: missing`：该日期文件不存在。核对 `path` 和 Obsidian 实际存储位置，尤其是 `HOMEAI_KITCHEN_MENU_DIR`。
- `status: error`：存在权限、编码或 Kitchen Schema v1 格式异常；`error` 有具体原因。
- `status: empty`：文件存在且可解析，但没有菜品。

如 `missing`，核实真实配置：

```bash
grep -E '^[[:space:]]*(export[[:space:]]+)?HOMEAI_KITCHEN_MENU_DIR=' "$HOME/.config/HomeAIAgent/gateway.env"
```

如果没有此项配置，程序使用默认 `~/Library/Mobile Documents/iCloud~md~obsidian/Documents/自媒体工作流/晚餐推荐`。**不要直接把文件乱复制到这个默认目录**；应先找到 Obsidian 真正的单一存储路径，再决定是否需要改配置。改配置前请保留备份。

## 通过的离线测试

- `test_kitchen_today_diagnostic_20261021.py`: missing / normal / schema error / empty；只读，不改原菜谱。
- `test_kitchen_r36_obsidian_today_menu.py`、`test_kitchen_r49_2_cockpit_flow.py`、`test_kitchen_r50_10_shopping_identity_match.py` 等。
- `test_kitchen_singleton_connection.py`、`test_gateway_process_singleton.py`、A6 设备认证与未知设备清理、notification listener 测试。

> 离线测试不是 Mac/iPad/iCloud 的实机验收。读取状态以你现场 `/kitchen/health` 的结果为准。
