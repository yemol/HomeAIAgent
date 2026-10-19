#!/usr/bin/env python3
import asyncio
import json

import companion_gateway as g


class FakeClient:
    async def __aenter__(self):
        return self
    async def __aexit__(self, exc_type, exc, tb):
        return False


class FakeResponse:
    def json(self):
        content = json.dumps({
            "recipes": [{
                "name": "番茄炒蛋",
                "reason": "优先使用番茄",
                "type_label": "主菜",
                "estimated_text": "约15分钟",
                "ingredients": ["番茄2个", "鸡蛋3个"],
                "seasoning": ["盐适量"],
                "prep_items": ["番茄切块", "鸡蛋打散"],
                "steps": ["热锅炒蛋盛出", "下番茄炒软后回锅鸡蛋调味"],
                "key_points": ["番茄炒软再回蛋"]
            }]
        }, ensure_ascii=False)
        return {"choices": [{"message": {"content": content}}]}


async def main() -> None:
    captured = {}
    cleaned = []

    old_snapshot = g._food_snapshot
    old_client = g._openclaw_http_client
    old_post = g._post_with_retry
    old_cleanup = g._cleanup_openclaw_kitchen_tool_session

    def fake_snapshot():
        return {"items": [
            {"name": "番茄", "unit": "个", "quantity": 2},
            {"name": "鸡蛋", "unit": "个", "quantity": 6},
        ]}

    def fake_client(timeout):
        return FakeClient()

    async def fake_post(client, url, **kwargs):
        captured["headers"] = dict(kwargs.get("headers") or {})
        captured["json"] = dict(kwargs.get("json") or {})
        return FakeResponse()

    async def fake_cleanup(key):
        cleaned.append(key)

    try:
        g._food_snapshot = fake_snapshot
        g._openclaw_http_client = fake_client
        g._post_with_retry = fake_post
        g._cleanup_openclaw_kitchen_tool_session = fake_cleanup

        entries = await g._kitchen_inventory_recommend_entries(["番茄"])
        assert entries and entries[0]["name"] == "番茄炒蛋"
        key = captured["headers"].get("x-openclaw-session-key", "")
        assert g._is_safe_kitchen_tool_session_key(key), key
        assert "user" not in captured["json"], "background tool must not create a persistent user session"
        assert cleaned == [key], "ephemeral tool session must be cleaned after request"
        print("PASS: Kitchen background tool uses one-shot OpenClaw session and cleanup")
    finally:
        g._food_snapshot = old_snapshot
        g._openclaw_http_client = old_client
        g._post_with_retry = old_post
        g._cleanup_openclaw_kitchen_tool_session = old_cleanup


if __name__ == "__main__":
    asyncio.run(main())
