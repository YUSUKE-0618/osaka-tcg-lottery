from __future__ import annotations

import hashlib
import re
import unicodedata
from dataclasses import dataclass, field, asdict
from datetime import datetime
from typing import Optional

METHOD_WEB = "Web申込"
METHOD_STORE_QR = "要来店（店頭QR）"
METHOD_STORE = "要来店（店頭受付）"


@dataclass
class Lottery:
    """1件の抽選情報。取れない項目は空のまま（推測で埋めない）。"""

    category: str = ""            # ポケカ / ワンピース
    title: str = ""               # 商品名（ページのタイトル）
    store: str = ""               # 店舗名
    area: str = ""                # エリア
    apply_start: Optional[datetime] = None
    apply_end: Optional[datetime] = None   # 締切
    apply_period_text: str = ""   # 受付期間の原文
    result_text: str = ""         # 結果発表日（原文）
    purchase_text: str = ""       # 購入期間（原文）
    method: str = ""              # 申込方法
    method_kind: str = METHOD_WEB  # バッジ種別: Web申込 / 要来店（店頭QR）
    conditions: str = ""          # 条件（短く）
    apply_url: str = ""           # 申込リンク
    source_url: str = ""          # 情報源URL
    source_id: str = ""
    status_text: str = ""         # サイト上の状態表示（販売中/販売終了など）
    first_seen: Optional[datetime] = None
    last_seen: Optional[datetime] = None
    extra: dict = field(default_factory=dict)

    def dedup_key(self) -> str:
        """タイトル＋店舗＋締切日＋URL で重複排除。"""
        deadline = self.apply_end.strftime("%Y-%m-%d") if self.apply_end else ""
        url = self.apply_url or self.source_url
        raw = "|".join([norm(self.title), norm(self.store), deadline, url.strip()])
        return hashlib.sha1(raw.encode("utf-8")).hexdigest()

    def to_dict(self) -> dict:
        d = asdict(self)
        for k in ("apply_start", "apply_end", "first_seen", "last_seen"):
            v = d.get(k)
            d[k] = v.isoformat() if v else ""
        return d


def norm(s: str) -> str:
    s = unicodedata.normalize("NFKC", s or "")
    s = re.sub(r"\s+", "", s)
    return s.lower()
