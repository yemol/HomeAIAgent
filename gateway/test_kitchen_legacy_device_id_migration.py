#!/usr/bin/env python3
from pathlib import Path

for name in ('companion_gateway.py','kitchen_full.html'):
    text=Path(name).read_text(encoding='utf-8')
    assert "^KitchenTerminal-iPadMini-[0-9]+$" in text, name
    assert "localStorage.setItem('kitchen.device_id',canonicalDeviceId)" in text, name
print('PASS kitchen legacy device id migration')
