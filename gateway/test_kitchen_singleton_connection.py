#!/usr/bin/env python3
import asyncio
from pathlib import Path

import companion_gateway as g


class FakeWS:
    def __init__(self):
        self.closed = False
        self.close_code = None
        self.close_reason = None
        self.sent = []

    async def close(self, code=None, reason=None):
        self.closed = True
        self.close_code = code
        self.close_reason = reason

    async def send(self, value):
        self.sent.append(value)


async def _run() -> None:
    g.KITCHEN_SESSIONS.clear()
    g.KITCHEN_CONNECTIONS.clear()

    old = g.KitchenSession(ws=FakeWS(), device_id="KitchenTerminal-iPadMini-TEST")
    old.connection_role = "ui"
    g.KITCHEN_CONNECTIONS.append(old)
    await g._register_kitchen_primary_session(old)
    assert g.KITCHEN_SESSIONS == [old]

    newer = g.KitchenSession(ws=FakeWS(), device_id="KitchenTerminal-iPadMini-TEST")
    newer.connection_role = "ui"
    g.KITCHEN_CONNECTIONS.append(newer)
    await g._register_kitchen_primary_session(newer)
    assert g.KITCHEN_SESSIONS == [newer], "newest UI socket must be the only primary"
    assert old.ws.closed and old.ws.close_code == 4001, "old duplicate primary must be replaced"

    aux = g.KitchenSession(ws=FakeWS(), device_id="KitchenTerminal-iPadMini-TEST")
    aux.connection_role = "qa-upload"
    g.KITCHEN_CONNECTIONS.append(aux)
    await g._register_kitchen_primary_session(aux)
    assert g.KITCHEN_SESSIONS == [newer], "Q&A upload socket must not become another Kitchen client"

    # Backward-compatible demotion protects an older cached page which doesn't
    # send connection_role but later reveals itself via qa.start/food.scan.start.
    legacy_aux = g.KitchenSession(ws=FakeWS(), device_id="KitchenTerminal-iPadMini-LEGACY")
    legacy_aux.connection_role = "ui"
    g.KITCHEN_CONNECTIONS.append(legacy_aux)
    await g._register_kitchen_primary_session(legacy_aux)
    assert legacy_aux in g.KITCHEN_SESSIONS
    g._demote_kitchen_aux_session(legacy_aux, "qa-upload")
    assert legacy_aux not in g.KITCHEN_SESSIONS
    assert legacy_aux.connection_role == "qa-upload"

    source = Path(g.__file__).read_text(encoding="utf-8")
    assert "connection_role:'ui'" in source
    assert "connection_role:'qa-upload'" in source
    assert "connection_role:'food-scan'" in source
    assert "GATEWAY_PROCESS_LOCK_FILE" in source
    assert "_acquire_gateway_process_lock()" in source

    print("PASS: Kitchen singleton connection routing + process guard")


if __name__ == "__main__":
    asyncio.run(_run())
