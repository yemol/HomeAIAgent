#!/usr/bin/env python3
"""2026-10-21 read-only Today Menu diagnostic regression.

Run offline with no live Gateway, Obsidian, mic, A6 or OpenClaw credentials.
"""
import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory
import companion_gateway as g

orig_dir = g.KITCHEN_MENU_DIR
orig_extra = g.KITCHEN_TODAY_EXTRA_FILE
orig_menu = g.KITCHEN_CURRENT_MENU
orig_state = g.KITCHEN_CURRENT_STATE
orig_view = g.KITCHEN_CURRENT_VIEW
try:
    with TemporaryDirectory() as td:
        root=Path(td)
        g.KITCHEN_MENU_DIR = root / '晚餐推荐'
        g.KITCHEN_TODAY_EXTRA_FILE = root / 'legacy-missing.json'
        g.KITCHEN_CURRENT_MENU = None
        file = g.KITCHEN_MENU_DIR / (g._kitchen_today() + '.md')

        # Missing: no fake menus or changes; the Home refresh explains the absence.
        info = g._kitchen_today_diagnostic()
        assert info['status'] == 'missing' and not file.exists(), info
        asyncio.run(g._kitchen_show_home())
        assert '未找到' in g.KITCHEN_CURRENT_VIEW['menu_error']
        assert 'menu_error' in g._kitchen_html().decode('utf8')
        assert not file.exists()

        # A genuinely valid Obsidian document keeps the original authoritative source.
        g.KITCHEN_MENU_DIR.mkdir()
        valid = g._kitchen_empty_today_menu()
        valid['items'] = [{'name':'清炒芦笋','category':'vegetable','cook_order':1}]
        valid['recipes'] = [g.ensure_recipe_prep_first({
           'name':'清炒芦笋', 'type_label':'蔬菜',
           'estimated_text':'约10分钟','ingredients':['芦笋 1把'],
           'seasoning':['盐 适量'], 'prep_items':['芦笋洗净'],
           'steps':['下锅炒熟出锅'], 'step_timers':[None], 'key_points':[],
        })]
        file.write_text(g._kitchen_serialize_menu(valid),encoding='utf-8')
        info = g._kitchen_today_diagnostic()
        assert info['status'] == 'ok' and info['dishes'] == 1, info
        before=file.read_bytes()
        asyncio.run(g._kitchen_show_home())
        assert not g.KITCHEN_CURRENT_VIEW['menu_error']
        assert len(g.KITCHEN_CURRENT_VIEW['items']) == 1
        assert file.read_bytes() == before

        # Bad schema must surface errors rather than silently render no menu.
        file.write_text('---\ntype: other\nschema: wrong\ndate: 2026-10-21\n---\n',encoding='utf8')
        info = g._kitchen_today_diagnostic()
        assert info['status'] == 'error' and 'KitchenMenuError' in info['error'], info
        asyncio.run(g._kitchen_show_home())
        assert 'KitchenMenuError:' in g.KITCHEN_CURRENT_VIEW['menu_error']
        assert not g.KITCHEN_CURRENT_VIEW['items']

        # Valid empty menu is distinct from a missing/invalid menu.
        file.write_text(g._kitchen_serialize_menu(g._kitchen_empty_today_menu()),encoding='utf-8')
        info = g._kitchen_today_diagnostic()
        assert info['status'] == 'empty', info
        asyncio.run(g._kitchen_show_home())
        assert '没有可用菜品' in g.KITCHEN_CURRENT_VIEW['menu_error']
finally:
    g.KITCHEN_MENU_DIR=orig_dir
    g.KITCHEN_TODAY_EXTRA_FILE=orig_extra
    g.KITCHEN_CURRENT_MENU=orig_menu
    g.KITCHEN_CURRENT_STATE=orig_state
    g.KITCHEN_CURRENT_VIEW=orig_view
print('PASS Kitchen Today Menu diagnostic: missing, valid, invalid, empty; no mutation')
