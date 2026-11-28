"""SQLite 保存。タイトル＋店舗＋締切日＋URLで重複排除し、初検出日時を保持する。"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

from .models import Lottery, norm
from .textutil import JST

SCHEMA = """
CREATE TABLE IF NOT EXISTS lotteries (
  key TEXT PRIMARY KEY,
  data TEXT NOT NULL,
  first_seen TEXT NOT NULL,
  last_seen TEXT NOT NULL
);
"""

_DT_FIELDS = ("apply_start", "apply_end", "first_seen", "last_seen")


def _to_lottery(d: dict) -> Lottery:
    d = dict(d)
    for k in _DT_FIELDS:
        v = d.get(k)
        d[k] = datetime.fromisoformat(v) if v else None
    return Lottery(**d)


class Store:
    def __init__(self, path: str | Path):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(path))
        self.conn.execute(SCHEMA)

    def upsert(self, lot: Lottery, now: datetime) -> bool:
        """新規なら True。既存なら最新の取得内容で置き換え、first_seen だけ保持。"""
        key = lot.dedup_key()
        row = self.conn.execute("SELECT data, first_seen FROM lotteries WHERE key=?", (key,)).fetchone()
        if row:
            merged = lot.to_dict()
            merged["first_seen"] = row[1]
            # 「○日で終了扱い」の期限は最初に見つけたときの値を保つ（毎回延びないように）
            old_extra = json.loads(row[0]).get("extra") or {}
            if old_extra.get("stale_after") and merged.get("extra", {}).get("stale_after"):
                merged["extra"]["stale_after"] = min(old_extra["stale_after"], merged["extra"]["stale_after"])
            merged["last_seen"] = now.isoformat()
            self.conn.execute("UPDATE lotteries SET data=?, last_seen=? WHERE key=?",
                              (json.dumps(merged, ensure_ascii=False), now.isoformat(), key))
            return False
        # 締切が後からわかった場合など、同じ抽選の古い行（締切なし）が残らないように置き換える
        first_seen = now
        same = (norm(lot.title), norm(lot.store), (lot.apply_url or lot.source_url).strip())
        for k, data in self.conn.execute("SELECT key, data FROM lotteries").fetchall():
            d = json.loads(data)
            if (norm(d.get("title", "")), norm(d.get("store", "")),
                    (d.get("apply_url") or d.get("source_url") or "").strip()) == same \
                    or (d.get("source_url") == lot.source_url and norm(d.get("title", "")) == norm(lot.title)):
                if d.get("first_seen"):
                    first_seen = min(first_seen, datetime.fromisoformat(d["first_seen"]))
                self.conn.execute("DELETE FROM lotteries WHERE key=?", (k,))
        lot.first_seen = first_seen
        lot.last_seen = now
        self.conn.execute("INSERT INTO lotteries(key, data, first_seen, last_seen) VALUES (?,?,?,?)",
                          (key, json.dumps(lot.to_dict(), ensure_ascii=False),
                           now.isoformat(), now.isoformat()))
        return True

    def prune(self, should_delete) -> int:
        """条件に合う保存済みデータを消す（絞り込み条件を変えたときの掃除用）。"""
        rows = self.conn.execute("SELECT key, data FROM lotteries").fetchall()
        n = 0
        for key, data in rows:
            if should_delete(_to_lottery(json.loads(data))):
                self.conn.execute("DELETE FROM lotteries WHERE key=?", (key,))
                n += 1
        return n

    def all(self) -> list[Lottery]:
        rows = self.conn.execute("SELECT data FROM lotteries").fetchall()
        return [_to_lottery(json.loads(r[0])) for r in rows]

    def commit(self):
        self.conn.commit()

    def close(self):
        self.conn.commit()
        self.conn.close()


ENDED_WORDS = ("販売終了", "受付終了", "中止")


def is_ended(lot: Lottery, now: datetime) -> bool:
    if lot.apply_end and lot.apply_end < now:
        return True
    # 締切が無く開始日だけわかる告知は、開始から5日たったら終了扱い（多くの抽選の受付は数日のため）
    if not lot.apply_end and lot.apply_start and now - lot.apply_start > timedelta(days=5):
        return True
    # 締切が取れない記事は、掲載から stale_days 日（既定14日）で終了扱い
    stale = (lot.extra or {}).get("stale_after")
    if not lot.apply_end and stale and datetime.fromisoformat(stale) < now:
        return True
    return lot.status_text in ENDED_WORDS
