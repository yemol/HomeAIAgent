#!/usr/bin/env python3
"""Safely adjust only the HomeAIAgent follow-up window in gateway.env.

Gateway reads config at startup. This command does not touch device auth,
Voice Edge tokens, provider assignments, other user preferences or firmware.
"""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import re
import shutil
import tempfile
from datetime import datetime


KEY = "HOMEAI_FOLLOWUP_TIMEOUT_SEC"


def update_window(path: Path, seconds: int) -> Path:
    if not 8 <= seconds <= 20:
        raise ValueError("Follow-up window must be 8..20 seconds")
    if path.is_symlink() or not path.is_file():
        raise RuntimeError(f"配置文件不存在或为符号链接: {path}")
    original = path.read_text(encoding="utf-8")
    token_pattern = re.compile(rf"^\s*(?:export\s+)?{re.escape(KEY)}\s*=", re.ASCII)
    lines = original.splitlines(keepends=True)
    new_lines: list[str] = []
    found = False
    for line in lines:
        if token_pattern.match(line) and not line.lstrip().startswith("#"):
            if not found:
                new_lines.append(f"{KEY}={seconds}\n")
                found = True
            # Later duplicate assignments are removed to make the result explicit.
        else:
            new_lines.append(line)
    if not found:
        if new_lines and not new_lines[-1].endswith("\n"):
            new_lines.append("\n")
        new_lines.append(f"{KEY}={seconds}\n")
    updated = "".join(new_lines)
    if updated == original:
        return path
    backup = path.with_name(path.name + ".backup_before_followup_" + datetime.now().strftime("%Y%m%d_%H%M%S_%f"))
    shutil.copy2(path, backup)
    os.chmod(backup, 0o600)
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                         prefix=".gateway_followup_", delete=False) as temp:
            temp.write(updated)
            tmp_path = Path(temp.name)
        os.chmod(tmp_path, 0o600)
        os.replace(tmp_path, path)
    finally:
        if tmp_path and tmp_path.exists():
            tmp_path.unlink()
    return backup


def main() -> None:
    parser = argparse.ArgumentParser(description="Tune A5 no-wake follow-up window safely")
    parser.add_argument("--seconds", type=int, default=15)
    parser.add_argument("--config", type=Path, default=Path(os.environ.get(
        "HOMEAI_CONFIG_FILE", str(Path.home() / ".config/HomeAIAgent/gateway.env"))))
    args = parser.parse_args()
    try:
        backup = update_window(args.config.expanduser(), args.seconds)
    except (OSError, ValueError, RuntimeError) as exc:
        raise SystemExit(f"[FAIL] {exc}") from exc
    if backup == args.config.expanduser():
        print(f"[OK] 原配置已是 {args.seconds}s，无需修改")
    else:
        print(f"[OK] 连续追问窗口设为 {args.seconds}s（重启 Gateway 生效）")
        print(f"[BACKUP] {backup}")
    print("[SAFE] A6、ASR、TTS、OpenClaw、Token、网络音箱及小K配置未修改")


if __name__ == "__main__":
    main()
