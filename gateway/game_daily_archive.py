"""Local-first archive of the Gateway game feed. No model or network calls."""
from __future__ import annotations

import json
import os
import re
import tempfile
from dataclasses import asdict
from datetime import datetime, date
from pathlib import Path
from urllib.parse import urlsplit


SECTION = '### 📰 今日日报快捷引用'
OWNER = '<!-- homeai:game-daily-archive:a1 -->'
FIELDS = ('headline', 'summary', 'source', 'source_url', 'published_at')


def _atomic_write(path: Path, text: str, expected=None):
    # No vault directory creation: never accidentally write to an unsynced fake vault.
    fd, name = tempfile.mkstemp(prefix='.' + path.name + '.', suffix='.tmp', dir=path.parent)
    tmp = Path(name)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8', newline='') as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        if expected is not None:
            st = path.stat()
            if (st.st_ino, st.st_mtime_ns, st.st_size) != expected:
                raise OSError('note changed concurrently; retry')
            os.chmod(tmp, st.st_mode & 0o777)
        elif path.exists():
            raise OSError('target appeared concurrently; retry')
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def _read(path):
    # Preserve original CRLF and blank lines.
    with path.open('r', encoding='utf-8', newline='') as stream:
        st = os.fstat(stream.fileno())
        return stream.read(), (st.st_ino, st.st_mtime_ns, st.st_size)


def _text(value):
    value = ' '.join(str(value or '').split())
    return re.sub(r'([\\`*_\[\]<>#|!~])', r'\\\1', value)


def _link(value):
    value = str(value or '')
    try:
        parsed = urlsplit(value)
        if parsed.scheme in ('http', 'https') and parsed.hostname and not re.search(r'[\s<>\\\x00-\x1f]', value):
            return '<' + value + '>'
    except ValueError:
        pass
    return '未提供有效链接'


def _read_archive(path, day):
    if not path.exists():
        return {'date': day, 'entries': []}, None
    raw, st = _read(path)
    body = json.loads(raw)
    if body['date'] != day or not isinstance(body['entries'], list):
        raise ValueError('invalid archive schema')
    return body, st


