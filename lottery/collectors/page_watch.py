"""中身が入れ替わる1ページの抽選案内（例: Joshin web の抽選販売ページ）を読む。

ページ内の見出し（h2）ごとに対象商品・期間・当選発表を取り出して1件として登録します。
「受付は終了」と書かれていれば終了扱い。書かれていない項目は空欄（推測しない）。
"""
from __future__ import annotations

import re

from bs4 import BeautifulSoup

from ..http import FetchBlocked, FetchError, PoliteFetcher
from ..models import METHOD_WEB, Lottery
from ..textutil import detect_category, find_range_text, nfkc, parse_range, shorten
from .base import SourceResult

_ENDED = re.compile(r"受付(?:は|を)?終了|応募受付は終了|販売(?:は|を)?終了")
_PERIOD_LABEL = re.compile(r"(?:応募期間|応募受付期間|受付期間|抽選期間)\s*[:：]?\s*(\S[^。\n]{4,60})")


def parse_page(html: str, settings: dict) -> list[dict]:
    soup = BeautifulSoup(html, "lxml")
    for t in soup(["script", "style", "noscript", "header", "footer", "nav"]):
        t.decompose()
    cats = settings.get("categories", {})
    out = []
    for h2 in soup.find_all("h2"):
        heading = nfkc(h2.get_text(" ", strip=True))
        if not detect_category(heading, cats):
            continue
        # 次の h2 までを1つの区切りとして読む
        parts, items = [], []
        for sib in h2.find_all_next():
            if sib.name == "h2":
                break
            if sib.name == "li":
                t = nfkc(sib.get_text(" ", strip=True))
                if t and not t.startswith("※") and len(t) < 80:
                    items.append(t)
            if sib.name in ("p", "li", "dd", "td", "div", "h3", "span") and not sib.find(["p", "li", "div"]):
                parts.append(nfkc(sib.get_text(" ", strip=True)))
        text = "\n".join(p for p in parts if p)
        m = _PERIOD_LABEL.search(text)
        period = m.group(1).strip() if m else ""
        if not period:
            near = re.search(r"([^\n]{0,40}(?:応募|受付)[^\n]{0,60})", text)
            period = find_range_text(near.group(1)) if near else ""
        result = ""
        rm = re.search(r"当選発表[^\n]*\n?([^\n]*(?:以降|発表|ご案内)[^\n]*)", text)
        if rm:
            result = rm.group(1).strip() if rm.group(1).strip() else ""
        ended_m = _ENDED.search(text)
        out.append({
            "heading": heading,
            "items": items[:10],
            "period": period,
            "result": shorten(result, 120),
            "ended_text": ended_m.group(0) if ended_m else "",
            "ended_line": next((l for l in text.splitlines() if _ENDED.search(l)), ""),
        })
    return out


def collect(src: dict, fetcher: PoliteFetcher, settings: dict) -> SourceResult:
    res = SourceResult(src["id"], src.get("name", src["id"]))
    try:
        p = fetcher.get(src["url"])
    except FetchBlocked as e:
        res.status, res.reason = "blocked", str(e)
        return res
    except FetchError as e:
        res.status, res.reason = "error", f"取得失敗: {e}"
        return res
    sections = parse_page(p.text, settings)
    res.notes.append(f"対象カテゴリの区切り {len(sections)} 件")
    cats = settings.get("categories", {})
    for s in sections:
        products = "／".join(s["items"][:5])
        title = f"{s['heading']}：{products}" if products else s["heading"]
        start, end = parse_range(s["period"]) if s["period"] else (None, None)
        res.items.append(Lottery(
            category=detect_category(s["heading"], cats),
            title=shorten(title, 140),
            store=src.get("store", ""),
            area=src.get("area", ""),
            apply_start=start,
            apply_end=end,
            apply_period_text=s["period"],
            result_text=s["result"],
            method=src.get("method", ""),
            method_kind=METHOD_WEB,
            conditions=shorten(s["ended_line"], 120),
            apply_url="",
            source_url=p.final_url,
            source_id=src["id"],
            status_text="受付終了" if s["ended_text"] else "",
        ))
    return res
