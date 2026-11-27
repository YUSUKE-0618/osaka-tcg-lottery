"""店頭QR方式の店舗: Web検索で LivePocket のURLを探す。

- まず LivePocket のサイト内検索（店舗名キーワード）で探す（APIキー不要）
- 検索APIが設定されていれば、Web検索結果のURL・スニペットからも livepocket.jp/e/xxxx を抜き出す
- 見つけたURLは必ず LivePocket のページを開いて、会場名／販売元がその店舗か確認する
  （店舗ごとにURLが違うため、店舗名とURLは必ずセットで扱う。別店舗のURLは捨てる）
- 見つからなければ「要来店（店頭QR）」として店舗名と受付期間（手入力分のみ）を表示
"""
from __future__ import annotations

import re

from ..http import FetchBlocked, FetchError, PoliteFetcher
from ..search import BaseSearch
from ..textutil import nfkc
from . import livepocket
from .base import SourceResult

_LP = re.compile(r"livepocket\.jp/e/([A-Za-z0-9_\-]+)")


def extract_livepocket_urls(text: str) -> list[str]:
    return [f"https://livepocket.jp/e/{m}" for m in dict.fromkeys(_LP.findall(text or ""))]


def store_matches(ev: dict, match: list[str]) -> bool:
    hay = nfkc(" ".join([ev.get("venue", ""), ev.get("organizer", ""), ev.get("address", ""),
                         ev.get("title", "")]))
    return all(nfkc(m) in hay for m in match)


def collect(src: dict, fetcher: PoliteFetcher, settings: dict,
            searcher: BaseSearch | None) -> SourceResult:
    res = SourceResult(src["id"], src.get("name", src["id"]))
    store = src["store"]
    pending = {"store": store, "area": src.get("area", ""),
               "period": src.get("manual_period", ""), "source_id": src["id"]}
    skip_status = set(src.get("skip_status", ["販売終了", "中止"]))
    found: dict[str, str] = {}  # livepocket url -> 情報源URL（見つかった場所）

    # 1) LivePocket サイト内検索
    lp_kws = src.get("livepocket_keywords", [])
    if lp_kws:
        cands = livepocket.search_candidates(fetcher, lp_kws, int(src.get("max_pages", 1)), res)
        if cands is None:
            res.notes.append(f"LivePocket内検索は不可: {res.reason}")
            res.status, res.reason = "ok", ""  # 検索ページ不可でも Web検索側は続ける
            cands = {}
        for c in cands.values():
            if c["status"] in skip_status:
                continue
            if all(nfkc(m) in c["card_text"] for m in src.get("match", [store])):
                found.setdefault(c["url"], c["url"])
        res.notes.append(f"LivePocket内検索の候補 {len(found)} 件")

    # 2) Web検索API（X などに公開された QR の飛び先URL）
    if searcher is None:
        res.notes.append("検索API未設定（BRAVE_API_KEY または GOOGLE_CSE_KEY/GOOGLE_CSE_CX）のためWeb検索はスキップ")
    else:
        before = len(found)
        for q in src.get("queries", []):
            try:
                hits = searcher.search(q)
            except Exception as e:  # APIエラーは報告して続行
                res.notes.append(f"検索失敗「{q}」: {type(e).__name__}: {str(e)[:120]}")
                continue
            for h in hits:
                for u in extract_livepocket_urls(h.url + " " + h.snippet):
                    found.setdefault(u, h.url)
        res.notes.append(f"Web検索の候補 {len(found) - before} 件")

    # 3) 候補を開いて「店舗名とURLのセット」を確認
    for lp_url, hit_url in found.items():
        try:
            p = fetcher.get(lp_url)
        except (FetchBlocked, FetchError) as e:
            res.notes.append(f"{lp_url}: {e}")
            continue
        ev = livepocket.parse_event(p.text, lp_url, settings)
        if not store_matches(ev, src.get("match", [store])):
            res.notes.append(f"別店舗のため不採用: {lp_url}（会場: {ev['venue'] or '不明'}）")
            continue
        lot = livepocket.event_to_lottery(ev, settings, src["id"], store=store,
                                          area=src.get("area", ""),
                                          method_note="※店頭QRの飛び先URL")
        if not lot.category:
            res.notes.append(f"ポケカ／ワンピースと判定できず除外: {ev['title']}")
            continue
        lot.source_url = hit_url or lp_url
        res.items.append(lot)

    if not res.items:
        res.qr_pending.append(pending)
        if searcher is None and not lp_kws:
            res.status = "skipped"
            res.reason = "検索手段なし（検索API未設定・LivePocket検索キーワードなし）。要来店（店頭QR）として表示"
        elif searcher is None:
            res.reason = "申込URL未検出（Web検索APIは未設定）。要来店（店頭QR）として表示"
        else:
            res.reason = "申込URL未検出。要来店（店頭QR）として表示"
    return res
