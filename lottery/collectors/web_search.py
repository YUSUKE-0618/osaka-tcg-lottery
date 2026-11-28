"""Web検索API（Brave など）の検索結果から抽選情報を拾う。

- 量販店・チェーン（ヨドバシ、イオン、イトーヨーカドー／アリオ、ビックカメラ など）
- X などで公開された LivePocket の抽選URL
を、検索結果の「タイトル・URL・抜粋」だけから登録します。

推測で埋めない方針:
- 日付は抜粋に年まで書かれているときだけ使います（それ以外は空欄。原文は「条件」欄に抜粋として残す）
- 店舗名は設定（sources.yaml）の store か、抜粋に書かれた既知の店舗名だけ。わからなければ「店舗未確認」
- 検索結果のリンク先（X など）は開きません。LivePocket のURLも、GitHub上からはボット確認で開けないため開きません
"""
from __future__ import annotations

import re
from datetime import timedelta

from ..http import PoliteFetcher
from ..models import METHOD_STORE, METHOD_WEB, Lottery
from ..search import BaseSearch
from ..textutil import (detect_area, detect_category, find_range_text, nfkc,
                        now_jst, parse_range, shorten, strip_tags)
from .base import SourceResult
from .qr_search import extract_livepocket_urls

_RESULT_HINT = re.compile(r"(?:当選発表|結果発表|抽選結果発表|当落発表|当選連絡)(?:日|予定日?)?[はがを:：\s]*(\d[^。🔗📅\n]{1,40})")
# 抜粋中の申込ページURL（t.co・X自身・途中で切れたものは使わない）
_URL = re.compile(r"(?:https?://)?(?:[\w-]+\.)+(?:com|jp|net|shop|store)(?:/[\w\-./?=&%#]*)?")
_SKIP_HOSTS = ("t.co", "x.com", "twitter.com")


def find_apply_url(text: str) -> str:
    for m in _URL.finditer(text):
        u = m.group(0)
        end = m.end()
        if u.endswith(".") or text[end:end + 1] in ("…", "."):
            continue  # 「...」「…」で途中で切れている
        host = re.sub(r"^https?://", "", u).split("/")[0]
        if any(host == h or host.endswith("." + h) for h in _SKIP_HOSTS) or "/" not in u.split("//")[-1]:
            continue
        return u if u.startswith("http") else "https://" + u
    return ""


_PERIOD_HINT = re.compile(r"(?:抽選受付期間|応募受付期間|抽選申し?込み?期間|応募期間|受付期間|抽選期間|申込期間)"
                          r"[はがを:：\s]*(\d[^。]{4,60})")


# まとめ記事・解説記事・結果報告など「今申し込める抽選の告知」ではないものを外す語（タイトルに含まれたら除外）
DEFAULT_NOISE_WORDS = [
    "まとめ", "解説", "方法", "とは", "徹底", "攻略", "当選率", "倍率", "相場", "在庫", "再販",
    "結果", "当落", "アンケート", "確認", "いつ", "買う", "比較", "ランキング", "おすすめ", "オリパ",
    "一覧", "最新情報", "入荷", "予約・", "速報まとめ", "新カード公開", "カード公開", "お届けは", "Issue #", "[候補]",
]


def is_noise(title: str, words: list[str] | None = None) -> bool:
    t = nfkc(title)
    # Xの「表示名 on X: "本文"」は、表示名（「再販予約通知」など）を判定に使わない
    if " on X:" in t:
        t = t.split(" on X:", 1)[1]
    return any(nfkc(w) in t for w in (words if words is not None else DEFAULT_NOISE_WORDS))


_CUT = re.compile(r"[\U0001F000-\U0001FAFF\u2600-\u27BF\u2B00-\u2BFF]|購入期間|販売期間|受取期間|当選発表|結果発表|抽選結果|https?://|・")


def cut_field(s: str) -> str:
    """「12月1日(火)14:00~12月7日(月)16:59 🎯抽選結果発表日…」の後ろの別項目を切り落とす。"""
    m = _CUT.search(s or "")
    return (s[: m.start()] if m else s or "").strip(" 、,。")


def title_body(title: str) -> str:
    t = nfkc(title)
    return t.split(" on X:", 1)[1] if " on X:" in t else t


def pick_queries(queries: list[str], per_run: int, slot: int) -> list[str]:
    """クエリが多い場合は実行ごとに順番に回す（検索APIの使用回数を抑える）。"""
    if per_run <= 0 or len(queries) <= per_run:
        return list(queries)
    start = (slot * per_run) % len(queries)
    return [queries[(start + i) % len(queries)] for i in range(per_run)]


