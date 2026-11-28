"""手入力の抽選情報（manual.yaml）を読み込む。"""
from __future__ import annotations

from pathlib import Path

import yaml

from ..models import METHOD_WEB, Lottery
from ..textutil import parse_range
from .base import SourceResult


def collect(src: dict, root: Path) -> SourceResult:
    res = SourceResult(src["id"], src.get("name", src["id"]))
    path = root / src.get("file", "manual.yaml")
    if not path.exists():
        res.status, res.reason = "skipped", f"{path.name} がありません"
        return res
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as e:
        res.status, res.reason = "error", f"{path.name} の書き方に誤りがあります: {str(e)[:120]}"
        return res
    for i, e in enumerate(data.get("entries") or []):
        if not isinstance(e, dict) or not (e.get("title") and e.get("store")):
            res.notes.append(f"{i + 1}件目: title と store は必須です")
            continue
        period = str(e.get("period") or "")
        start, end = parse_range(period) if period else (None, None)
        res.items.append(Lottery(
            category=str(e.get("category") or ""),
            title=str(e["title"]),
            store=str(e["store"]),
            area=str(e.get("area") or ""),
            apply_start=start,
            apply_end=end,
            apply_period_text=period,
            result_text=str(e.get("result") or ""),
            purchase_text=str(e.get("purchase") or ""),
            method=str(e.get("method") or "手入力"),
            method_kind=METHOD_WEB if e.get("apply_url") else str(e.get("method_kind") or "要来店（店頭QR）"),
            conditions=str(e.get("conditions") or ""),
            apply_url=str(e.get("apply_url") or ""),
            source_url=str(e.get("source_url") or ""),
            source_id=src["id"],
        ))
    return res
