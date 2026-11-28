"""X公式API（従量課金）で、指定アカウントの新しい投稿だけを読み、抽選情報を取り出す。

想定する投稿の形（例: @OnchainOutlaw）:
    🏯近畿地方 | 大阪府2件
    《古本市場　東住吉店（大阪府）- 1件》
    ・ワンピースカード抽選販売（ブースターパック　神の支配）
    https://livepocket.jp/e/07lnd - 11/29(日)23:59〆

- t.co の短縮リンクは、APIが返す元のURL（expanded_url）に戻して使う
- 店舗名とURLは、同じ《店舗》ブロックの中にあるものだけをセットにする
- 大阪市内のエリア名（または allow_stores）を店舗名に含むものだけ取り込む
- 前回読んだ投稿ID（since_id）を data/x_state.json に保存し、新しい投稿だけ読む（費用を抑える）

環境変数 X_BEARER_TOKEN が無ければ何もしません。
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

import requests

from ..models import METHOD_WEB, Lottery
from ..textutil import detect_area, detect_category, nfkc, parse_one
from .base import SourceResult

API = "https://api.x.com/2"
_STORE = re.compile(r"《\s*(.+?)\s*[（(]\s*(\S{2,3}[都道府県])\s*[)）]\s*(?:-\s*\d+\s*件)?\s*》")
_URL = re.compile(r"https?://\S+")
_DEADLINE = re.compile(r"[-‐–—]\s*(\d{1,2}\s*/\s*\d{1,2}\s*(?:[(（][^)）]{1,3}[)）])?\s*(?:\d{1,2}:\d{2})?)\s*〆")


def expand_urls(text: str, entities: dict | None) -> str:
    for u in (entities or {}).get("urls", []) or []:
        short, full = u.get("url"), u.get("expanded_url") or u.get("unwound_url")
        if short and full:
            text = text.replace(short, full)
    return text


def parse_post(text: str) -> list[dict]:
    """投稿本文から {store, pref, title, url, deadline_text} のリストを取り出す。"""
    out = []
    store = pref = None
    title = ""
    for raw in nfkc(text).splitlines():
        line = raw.strip()
        if not line:
            continue
        m = _STORE.search(line)
        if m:
            store, pref, title = re.sub(r"\s+", " ", m.group(1)), m.group(2), ""
            continue
        if store is None:
            continue
        if line.startswith(("・", "･", "•")):
            title = line.lstrip("・･• ").strip()
            continue
        u = _URL.search(line)
        if u:
            d = _DEADLINE.search(line)
            out.append({"store": store, "pref": pref, "title": title,
                        "url": u.group(0).rstrip(")）,、"),
                        "deadline_text": d.group(1).replace(" ", "") if d else ""})
    return out


def _load_state(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def collect(src: dict, settings: dict, root: Path, session=None) -> SourceResult:
    res = SourceResult(src["id"], src.get("name", src["id"]))
    token = os.environ.get("X_BEARER_TOKEN")
    if not token:
        res.status, res.reason = "skipped", "X APIのキー（X_BEARER_TOKEN）未設定"
        return res
    http = session or requests.Session()
    headers = {"Authorization": f"Bearer {token}"}
    state_path = root / "data" / "x_state.json"
    state = _load_state(state_path)
    cats = settings.get("categories", {})
    areas = settings.get("areas", [])
    allow = [nfkc(a) for a in src.get("allow_stores", [])]
    area_words = [nfkc(k) for a in areas for k in a.get("keywords", [])]

    for username in src.get("accounts", []):
        st = state.setdefault(username, {})
        try:
            if not st.get("user_id"):  # 初回だけ（User Read）
                r = http.get(f"{API}/users/by/username/{username}", headers=headers, timeout=20)
                r.raise_for_status()
                st["user_id"] = r.json()["data"]["id"]
            params = {"max_results": int(src.get("max_posts_per_run", 20)),
                      "exclude": "replies,retweets",
                      "tweet.fields": "created_at,entities,note_tweet"}
            if st.get("since_id"):
                params["since_id"] = st["since_id"]
            r = http.get(f"{API}/users/{st['user_id']}/tweets", headers=headers, params=params, timeout=20)
            r.raise_for_status()
            body = r.json()
        except (requests.RequestException, KeyError, ValueError) as e:
            res.notes.append(f"@{username}: 取得失敗 {type(e).__name__}: {str(e)[:120]}")
            continue
        posts = body.get("data") or []
        res.notes.append(f"@{username}: 新しい投稿 {len(posts)} 件")
        if body.get("meta", {}).get("newest_id"):
            st["since_id"] = body["meta"]["newest_id"]
        for p in posts:
            note = p.get("note_tweet") or {}
            text = expand_urls(note.get("text") or p.get("text", ""), note.get("entities") or p.get("entities"))
            post_url = f"https://x.com/{username}/status/{p['id']}"
            for e in parse_post(text):
                name = nfkc(e["store"])
                if e["pref"] != "大阪府":
                    continue
                if not (any(w in name for w in area_words) or any(a in name for a in allow)):
                    res.notes.append(f"大阪市内か判定できず除外: {e['store']}（allow_stores に足すと取り込みます）")
                    continue
                if "livepocket.jp" not in e["url"] and not src.get("allow_other_urls", True):
                    continue
                end = parse_one(e["deadline_text"], end=True) if e["deadline_text"] else None
                res.items.append(Lottery(
                    category=detect_category(e["title"], cats) or detect_category(text, cats),
                    title=e["title"] or "（抽選）",
                    store=e["store"],
                    area=detect_area(name, areas, settings.get("other_area_name", "")),
                    apply_end=end,
                    apply_period_text=f"〜{e['deadline_text']}（締切）" if e["deadline_text"] else "",
                    method="LivePocket（Web抽選・店頭QRの飛び先）" if "livepocket.jp" in e["url"] else "",
                    method_kind=METHOD_WEB,
                    apply_url=e["url"],
                    source_url=post_url,
                    source_id=src["id"],
                ))
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
    return res