class GameDailyArchive:
    def __init__(self, data_dir: Path, vault: Path):
        self.root = data_dir / 'game_daily_archive'
        self.vault = vault
        self.pending = {}  # local disk errors: retry without discarding captured snapshots
        self.exported = {}  # only touched by single export worker

    def capture(self, items, now: datetime):
        rows = [asdict(x) for x in items if x.category == '游戏']
        if rows:
            # Keep exact snapshot when local disk is temporarily unavailable.
            key = (now.date().isoformat(), json.dumps(rows, sort_keys=True, ensure_ascii=False))
            self.pending.setdefault(key, (now, rows))
        self.flush()

    def flush(self):
        for key, (now, rows) in list(self.pending.items()):
            try:
                self._record(rows, now)
            except Exception as exc:
                print(f'[GAME-DAILY-WARN] local archive pending date={key[0]} error={type(exc).__name__}: {exc}')
                break
            del self.pending[key]

    def _record(self, rows, now):
        day = now.date().isoformat()
        stamp = now.isoformat(timespec='seconds')
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        path = self.root / (day + '.json')
        body, st = _read_archive(path, day)
        changed = False
        for row in rows:
            content = {field: str(row.get(field) or '') for field in FIELDS}
            item_id = str(row['item_id'])
            # Exact ID or exact article headline+URL only, not semantic/news-event dedupe.
            matches = [e for e in body['entries'] if item_id in e['ids'] or (
                content['source_url'] and any(v['source_url'] == content['source_url'] and v['headline'] == content['headline'] for v in e['versions']))]
            if matches:
                entry = matches[0]
                if item_id not in entry['ids']:
                    entry['ids'].append(item_id)
                    changed = True
            else:
                entry = {'ids': [item_id], 'first_seen': stamp, 'versions': []}
                body['entries'].append(entry)
                changed = True
            if not any(all(v.get(f) == content[f] for f in FIELDS) for v in entry['versions']):
                entry['versions'].append(dict(content, recorded_at=stamp))
                changed = True
        if changed:
            _atomic_write(path, json.dumps(body, ensure_ascii=False, indent=2) + '\n', st)
            print(f"[GAME-DAILY] archived date={day} items={len(body['entries'])}")

    @staticmethod
    def render(body):
        lines = [OWNER, '# 逐光游戏资讯', '', f"日期：{body['date']} · 累计 {len(body['entries'])} 条", '', '记录的是 Gateway 展示列表中的资讯；时间为本地归档时间，并非阅读确认。', '']
        for index, entry in enumerate(body['entries'], 1):
            v = entry['versions'][0]
            lines += [f"## {index:02d}｜{_text(v['headline'])}", '', f"首次记录：{entry['first_seen'][11:19]}", '', _text(v['summary']), '', f"来源：{_text(v['source']) or '未提供'}", f"发布时间：{_text(v['published_at']) or '未提供'}", f"原文：{_link(v['source_url'])}", '']
            for v in entry['versions'][1:]:
                lines += [f"**更新记录 {v['recorded_at'][11:19]}**", '', _text(v['headline']), '', _text(v['summary']), '', f"来源：{_text(v['source']) or '未提供'}", f"发布时间：{_text(v['published_at']) or '未提供'}", f"原文：{_link(v['source_url'])}", '']
        return '\n'.join(lines) + '\n'

    def _export_day(self, path):
        day = path.stem
        date.fromisoformat(day)
        body, _ = _read_archive(path, day)
        report_dir = self.vault / '每日情报'
        diary_dir = self.vault / '日记'
        if not report_dir.is_dir() or not diary_dir.is_dir():
            raise OSError('Obsidian directories unavailable; retaining local archive')
        report = report_dir / (day + '-逐光游戏资讯.md')
        desired = self.render(body)
        st = None
        if report.exists():
            raw, st = _read(report)
            if not raw.startswith(OWNER + '\n'):
                raise OSError('report not owned by Gateway; refusing overwrite')
            if raw != desired:
                _atomic_write(report, desired, st)
        else:
            _atomic_write(report, desired)
        diary = diary_dir / (day + '.md')
        raw, st = _read(diary)  # Do not create a diary without the user's template.
        target = f'[[每日情报/{day}-逐光游戏资讯]]'
        if target in raw:
            return
        newline = '\r\n' if '\r\n' in raw else '\n'
        lines = raw.splitlines(keepends=True)
        idx = next((i for i, line in enumerate(lines) if line.strip() == SECTION), None)
        if idx is None:
            raise OSError('daily note shortcut section missing; report exists, diary untouched')
        end = idx + 1
        while end < len(lines) and lines[end].lstrip().startswith('- '):
            end += 1
        # Preserve every existing line; insert link after existing shortcuts.
        prefix = '' if end == 0 or lines[end-1].endswith(('\n', '\r')) else newline
        lines.insert(end, prefix + '- 逐光游戏资讯：' + target + ' ✅' + newline)
        _atomic_write(diary, ''.join(lines), st)

    def export_pending(self, today):
        if not self.root.exists():
            return
        for path in sorted(self.root.glob('????-??-??.json')):
            try:
                st = path.stat()
                fingerprint = (st.st_mtime_ns, st.st_size)
                # Re-check today's link after external daily-note generator writes.
                if path.stem != today and self.exported.get(path) == fingerprint:
                    continue
                self._export_day(path)
                if self.exported.get(path) != fingerprint:
                    print(f'[GAME-DAILY] Obsidian synced date={path.stem}')
                self.exported[path] = fingerprint
            except Exception as exc:
                print(f'[GAME-DAILY-WARN] Obsidian pending date={path.stem} error={type(exc).__name__}: {exc}')
