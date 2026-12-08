"""Durable, bounded delta news queue; independent of feed and archive state."""
from __future__ import annotations
import hashlib
import json
import os
import re
import tempfile
import time
from pathlib import Path

MAX_PENDING = 80
MAX_SEEN = 20000
MAX_AGE = 24 * 3600
MAX_ATTEMPTS = 3


def keys(item):
    cat = item.category
    result = [cat + ':id:' + item.item_id]
    if item.source_url and item.headline:
        result.append(cat + ':article:' + item.source_url + '\n' + item.headline)
    return [hashlib.sha256(k.encode()).hexdigest() for k in result]


def spoken_text(text):
    text = re.sub(r'https?://[^\s，。；！？]+', '', str(text or ''))
    text = re.sub(r'[`*_#|<>\[\]]', '', text)
    return ' '.join(text.split()).strip()


class NewsQueue:
    def __init__(self, path: Path):
        self.path = path
        self.healthy = True
        self.seen = {}
        self.rows = []
        if path.exists():
            data = json.loads(path.read_text(encoding='utf-8'))
            if data.get('version') != 1 or not isinstance(data['seen'], dict) or not isinstance(data['rows'], list):
                raise ValueError('invalid news state')
            self.seen, self.rows = data['seen'], data['rows']
            # A crash between audio ACK and commit is ambiguous. Do not replay
            # automatically: this is neither completed nor a known failure.
            for row in self.rows:
                if row['state'] == 'playing':
                    row['state'] = 'unknown'
            self.save()

    def save(self):
        try:
            self._save()
        except Exception:
            self.healthy = False
            raise

    def _save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, name = tempfile.mkstemp(dir=self.path.parent, prefix='.news-')
        try:
            with os.fdopen(fd, 'w', encoding='utf-8') as f:
                json.dump({'version': 1, 'seen': self.seen, 'rows': self.rows}, f, ensure_ascii=False)
                f.flush()
                os.fsync(f.fileno())
            os.replace(name, self.path)
        finally:
            if os.path.exists(name):
                os.unlink(name)

    def _remember(self, item, now):
        ks = keys(item)
        known = any(k in self.seen for k in ks)
        self.seen.update({k: now for k in ks})
        return known

    def prune(self, now):
        for row in self.rows:
            if row['state'] in ('pending', 'interrupted', 'failed') and now - row['created'] > MAX_AGE:
                row['state'] = 'expired'
        if len(self.seen) > MAX_SEEN:
            self.seen = dict(sorted(self.seen.items(), key=lambda kv: kv[1])[-MAX_SEEN:])
        inactive = [r for r in self.rows if r['state'] in ('completed', 'unknown', 'expired') or (r['state'] != 'playing' and r['attempts'] >= MAX_ATTEMPTS)]
        active = [r for r in self.rows if r not in inactive]
        self.rows = inactive[-200:] + active

    def ingest(self, before, after, succeeded, slot, enabled, now=None):
        if not self.healthy:
            raise RuntimeError('news state requires restart')
        now = time.time() if now is None else now
        # Current cache is never an announcement backlog, including on install.
        for item in before:
            self._remember(item, now)
        self.prune(now)
        count = 0
        live = sum(r['state'] in ('pending','interrupted','failed','playing') and r['attempts'] < MAX_ATTEMPTS for r in self.rows)
        for item in after:
            category = {'游戏': 'game', '金融': 'finance'}.get(item.category)
            if category not in succeeded:
                continue
            known = self._remember(item, now)
            if known or category not in enabled or live >= MAX_PENDING:
                continue
            self.rows.append(dict(id=keys(item)[0], category=category, headline=spoken_text(item.headline), summary=spoken_text(item.summary), slot=slot, created=now, state='pending', attempts=0, next=now))
            live += 1
            count += 1
        self.prune(now)
        self.save()
        return count

    def eligible(self, enabled, now=None):
        if not self.healthy:
            return []
        now = time.time() if now is None else now
        return sorted([r for r in self.rows if r['category'] in enabled and r['state'] in ('pending','interrupted','failed') and r['attempts'] < MAX_ATTEMPTS and r['next'] <= now and now-r['created'] <= MAX_AGE], key=lambda r: (r['created'], r['category'] != 'game'))

    def transition(self, row, state, now=None):
        if not self.healthy:
            raise RuntimeError('news state requires restart')
        now = time.time() if now is None else now
        row['state'] = state
        if state == 'playing':
            row['attempts'] += 1
        elif state in ('interrupted','failed'):
            row['next'] = now + (60 if state == 'interrupted' else 120)
        self.save()
