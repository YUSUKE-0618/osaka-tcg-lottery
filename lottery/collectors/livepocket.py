"""LivePocket: キーワード検索 → 大阪府の会場だけ詳細を読み → 住所が大阪市内のものを登録。

ログイン・申込・購入は一切しません（公開されているイベントページを読むだけ）。
"""
from __future__ import annotations

import re
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from ..http import FetchBlocked, FetchError, PoliteFetcher
from ..models import METHOD_WEB, Lottery
from ..textutil import (detect_area, detect_category, label_value, nfkc,
                        page_lines, parse_range, shorten)
from .base import SourceResult

BASE = "https://livepocket.jp"
SEARCH_URL = BASE + "/event/search"
_EVENT_HREF = re.compile(r"^(?:https?://livepocket\.jp)?/e/([A-Za-z0-9_\-]+)/?$")
_STATUS_WORDS = ("販売終了", "販売中", "販売前", "受付中", "受付終了", "中止", "延期", "抽選受付中")
_TITLE_SUFFIX = re.compile(r"\s*の?チケット情報.*$|\s*[|｜]\s*LivePocket.*$")


def event_url(href: str) -> str | None:
    m = _EVENT_HREF.match(href.strip())
    return f"{BASE}/e/{m.group(1)}" if m else None


def parse_search(html: str) -> list[dict]:
    """検索結果から {url, card_text, status, pref} を抽出。"""
    soup = BeautifulSoup(html, "lxml")
    out: dict[str, dict] = {}
    for a in soup.find_all("a", href=True):
        url = event_url(a["href"])
        if not url:
            continue
        # カード全体のテキスト（リンク自身 or 親要素）を使う
        node = a
        text = nfkc(a.get_text(" ", strip=True))
        for _ in range(3):
            if "(" in text and ("年" in text or "/" in text):
                break
            if node.parent is None:
                break
            node = node.parent
            text = nfkc(node.get_text(" ", strip=True))
        pref = ""
        m = re.search(r"[(（](\S{2,3}[都道府県])[)）]", text)
        if m:
            pref = m.group(1)
        status = next((w for w in _STATUS_WORDS if text.startswith(w) or f" {w} " in f" {text[:40]} "), "")
        prev = out.get(url)
        if prev is None or len(text) > len(prev["card_text"]):
            out[url] = {"url": url, "card_text": text[:500], "status": status, "pref": pref}
    return list(out.values())


def has_next_page(html: str) -> bool:
    return "次のページ" in html or 'rel="next"' in html


def parse_event(html: str, url: str, settings: dict) -> dict:
    """イベント詳細ページから項目を抽出（ラベルが見つからない項目は空）。"""
    soup = BeautifulSoup(html, "lxml")
    # h1 がサイトロゴの場合があるので「LivePocket」を含まない最長の h1 を採用
    heads = [nfkc(h.get_text(" ", strip=True)) for h in soup.find_all("h1")]
    heads = [h for h in heads if h and "livepocket" not in h.lower()]
    title = max(heads, key=len) if heads else ""
    if not title:
        for tag in (soup.find("meta", attrs={"property": "og:title"}), soup.find("title")):
            raw = (tag.get("content") if tag and tag.name == "meta" else (tag.get_text() if tag else "")) or ""
            t = _TITLE_SUFFIX.sub("", nfkc(raw)).strip()
            if t and not t.endswith("..."):
                title = t
                break
    lines = page_lines(html)

    venue = ""
    address = ""
    for i, line in enumerate(lines):
        if line in ("会場", "会場:", "会場：") or line.startswith("会場 "):
            rest = line[2:].lstrip(":： ").strip()
            follow = lines[i + 1:i + 4]
            if rest:
                follow = [rest] + follow
            if follow:
                venue = follow[0]
            for f in follow[1:]:
                if re.search(r"[市区町村郡]", f) and re.search(r"\d", f):
                    address = f
                    break
            break

    organizer = label_value(lines, ["販売元", "主催"])
    period = label_value(lines, ["販売受付期間", "抽選受付期間", "受付期間", "応募期間"])
    result = label_value(lines, ["結果発表予定日", "当選発表", "抽選結果発表", "結果発表"])
    purchase = label_value(lines, ["購入期間", "販売期間", "引換期間", "受取期間"])
    cond_idx = next((i for i, l in enumerate(lines) if "応募方法" in l or "注意事項" in l), None)
    conditions = ""
    if cond_idx is not None:
        conditions = " ".join(l for l in lines[cond_idx + 1:cond_idx + 6] if l not in _STATUS_WORDS)
    status = next((w for w in _STATUS_WORDS if any(l == w for l in lines[:400])), "")

    full_text = " ".join(lines)
    start, end = parse_range(period) if period else (None, None)
    return {
        "title": title,
        "venue": venue,
        "address": address,
        "organizer": organizer,
        "period": period,
        "start": start,
        "end": end,
        "result": result,
        "purchase": purchase,
        "conditions": shorten(conditions, 220),
        "status": status,
        "full_text": full_text,
        "url": url,
    }


