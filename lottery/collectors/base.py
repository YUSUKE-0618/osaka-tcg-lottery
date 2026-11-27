from __future__ import annotations

from dataclasses import dataclass, field

from ..models import Lottery


@dataclass
class SourceResult:
    source_id: str
    name: str
    status: str = "ok"          # ok / error / blocked / skipped / disabled / excluded
    reason: str = ""
    items: list[Lottery] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)  # 個別ページの失敗・除外理由など
    qr_pending: list[dict] = field(default_factory=list)  # 要来店（店頭QR）表示用

    def summary(self) -> dict:
        return {
            "id": self.source_id,
            "name": self.name,
            "status": self.status,
            "count": len(self.items),
            "reason": self.reason,
            "notes": self.notes[:30],
        }
