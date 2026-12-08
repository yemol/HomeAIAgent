#!/usr/bin/env python3
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import ast
import json
import unittest
from game_daily_archive import GameDailyArchive, OWNER

SAMPLE = '''---
tags:
  - 日记
Type: DailyNote
---
# 口播稿任务列表
![[等待完成的工作.base]]

### 📰 今日日报快捷引用
- 小红书当日爆款：[[小红书爆款/2026-11-25-小红书爆款]] ✅
- 游戏资讯：[[每日情报/2026-11-25-游戏资讯]] ✅
- 综合日报：[[每日情报/2026-11-25-日报]] ✅

# 今日完成工作记录
1. 

# 健身打卡区
- [ ] 上午健身
- [ ] 下午健身
- [ ] 散步
- [ ] 跑步

# 个人笔记
测试用个人笔记，原文必须保留。
'''

@dataclass
class Item:
    item_id: str
    category: str = '游戏'
    headline: str = '测试资讯'
    summary: str = '原始摘要'
    source: str = '官方'
    source_url: str = 'https://example.com/news'
    published_at: str = '2026-11-25T08:00:00+08:00'
    content_hash: str = 'abc'
    priority: int = 1

class TestArchive(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.vault = self.root / 'vault'
        self.archive = GameDailyArchive(self.root / 'data', self.vault)
        self.day = '2026-11-25'
        self.now = datetime(2026, 11, 25, 9, tzinfo=timezone(timedelta(hours=8)))
        self.a = Item('a')
        self.b = Item('b', headline='第二条资讯', source_url='https://example.com/second')
        self.finance = Item('finance', category='金融')
        self.original = self.vault / '每日情报' / (self.day + '-游戏资讯.md')
        self.report = self.vault / '每日情报' / (self.day + '-逐光游戏资讯.md')
        self.diary = self.vault / '日记' / (self.day + '.md')
    def setup_vault(self):
        self.original.parent.mkdir(parents=True)
        self.diary.parent.mkdir(parents=True)
        self.original.write_text('已有游戏日报\n', encoding='utf-8')
        self.diary.write_text(SAMPLE, encoding='utf-8')
    def data(self, day=None):
        return json.loads((self.archive.root / ((day or self.day) + '.json')).read_text())
    def test_four_batches_restart_dedup_updates(self):
        self.archive.capture([self.a, self.finance], self.now)
        self.archive.capture([self.a, self.b], self.now + timedelta(hours=3))
        self.archive = GameDailyArchive(self.root / 'data', self.vault)
        self.archive.capture([replace(self.a, item_id='a2'), replace(self.b, summary='新进展')], self.now + timedelta(hours=7))
        self.archive.capture([self.b], self.now + timedelta(hours=13))
        body = self.data()
        self.assertEqual(len(body['entries']), 2)
        self.assertEqual(body['entries'][0]['ids'], ['a', 'a2'])
        self.assertEqual(len(body['entries'][1]['versions']), 2)
        self.assertIn('09:00:00', body['entries'][0]['first_seen'])
        self.assertIn('16:00:00', body['entries'][1]['versions'][1]['recorded_at'])
    def test_existing_diary_exactly_preserved_idempotent(self):
        self.setup_vault()
        self.archive.capture([self.a, self.b], self.now)
        self.archive.export_pending(self.day)
        text = self.diary.read_text()
        extra = f'- 逐光游戏资讯：[[每日情报/{self.day}-逐光游戏资讯]] ✅\n'
        self.assertEqual(text.replace(extra, ''), SAMPLE)
        self.assertIn('累计 2 条', self.report.read_text())
        self.assertIn('<https://example.com/news>', self.report.read_text())
        self.assertEqual(self.original.read_text(), '已有游戏日报\n')
        self.archive.export_pending(self.day)
        self.assertEqual(self.diary.read_text(), text)
        # Another generator rewrites the daily note: repair today's reference.
        self.diary.write_text(SAMPLE)
        self.archive.export_pending(self.day)
        self.assertEqual(self.diary.read_text(), text)
    def test_icloud_missing_and_delayed_diary(self):
        self.archive.capture([self.a], self.now)
        self.archive.export_pending(self.day)
        self.assertFalse(self.vault.exists())
        self.original.parent.mkdir(parents=True)
        self.diary.parent.mkdir(parents=True)
        self.archive.export_pending(self.day)
        self.assertTrue(self.report.exists())
        self.assertFalse(self.diary.exists())
        self.diary.write_text(SAMPLE)
        self.archive.export_pending('2026-11-26')
        self.assertIn('逐光游戏资讯', self.diary.read_text())
    def test_midnight_and_empty_finance(self):
        self.archive.capture([self.a], self.now)
        self.archive.capture([self.a, self.b], self.now + timedelta(days=1))
        self.archive.capture([self.finance], self.now + timedelta(days=2))
        self.assertEqual(len(self.data()['entries']), 1)
        self.assertEqual(len(self.data('2026-11-26')['entries']), 2)
        self.assertFalse((self.archive.root / '2026-11-27.json').exists())
    def test_local_failure_retry(self):
        with patch.object(self.archive, '_record', side_effect=OSError('disk unavailable')):
            self.archive.capture([self.a], self.now)
            self.archive.capture([self.b], self.now + timedelta(hours=3))
            self.assertEqual(len(self.archive.pending), 2)
        self.archive.flush()
        self.assertEqual(len(self.data()['entries']), 2)
        self.assertFalse(self.archive.pending)
    def test_unowned_file_and_missing_heading(self):
        self.setup_vault()
        self.archive.capture([self.a], self.now)
        self.report.write_text('手工创建的文件')
        self.archive.export_pending(self.day)
        self.assertEqual(self.report.read_text(), '手工创建的文件')
        self.assertEqual(self.diary.read_text(), SAMPLE)
        self.report.unlink()
        self.diary.write_text('私人日记\n')
        self.archive.export_pending(self.day)
        self.assertEqual(self.diary.read_text(), '私人日记\n')
        self.assertTrue(self.report.read_text().startswith(OWNER))
    def test_gateway_hooks_static(self):
        tree = ast.parse(Path(__file__).with_name('companion_gateway.py').read_text())
        funcs = {x.name: x for x in tree.body if isinstance(x, (ast.FunctionDef, ast.AsyncFunctionDef))}
        for name in ('refresh_info_from_skill', 'main', 'game_daily_archive_loop'):
            self.assertTrue(any(isinstance(x, ast.Call) and isinstance(x.func, ast.Name) and x.func.id == '_capture_game_daily_archive' for x in ast.walk(funcs[name])), name)
        self.assertIn('game_daily_task', ast.unparse(funcs['main']))

if __name__ == '__main__':
    unittest.main(verbosity=2)
