"""公式サイト等: 一覧ページから「抽選」を含むリンクを拾い、詳細ページのラベル付き項目を読む。"""
from __future__ import annotations

import re
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from ..http import FetchBlocked, FetchError, PoliteFetcher
from ..models import METHOD_WEB, Lottery
from datetime import timedelta

from ..textutil import (JST, detect_category, find_range_text, label_value,
                        nfkc, page_lines, parse_one, parse_range, shorten)
from .base import SourceResult

_LP_LINK = re.compile(r"https?://livepocket\.jp/e/[A-Za-z0-9_\-]+")

PERIOD_LABELS = ["抽選応募受付期間", "抽選応募期間", "応募受付期間", "抽選受付期間",
                 "応募期間", "受付期間", "抽選期間"]
RESULT_LABELS = ["抽選結果発表", "当選発表", "結果発表", "当落発表"]
PURCHASE_LABELS = ["購入期間", "注文期間", "販売期間", "お引き取り期間", "引換期間"]


def find_links(html: str, base_url: str, must: list[str], href_pattern: str) -> list[tuple[str, str]]:
    soup = BeautifulSoup(html, "lxml")
    pat = re.compile(href_pattern) if href_pattern else None
    seen: dict[str, str] = {}
    for a in soup.find_all("a", href=True):
        text = nfkc(a.get_text(" ", strip=True))
        if not text or not all(nfkc(m) in text for m in must):
            continue
        href = urljoin(base_url, a["href"])
        if pat and not pat.search(href):
            continue
        if href not in seen or len(text) > len(seen[href]):
            seen[href] = text
    return [(h, t) for h, t in seen.items()]


def parse_detail(html: str) -> dict:
    lines = page_lines(html)
    period = label_value(lines, PERIOD_LABELS)
    start, end = parse_range(period) if period else (None, None)
    soup = BeautifulSoup(html, "lxml")
    h = soup.find(["h1", "h2"])
    return {
        "title": nfkc(h.get_text(" ", strip=True)) if h else "",
        "period": period,
        "start": start,
        "end": end,
        "result": label_value(lines, RESULT_LABELS),
        "purchase": label_value(lines, PURCHASE_LABELS),
        "livepocket": sorted(set(_LP_LINK.findall(html))),
        "text": " ".join(lines),
    }


def collect(src: dict, fetcher: PoliteFetcher, settings: dict) -> SourceResult:
    res = SourceResult(src["id"], src.get("name", src["id"]))
    try:
        p = fetcher.get(src["url"])
    except FetchBlocked as e:
        res.status, res.reason = "blocked", str(e)
        return res
    except FetchError as e:
        res.status, res.reason = "error", f"一覧ページ取得失敗: {e}"
        return res
    links = find_links(p.text, p.final_url, src.get("link_must_contain", ["抽選"]),
                       src.get("link_href_pattern", ""))
    res.notes.append(f"「抽選」を含むリンク {len(links)} 件")
    cats = settings.get("categories", {})
    for href, link_text in links:
        detail = {"title": "", "period": "", "start": None, "end": None,
                  "result": "", "purchase": "", "livepocket": [], "text": ""}
        if src.get("follow_detail", True):
            try:
                dp = fetcher.get(href)
                detail = parse_detail(dp.text)
            except (FetchBlocked, FetchError) as e:
                res.notes.append(f"{href}: {e}（一覧の情報のみ登録）")
        # 一覧のリンク文字列先頭の掲載日（例: 2026年11月27日 / 2026.11.27）は商品名から外す
        link_title = re.sub(r"^\s*20\d{2}\s*[年./]\s*\d{1,2}\s*[月./]\s*\d{1,2}\s*日?\s*(\[[^\]]*\]|[(（][^)）]*[)）])?\s*", "", link_text)
        title = link_title or detail["title"]
        # 期間が本文のラベルに無ければ、タイトルの「12月1日(火)～12月7日(月)」を使う
        if not detail["period"]:
            t_range = find_range_text(title)
            if t_range:
                detail["period"] = t_range
                detail["start"], detail["end"] = parse_range(t_range)
        category = (detect_category(title, cats) or detect_category(detail["text"], cats)
                    or src.get("default_category", ""))
        # 対象カテゴリ外（例: ポケカ以外のグッズ抽選）は除外
        if detect_category(title + " " + detail["text"], cats) == "" and src.get("require_category", True):
            res.notes.append(f"カテゴリ判定できず除外: {title}")
            continue
        apply_url = detail["livepocket"][0] if len(detail["livepocket"]) == 1 else ""
        # 掲載日（URLの id=YYYYMMDD か、リンク文字列先頭の日付）。締切が取れない記事の終了判定に使う
        extra = {}
        m = re.search(r"(20\d{2})(\d{2})(\d{2})", href)
        published = None
        if m:
            try:
                from datetime import datetime
                published = datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)), tzinfo=JST)
            except ValueError:
                published = None
        if published is None and link_title != link_text:
            published = parse_one(link_text[: len(link_text) - len(link_title)])
        if published:
            extra["published"] = published.isoformat()
            if detail["end"] is None:
                extra["stale_after"] = (published + timedelta(days=int(src.get("stale_days", 14)))).isoformat()
        res.items.append(Lottery(
            category=category,
            title=shorten(title, 120),
            store=src.get("store", ""),
            area=src.get("area", ""),
            apply_start=detail["start"],
            apply_end=detail["end"],
            apply_period_text=detail["period"],
            result_text=detail["result"],
            purchase_text=detail["purchase"],
            method=src.get("method", "") or ("LivePocket（Web抽選）" if apply_url else ""),
            method_kind=METHOD_WEB,
            apply_url=apply_url,
            source_url=href,
            source_id=src["id"],
            extra=extra,
        ))
    return res