def collect(src: dict, fetcher: PoliteFetcher, settings: dict,
            searcher: BaseSearch | None, query_budget: list[int]) -> SourceResult:
    res = SourceResult(src["id"], src.get("name", src["id"]))
    if searcher is None:
        res.status = "skipped"
        res.reason = "検索API未設定（BRAVE_API_KEY または GOOGLE_CSE_KEY/GOOGLE_CSE_CX）"
        return res

    now = now_jst()
    slot = (now.toordinal() * 4 + now.hour // 6)
    queries = pick_queries(src.get("queries", []), int(src.get("queries_per_run", 2)), slot)
    cats = settings.get("categories", {})
    must_any = [nfkc(x) for x in src.get("must_contain_any", [])]
    need_lp = bool(src.get("require_livepocket_url", False))
    need_osaka = bool(src.get("require_osaka_word", False))
    osaka_words = ([nfkc(k) for a in settings.get("areas", []) for k in a.get("keywords", [])] + ["大阪市"]
                   + [nfkc(w) for w in src.get("extra_osaka_words", [])])
    # 抜粋中の語 → 店舗名（情報源ごとの設定＋全体共通の設定）
    known_stores = {**settings.get("known_stores", {}), **src.get("known_stores", {})}
    seen: set[str] = set()

    for q in queries:
        if query_budget[0] <= 0:
            res.notes.append("今回の検索回数の上限に達したため残りは次回")
            break
        query_budget[0] -= 1
        try:
            hits = searcher.search(q, src.get("freshness", "pw"))
        except Exception as e:
            res.notes.append(f"検索失敗「{q}」: {type(e).__name__}: {str(e)[:120]}")
            continue
        res.notes.append(f"検索「{q}」: {len(hits)} 件")
        if src.get("debug"):
            for h in hits[:8]:
                res.notes.append(f"  hit: {h.url} | {strip_tags(h.title)[:50]} | {strip_tags(h.snippet)[:120]}")
        noise = settings.get("search_noise_words", DEFAULT_NOISE_WORDS)
        for h in hits:
            h.snippet = strip_tags(h.snippet)
            h.title = strip_tags(h.title)
            # Xの表示名（「抽選 再販予約通知」など）は判定に使わない
            text = nfkc(f"{title_body(h.title)} {h.snippet}")
            if "抽選" not in text:
                continue
            if is_noise(h.title, noise):
                continue
            category = detect_category(text, cats)
            if not category:
                continue
            # 店舗名はタイトルかURLにあるものだけ（抜粋に他店と並んで出てくるだけの記事を除く）
            if must_any and not any(m in nfkc(h.title) or m in nfkc(h.url) for m in must_any):
                continue
            # 抽選の告知と関係ないサイト（開発用サイト・動画など）は除外
            if any(d in h.url for d in settings.get("search_exclude_domains",
                                                    ["github.com", "youtube.com", "gitlab.com"])):
                continue
            url_any = src.get("url_must_contain_any", [])
            if url_any and not any(u in h.url for u in url_any):
                continue
            lp_urls = extract_livepocket_urls(h.url + " " + h.snippet)
            if need_lp and not lp_urls:
                continue
            if need_osaka and not any(w in text for w in osaka_words):
                continue
            key = lp_urls[0] if lp_urls else h.url
            if key in seen:
                continue
            seen.add(key)

            store = src.get("store", "")
            if not store:
                # タイトル→抜粋の順に、最初に出てくる店舗名を使う
                store = ""
                for part in (nfkc(h.title), nfkc(h.snippet)):
                    body = part.split(" on X:", 1)[1] if " on X:" in part else part
                    pos = [(body.find(nfkc(w)), -len(w), name) for w, name in known_stores.items() if nfkc(w) in body]
                    if pos:
                        store = min(pos)[2]
                        break
                store = store or "店舗未確認（リンク先で確認）"
            area = src.get("area", "") or (
                detect_area(text, settings.get("areas", []), "") if need_osaka else "")
            start = end = None
            period_raw = ""
            m = _PERIOD_HINT.search(text)
            period_raw = m.group(1).strip() if m else find_range_text(text)
            period_raw = cut_field(re.sub(r"\s*まで.*$", "", period_raw))
            if period_raw:
                start, end = parse_range(period_raw)  # 年・曜日で確定できなければ空のまま
            rm = _RESULT_HINT.search(text)
            result_raw = cut_field(rm.group(1)) if rm else ""
            page_url = find_apply_url(nfkc(h.snippet))
            kind = METHOD_WEB if (lp_urls or src.get("method_kind") != "store") else METHOD_STORE
            title = shorten(nfkc(h.title), 120)
            if src.get("title_prefix") and (not src.get("title_prefix_url")
                                            or src["title_prefix_url"] in h.url):
                # ページ名が汎用的な場合（例: Joshin web「c chusen」）は抜粋の商品名からタイトルを作る
                prods = re.findall(r"[・•]\s*([^・•※]{4,60}?)(?=\s*[・•※]|$)", nfkc(h.snippet))
                body = "／".join(p.strip() for p in prods[:3]) or shorten(nfkc(h.snippet), 60)
                title = shorten(f"{src['title_prefix']}{body}", 140)
            res.items.append(Lottery(
                category=category,
                title=title,
                store=store,
                area=area,
                apply_start=start,
                apply_end=end,
                apply_period_text=period_raw,
                method=src.get("method", "") or ("LivePocket（Web抽選）" if lp_urls else ""),
                method_kind=kind,
                conditions="検索結果の抜粋: " + shorten(nfkc(h.snippet), 160),
                result_text=result_raw,
                apply_url=lp_urls[0] if lp_urls else (page_url or src.get("apply_url", "")),
                source_url=h.url,
                source_id=src["id"],
                extra={"stale_after": (now + timedelta(days=int(src.get("stale_days", 7)))).isoformat()}
                if end is None else {},
            ))
    return res