def is_osaka_city(ev: dict, settings: dict) -> bool:
    marker = settings.get("city_marker", "大阪市")
    loc = " ".join([ev.get("venue", ""), ev.get("address", "")])
    return marker in loc


def event_to_lottery(ev: dict, settings: dict, source_id: str, store: str = "",
                     area: str = "", method_note: str = "") -> Lottery:
    cats = settings.get("categories", {})
    category = detect_category(ev["title"], cats) or detect_category(ev["full_text"], cats)
    venue_name = re.sub(r"\s*[(（]\S{2,3}[都道府県][)）]\s*$", "", ev.get("venue", "")).strip()
    loc = " ".join([ev.get("venue", ""), ev.get("address", "")])
    method = "LivePocket（Web抽選・要会員登録）"
    if method_note:
        method += f" {method_note}"
    return Lottery(
        category=category,
        title=ev["title"],
        store=store or venue_name or ev.get("organizer", ""),
        area=area or detect_area(loc, settings.get("areas", []), settings.get("other_area_name", "")),
        apply_start=ev["start"],
        apply_end=ev["end"],
        apply_period_text=ev["period"],
        result_text=ev["result"],
        purchase_text=ev["purchase"],
        method=method,
        method_kind=METHOD_WEB,
        conditions=ev["conditions"],
        apply_url=ev["url"],
        source_url=ev["url"],
        source_id=source_id,
        status_text=ev["status"],
        extra={"address": ev.get("address", ""), "organizer": ev.get("organizer", "")},
    )


def search_candidates(fetcher: PoliteFetcher, keywords: list[str], max_pages: int,
                      res: SourceResult) -> dict[str, dict] | None:
    """LivePocket のサイト内検索。検索ページ自体が robots 等で禁止なら None。"""
    candidates: dict[str, dict] = {}
    for kw in keywords:
        for page in range(1, max_pages + 1):
            try:
                p = fetcher.get(SEARCH_URL, params={"word": kw, "page": page})
            except FetchBlocked as e:
                res.status, res.reason = "blocked", f"LivePocket検索ページ: {e}"
                return None
            except FetchError as e:
                res.notes.append(f"検索「{kw}」p{page}: {e}")
                break
            cards = parse_search(p.text)
            if page == 1:
                t = re.search(r"<title[^>]*>(.*?)</title>", p.text, re.S)
                res.notes.append(f"検索「{kw}」: HTTP {p.status} / {len(p.text)}文字 / "
                                 f"title={nfkc(t.group(1)).strip()[:40] if t else '-'} / イベント {len(cards)} 件")
            for c in cards:
                candidates.setdefault(c["url"], c)
            if not cards or not has_next_page(p.text):
                break
    return candidates


def collect(src: dict, fetcher: PoliteFetcher, settings: dict) -> SourceResult:
    res = SourceResult(src["id"], src.get("name", src["id"]))
    skip_status = set(src.get("skip_status", []))
    candidates = search_candidates(fetcher, src.get("keywords", []),
                                   int(src.get("max_pages_per_keyword", 1)), res)
    if candidates is None:
        return res
    if not candidates and res.notes:
        res.status, res.reason = "error", "検索ページを取得できませんでした: " + res.notes[-1]
        return res

    osaka = [c for c in candidates.values() if c["pref"] == "大阪府"]
    res.notes.append(f"検索ヒット {len(candidates)} 件（うち大阪府 {len(osaka)} 件）")
    for c in osaka:
        if c["status"] in skip_status:
            continue
        try:
            p = fetcher.get(c["url"])
        except (FetchBlocked, FetchError) as e:
            res.notes.append(f"{c['url']}: {e}")
            continue
        ev = parse_event(p.text, c["url"], settings)
        if not ev["status"]:
            ev["status"] = c["status"]
        if not is_osaka_city(ev, settings):
            res.notes.append(f"大阪市外または住所不明のため除外: {ev['venue'] or c['url']}")
            continue
        lot = event_to_lottery(ev, settings, src["id"])
        if not lot.category:
            res.notes.append(f"ポケカ／ワンピースと判定できず除外: {ev['title']}")
            continue
        if "抽選" not in ev["full_text"]:
            res.notes.append(f"抽選の記載がないため除外: {ev['title']}")
            continue
        res.items.append(lot)
    return res
