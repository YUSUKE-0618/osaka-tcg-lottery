from __future__ import annotations

from pathlib import Path

import yaml

DEFAULT_SETTINGS = {
    "min_interval_sec": 1.0,
    "timeout_sec": 20,
    "user_agent": "OsakaTCGLotteryWatcher/0.1 (personal info-only bot)",
    "city_marker": "大阪市",
    "areas": [],
    "other_area_name": "大阪市内その他",
    "categories": {},
}


def load_config(path: str | Path) -> dict:
    with open(path, encoding="utf-8") as f:
        cfg = yaml.safe_load(f) or {}
    settings = dict(DEFAULT_SETTINGS)
    settings.update(cfg.get("settings") or {})
    # 1秒に1回より速くはしない（設定で小さくされても1.0秒に引き上げ）
    settings["min_interval_sec"] = max(1.0, float(settings["min_interval_sec"]))
    cfg["settings"] = settings
    cfg["sources"] = cfg.get("sources") or []
    ids = [s.get("id") for s in cfg["sources"]]
    if len(ids) != len(set(ids)):
        raise ValueError("sources.yaml: id が重複しています")
    for s in cfg["sources"]:
        if not s.get("id") or not s.get("type"):
            raise ValueError(f"sources.yaml: id と type は必須です: {s}")
    return cfg
