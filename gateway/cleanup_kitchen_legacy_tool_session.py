#!/usr/bin/env python3
"""Delete the legacy persistent Kitchen background-tool OpenClaw session only.

Run while the normal Gateway is already online so its embedded SSH forward is
available at OPENCLAW_BASE_URL. The real KitchenTerminal chat session is never
selected by this script.
"""
import asyncio

import companion_gateway as g


async def main() -> int:
    user = str(g.OPENCLAW_KITCHEN_TOOL_USER or "").strip()
    protected = {
        str(g.OPENCLAW_USER or "").strip(),
        str(g.OPENCLAW_MINI_USER or "").strip(),
        str(g.OPENCLAW_KITCHEN_USER or "").strip(),
    }
    if not user or user in protected:
        print(f"[REFUSED] unsafe legacy Kitchen tool user={user!r}")
        return 2

    key = g._openclaw_voice_session_key(user)
    print(f"[KITCHEN-TOOL-CLEANUP] deleting legacy background session key={key}")
    try:
        await g._openclaw_gateway_rpc(
            "sessions.delete",
            {"key": key, "deleteTranscript": True},
            timeout=g.OPENCLAW_INFO_CLEANUP_TIMEOUT_SEC,
        )
    except Exception as exc:
        text = str(exc).lower()
        if any(token in text for token in ("not found", "no such", "missing", "unknown session")):
            print("[OK] legacy Kitchen tool session is already absent")
            return 0
        print(f"[FAIL] {type(exc).__name__}: {exc}")
        return 1

    print("[OK] legacy Kitchen background-tool session deleted")
    print(f"[PROTECTED] persistent Kitchen chat remains user={g.OPENCLAW_KITCHEN_USER}")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
