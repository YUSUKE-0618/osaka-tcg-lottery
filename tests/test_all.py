from datetime import datetime, timedelta

import pytest

from conftest import FakeSession, fx
from lottery.collectors import html_links, livepocket, qr_search
from lottery.http import FetchBlocked, PoliteFetcher
from lottery.models import METHOD_WEB, Lottery
from lottery.search import BaseSearch, SearchHit
from lottery.storage import Store, is_ended
from lottery.textutil import JST, parse_range

ROBOTS_OK = (200, "User-agent: *\nDisallow:\n")


def fetcher_with(routes):
    s = FakeSession(routes)
    f = PoliteFetcher("TestBot/1.0", min_interval_sec=1.0, session=s)
    f.min_interval = 0  # テストでは待たない（本番は1秒未満にできない）
    return f, s


# ---------- 日付 ----------
def test_parse_range_full():
    s, e = parse_range("2026年11月16日(月) 15:15 〜2026年11月23日(月) 23:59")
    assert s == datetime(2026, 11, 16, 15, 15, tzinfo=JST)
    assert e == datetime(2026, 11, 23, 23, 59, tzinfo=JST)


def test_parse_range_end_without_year_uses_same_field_year():
    s, e = parse_range("2026年12月28日(月) 10:00 〜 1月3日(日) 22:00")
    assert e == datetime(2027, 1, 3, 22, 0, tzinfo=JST)


def test_parse_range_typo_year_is_not_guessed():
    # 終了の年が開始より前（サイト側の表記ミス）→ 終了は空にする
    s, e = parse_range("2026/12/5(土)13:00～2025/12/6(日)18:59")
    assert s is not None and e is None


def test_parse_no_year_stays_empty():
    # 曜日も年も無い → 空のまま
    assert parse_range("11/27 13:00～11/29 18:59") == (None, None)


def test_year_confirmed_by_weekday():
    from lottery.textutil import year_from_weekday
    s, e = parse_range("11月26日(木) 11時〜11月29日(日) 23時59分")
    assert s.year == 2026 and e == datetime(2026, 11, 29, 23, 59, tzinfo=JST)
    assert year_from_weekday(11, 26, "月") is None  # 曜日が合う年が無い → 空


def test_japanese_time_format():
    s, e = parse_range("2026年11月16日(月)告知開始後～2026年11月23日(月)23時59分まで")
    assert e == datetime(2026, 11, 23, 23, 59, tzinfo=JST)


# ---------- robots / ログイン ----------
def test_robots_disallow_blocks_fetch():
    f, s = fetcher_with({"https://ex.jp/robots.txt": (200, "User-agent: *\nDisallow: /shop/\n")})
    with pytest.raises(FetchBlocked):
        f.get("https://ex.jp/shop/osaka/")
    assert s.calls == ["https://ex.jp/robots.txt"]  # 本体には一度もアクセスしていない


def test_login_redirect_blocked():
    class Redirect(FakeSession):
        def get(self, url, **kw):
            r = super().get(url, **kw)
            if "secret" in url:
                r.url = "https://ex.jp/login?next=/secret"
                r.status_code = 200
            return r
    s = Redirect({"https://ex.jp/robots.txt": ROBOTS_OK})
    f = PoliteFetcher("TestBot/1.0", session=s)
    f.min_interval = 0
    with pytest.raises(FetchBlocked, match="ログイン"):
        f.get("https://ex.jp/secret")


def test_min_interval_cannot_go_below_one_second():
    assert PoliteFetcher("x", min_interval_sec=0.1).min_interval == 1.0


# ---------- LivePocket ----------
def lp_routes():
    return {
        "https://livepocket.jp/robots.txt": (200, "User-agent: *\n"),
        "https://livepocket.jp/event/search*": fx("lp_search.html"),
        "https://livepocket.jp/e/aaa11": fx("lp_event_aaa11.html"),
        "https://livepocket.jp/e/bbb22": fx("lp_event_bbb22.html"),
        "https://livepocket.jp/e/eee55": fx("lp_event_eee55.html"),
    }


def test_livepocket_search_parse():
    cards = livepocket.parse_search(fx("lp_search.html"))
    by = {c["url"].rsplit("/", 1)[1]: c for c in cards}
    assert set(by) == {"aaa11", "bbb22", "ccc33", "ddd44", "eee55"}
    assert by["ddd44"]["pref"] == "東京都"
    assert by["ccc33"]["status"] == "販売終了"


def test_livepocket_collect_osaka_city_only(settings):
    f, s = fetcher_with(lp_routes())
    src = {"id": "livepocket", "type": "livepocket", "keywords": ["ポケモンカード"],
           "max_pages_per_keyword": 2, "skip_status": ["販売終了", "中止"]}
    res = livepocket.collect(src, f, settings)
    titles = {i.title: i for i in res.items}
    # 高槻市（大阪市外）・東京・販売終了は入らない
    assert len(res.items) == 2
    a = titles["MEGA 拡張パック 『ハドウシーカー』抽選販売受付"]
    assert a.category == "ポケカ"
    assert a.area == "日本橋・なんば"
    assert a.apply_end == datetime(2026, 12, 1, 23, 59, tzinfo=JST)
    assert a.result_text.startswith("2026年12月2日")
    assert a.apply_url == "https://livepocket.jp/e/aaa11"
    assert "会員登録" in a.conditions
    op = [i for i in res.items if i.category == "ワンピース"][0]
    assert op.area == "梅田"
    assert "https://livepocket.jp/e/ccc33" not in s.calls  # 販売終了は詳細を読まない
    assert "https://livepocket.jp/e/ddd44" not in s.calls  # 大阪府以外も読まない


# ---------- 公式 ----------
def test_html_links_pco(settings):
    f, _ = fetcher_with({
        "https://www.pokemoncenter-online.com/robots.txt": ROBOTS_OK,
        "https://www.pokemoncenter-online.com/": fx("pco_top.html"),
        "https://www.pokemoncenter-online.com/news/?id=20261127": fx("pco_news_20261127.html"),
        "https://www.pokemoncenter-online.com/news/?id=20261030": fx("pco_news_20261030.html"),
    })
    src = {"id": "pco", "url": "https://www.pokemoncenter-online.com/", "store": "ポケモンセンターオンライン",
           "area": "オンライン", "link_must_contain": ["抽選"], "link_href_pattern": "/news/\\?id=",
           "default_category": "ポケカ", "follow_detail": True}
    res = html_links.collect(src, f, settings)
    assert len(res.items) == 2  # 仮想待合室のお知らせ・ランディングページは除外
    by = {i.source_url.rsplit("=", 1)[1]: i for i in res.items}
    old = by["20261030"]
    assert old.apply_end == datetime(2026, 11, 4, 16, 59, tzinfo=JST)
    assert old.purchase_text.startswith("2026年11月11日")
    new = by["20261127"]
    # 本文の期間は画像だが、タイトルの「12月1日（火）～12月7日（月）」は曜日で年が確定するので使う
    assert new.apply_period_text.startswith("12月1日")
    assert new.apply_end == datetime(2026, 12, 7, 23, 59, tzinfo=JST)


# ---------- 店頭QR ----------
class FakeSearch(BaseSearch):
    def __init__(self, hits):
        super().__init__()
        self.min_interval = 0
        self.hits = hits

    def search(self, q, freshness="pw"):
        return self.hits


def qr_src():
    return {"id": "furu1", "store": "古本市場 東住吉店", "area": "東住吉",
            "match": ["古本市場", "東住吉"], "queries": ["q1"], "manual_period": "12/1〜12/3（店頭掲示）"}


def test_qr_search_registers_only_matching_store(settings):
    f, _ = fetcher_with({
        "https://livepocket.jp/robots.txt": (200, "User-agent: *\n"),
        "https://livepocket.jp/e/qr001": fx("lp_event_qr.html"),
        "https://livepocket.jp/e/qr999": fx("lp_event_other_store.html"),
    })
    hits = [SearchHit("https://x.com/furu1_xxx/status/1", "古本市場東住吉店", "抽選はこちら https://livepocket.jp/e/qr001"),
            SearchHit("https://livepocket.jp/e/qr999", "古本市場 長吉長原店", "")]
    res = qr_search.collect(qr_src(), f, settings, FakeSearch(hits))
    assert len(res.items) == 1
    it = res.items[0]
    assert it.store == "古本市場 東住吉店" and it.apply_url == "https://livepocket.jp/e/qr001"
    assert it.source_url == "https://x.com/furu1_xxx/status/1"
    assert it.method_kind == METHOD_WEB
    assert it.apply_end == datetime(2026, 11, 30, 22, 0, tzinfo=JST)
    assert not res.qr_pending
    assert any("別店舗" in n for n in res.notes)


def test_qr_search_without_api_shows_store_visit(settings):
    f, _ = fetcher_with({})
    res = qr_search.collect(qr_src(), f, settings, None)
    assert res.status == "skipped" and not res.items  # キーワードも検索APIも無い場合
    assert res.qr_pending == [{"store": "古本市場 東住吉店", "area": "東住吉",
                               "period": "12/1〜12/3（店頭掲示）", "source_id": "furu1"}]


# ---------- 保存 ----------
def test_store_dedup_and_first_seen(tmp_path):
    st = Store(tmp_path / "t.db")
    t0 = datetime(2026, 11, 27, 10, 0, tzinfo=JST)
    lot = Lottery(title="A", store="S", apply_end=t0 + timedelta(days=1), apply_url="https://livepocket.jp/e/1")
    assert st.upsert(lot, t0) is True
    lot2 = Lottery(title="A", store="S", apply_end=t0 + timedelta(days=1),
                   apply_url="https://livepocket.jp/e/1", result_text="12/2")
    assert st.upsert(lot2, t0 + timedelta(hours=6)) is False
    rows = st.all()
    assert len(rows) == 1
    assert rows[0].first_seen == t0
    assert rows[0].result_text == "12/2"  # 最新の取得内容に置き換わる
    assert is_ended(rows[0], t0 + timedelta(days=2))
    assert not is_ended(rows[0], t0)


# ---------- 全体（オフライン） ----------
def test_end_to_end_offline(tmp_path, monkeypatch):
    import main as app
    routes = lp_routes()
    routes.update({
        "https://www.pokemoncenter-online.com/robots.txt": ROBOTS_OK,
        "https://www.pokemoncenter-online.com/": fx("pco_top.html"),
        "https://www.pokemoncenter-online.com/news/?id=20261127": fx("pco_news_20261127.html"),
        "https://www.pokemoncenter-online.com/news/?id=20261030": fx("pco_news_20261030.html"),
        "https://www.pokemon.co.jp/robots.txt": (200, "User-agent: *\nDisallow: /shop/\n"),
        "https://www.onepiece-cardgame.com/robots.txt": ROBOTS_OK,
        "https://www.onepiece-cardgame.com/news/": "<html><body><a href='/news/a.html'>禁止・制限カード</a></body></html>",
    })
    sess = FakeSession(routes)
    orig = app.PoliteFetcher

    def patched(*a, **k):
        f = orig(*a, session=sess, **k)
        f.min_interval = 0
        return f
    monkeypatch.setattr(app, "PoliteFetcher", patched)
    monkeypatch.delenv("BRAVE_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_CSE_KEY", raising=False)
    out = tmp_path / "docs"
    assert app.main(["--db", str(tmp_path / "l.db"), "--out", str(out)]) == 0
    html = (out / "index.html").read_text(encoding="utf-8")
    assert "ハドウシーカー" in html and "古本市場 東住吉店" in html
    import json
    rep = {s["id"]: s for s in json.loads((out / "report.json").read_text(encoding="utf-8"))["sources"]}
    assert rep["pokemoncenter_osaka"]["status"] == "excluded"
    assert rep["livepocket"]["count"] == 2
    assert rep["furu1_higashisumiyoshi"]["status"] == "ok"
    assert rep["furu1_higashisumiyoshi"]["count"] == 0


def test_livepocket_title_skips_logo_h1(settings):
    html = "<html><head><title>ポケモンカード抽選のチケット情報｜LivePocket（ライブポケット）</title></head><body><h1>LivePocket</h1><main><div>会場</div><div>店 (大阪府)</div><div>大阪市北区梅田1-1</div></main></body></html>"
    ev = livepocket.parse_event(html, "https://livepocket.jp/e/x", settings)
    assert ev["title"] == "ポケモンカード抽選"


def test_connection_error_is_error_not_blocked():
    import requests
    from lottery.http import FetchError

    class Down(FakeSession):
        def get(self, url, **kw):
            raise requests.ConnectionError("Name or service not known")
    f = PoliteFetcher("T", session=Down({}))
    f.min_interval = 0
    with pytest.raises(FetchError):
        f.get("https://down.example/")


def test_qr_livepocket_internal_search(settings):
    search_html = """<html><body>
    <a href="/e/qr001"><p>販売中</p><h3>【古本市場東住吉店】ポケモンカード 抽選</h3><p>2026年11月28日(土)</p><p>古本市場 東住吉店 (大阪府)</p></a>
    <a href="/e/qr777"><p>販売中</p><h3>【古本市場市川鬼高店】ワンピースカードゲーム</h3><p>2026年12月1日(火)</p><p>古本市場市川鬼高店 (千葉県)</p></a>
    </body></html>"""
    f, s = fetcher_with({
        "https://livepocket.jp/robots.txt": (200, ""),
        "https://livepocket.jp/event/search*": search_html,
        "https://livepocket.jp/e/qr001": fx("lp_event_qr.html"),
    })
    src = dict(qr_src(), livepocket_keywords=["古本市場 東住吉"], queries=[])
    res = qr_search.collect(src, f, settings, None)
    assert [i.apply_url for i in res.items] == ["https://livepocket.jp/e/qr001"]
    assert "https://livepocket.jp/e/qr777" not in s.calls


def test_label_not_matched_inside_sentence():
    from lottery.textutil import label_value
    lines = ["応募期間を過ぎての応募はお受けできません。", "応募期間", "2026年12月1日(火)10:00～2026年12月7日(月)23:59"]
    assert label_value(lines, ["応募期間"]).startswith("2026年12月1日")
    assert label_value(["応募期間を過ぎての応募は不可"], ["応募期間"]) == ""


def test_waf_challenge_is_blocked():
    f, _ = fetcher_with({"https://livepocket.jp/robots.txt": (200, ""),
                         "https://livepocket.jp/event/search*": (202, "")})
    with pytest.raises(FetchBlocked, match="WAF"):
        f.get("https://livepocket.jp/event/search")


def test_pco_old_news_without_deadline_becomes_ended(settings):
    f, _ = fetcher_with({
        "https://www.pokemoncenter-online.com/robots.txt": ROBOTS_OK,
        "https://www.pokemoncenter-online.com/": fx("pco_top.html"),
        "https://www.pokemoncenter-online.com/news/?id=20261127": fx("pco_news_20261127.html"),
        "https://www.pokemoncenter-online.com/news/?id=20261030": "<html><body><h1>x</h1></body></html>",
    })
    src = {"id": "pco", "url": "https://www.pokemoncenter-online.com/", "link_href_pattern": "/news/\\?id=",
           "default_category": "ポケカ", "stale_days": 14}
    res = html_links.collect(src, f, settings)
    by = {i.source_url.rsplit("=", 1)[1]: i for i in res.items}
    now = datetime(2026, 11, 28, 0, 0, tzinfo=JST)
    assert is_ended(by["20261030"], now)        # 10/30掲載・締切不明 → 14日超で終了
    assert not is_ended(by["20261127"], now)    # 11/27掲載 → まだ表示


# ---------- Web検索（量販店・XのLivePocket） ----------
from lottery.collectors import web_search
from lottery.models import METHOD_STORE


def test_web_search_x_livepocket_osaka_only(settings):
    hits = [
        SearchHit("https://x.com/shop/status/1", "古本市場 東住吉店 on X",
                  "ポケモンカード ハドウシーカー 抽選受付中！ 東住吉 https://livepocket.jp/e/abc12"),
        SearchHit("https://x.com/shop/status/2", "古本市場 市川店 on X",
                  "ポケモンカード 抽選 千葉 https://livepocket.jp/e/zzz99"),
        SearchHit("https://example.com/a", "梅田 ポケモンカード 抽選", "livepocket なしの記事"),
    ]
    src = {"id": "x_lp", "queries": ["q"], "queries_per_run": 1, "require_livepocket_url": True,
           "require_osaka_word": True, "known_stores": {"古本市場 東住吉": "古本市場 東住吉店"}}
    res = web_search.collect(src, None, settings, FakeSearch(hits), [6])
    assert [i.apply_url for i in res.items] == ["https://livepocket.jp/e/abc12"]
    it = res.items[0]
    assert it.store == "古本市場 東住吉店" and it.area == "東住吉"
    assert it.source_url == "https://x.com/shop/status/1"
    assert it.apply_end is None  # 抜粋に年月日の期間が無い → 空欄


def test_web_search_chain_store_and_no_year_dates(settings):
    hits = [SearchHit("https://news.example/bic", "ビックカメラなんば店でポケモンカード抽選",
                      "ビックカメラなんば店で抽選。応募期間は12月1日~12月3日まで、店頭レジにて"),
            SearchHit("https://news.example/other", "ビックカメラ AKIBA ポケモンカード 抽選", "AKIBA店のみ")]
    src = {"id": "bic", "store": "ビックカメラ なんば店", "area": "日本橋・なんば", "method_kind": "store",
           "queries": ["q"], "must_contain_any": ["なんば店", "ビックカメラなんば"]}
    res = web_search.collect(src, None, settings, FakeSearch(hits), [6])
    assert len(res.items) == 1
    it = res.items[0]
    assert it.method_kind == METHOD_STORE
    assert it.apply_end is None and "12月1日" in it.apply_period_text


def test_web_search_budget_and_rotation(settings):
    qs = ["a", "b", "c", "d"]
    assert web_search.pick_queries(qs, 2, 0) == ["a", "b"]
    assert web_search.pick_queries(qs, 2, 1) == ["c", "d"]
    budget = [1]
    class Count(FakeSearch):
        n = 0
        def search(self, q, freshness="pw"):
            Count.n += 1
            return []
    web_search.collect({"id": "x", "queries": qs, "queries_per_run": 4}, None, settings, Count([]), budget)
    assert Count.n == 1 and budget == [0]


def test_web_search_without_key_is_skipped(settings):
    res = web_search.collect({"id": "x", "queries": ["q"]}, None, settings, None, [6])
    assert res.status == "skipped"


def test_stale_deadline_not_extended(tmp_path):
    st = Store(tmp_path / "s.db")
    t0 = datetime(2026, 11, 28, 0, 0, tzinfo=JST)
    a = Lottery(title="A", store="S", source_url="u", extra={"stale_after": (t0 + timedelta(days=7)).isoformat()})
    st.upsert(a, t0)
    b = Lottery(title="A", store="S", source_url="u", extra={"stale_after": (t0 + timedelta(days=14)).isoformat()})
    st.upsert(b, t0 + timedelta(days=7))
    assert st.all()[0].extra["stale_after"] == (t0 + timedelta(days=7)).isoformat()


def test_web_search_drops_summary_articles(settings):
    hits = [SearchHit("https://nyuka-now.com/a", "【11月26日更新】ポケモンカード 30th BOXの抽選予約・先着販売・在庫あり",
                      "ヨドバシ イオン ポケモンカード 抽選"),
            SearchHit("https://torecamap.co.jp/b", "【ポケカ】イオンの抽選方法や当選率を解説", "イオン ポケモンカード 抽選"),
            SearchHit("https://x.com/p/status/1", "ポケモンカード抽選予約速報 on X: 【ポケカ抽選情報】 イオンスタイルオンラインにて",
                      "イオンスタイルオンラインにてポケモンカード 抽選販売 受付開始")]
    src = {"id": "aeon", "store": "イオンスタイルオンライン", "queries": ["q"], "must_contain_any": ["イオン"]}
    res = web_search.collect(src, None, settings, FakeSearch(hits), [6])
    assert [i.source_url for i in res.items] == ["https://x.com/p/status/1"]


def test_web_search_extracts_period_result_url(settings):
    hits = [SearchHit("https://x.com/p/status/9", "ポケモンカード抽選予約速報 on X: イオンスタイルオンラインにて抽選",
                      "【ポケカ抽選情報】 イオンスタイルオンラインにてポケモンカード 抽選販売 📅<strong>応募期間 11月26日(木) 11時〜11月29日(日) 23時59分まで</strong> "
                      "当選発表 12月3日(木)予定 🔗応募ページ aeonretail.com/Pokemon/lottery ")]
    src = {"id": "aeon", "store": "イオンスタイルオンライン", "queries": ["q"], "must_contain_any": ["イオン"]}
    it = web_search.collect(src, None, settings, FakeSearch(hits), [6]).items[0]
    assert it.apply_period_text.startswith("11月26日(木) 11時")
    assert it.apply_end == datetime(2026, 11, 29, 23, 59, tzinfo=JST)
    assert it.result_text.startswith("12月3日(木)")
    assert it.apply_url == "https://aeonretail.com/Pokemon/lottery"


def test_truncated_url_not_used():
    assert web_search.find_apply_url("応募ページ aeonretail.com/Page/k-entry_0...... ") == ""
    assert web_search.find_apply_url("応募ページ aeonretail.com/Page/entry ") == "https://aeonretail.com/Page/entry"


def test_row_replaced_when_deadline_found(tmp_path):
    st = Store(tmp_path / "d.db")
    t0 = datetime(2026, 11, 27, tzinfo=JST)
    st.upsert(Lottery(title="T", store="S", source_url="https://x/1"), t0)
    st.upsert(Lottery(title="T", store="S", source_url="https://x/1", apply_end=t0 + timedelta(days=3)),
              t0 + timedelta(hours=6))
    rows = st.all()
    assert len(rows) == 1 and rows[0].apply_end and rows[0].first_seen == t0


def test_manual_entries(tmp_path):
    from lottery.collectors import manual
    (tmp_path / "manual.yaml").write_text("""entries:
  - category: ワンピース
    title: "抽選A"
    store: "古本市場 東住吉店"
    period: "2026年11月28日(土) 09:30 〜 2026年11月29日(日) 23:59"
    apply_url: "https://livepocket.jp/e/07lnd"
  - title: "店舗なし"
""", encoding="utf-8")
    res = manual.collect({"id": "manual"}, tmp_path)
    assert len(res.items) == 1 and res.items[0].apply_end == datetime(2026, 11, 29, 23, 59, tzinfo=JST)
    assert any("必須" in n for n in res.notes)


# ---------- X API ----------
POST = """🏯近畿地方 | 大阪府2件
《古本市場　東住吉店（大阪府）- 1件》
・ワンピースカード抽選販売（ブースターパック　神の支配）
https://t.co/AAA - 11/29(日)23:59〆

《ふるいちイオンモール茨木店（大阪府）- 1件》
・ワンピースカード抽選販売
https://t.co/BBB - 11/29(日)21:00〆

《古本市場 市川鬼高店（千葉県）- 1件》
・ポケモンカード抽選
https://t.co/CCC - 11/30(月)23:59〆"""


def test_x_parse_post():
    from lottery.collectors.x_account import parse_post, expand_urls
    text = expand_urls(POST, {"urls": [{"url": "https://t.co/AAA", "expanded_url": "https://livepocket.jp/e/07lnd"},
                                       {"url": "https://t.co/BBB", "expanded_url": "https://livepocket.jp/e/a5-yn"}]})
    got = parse_post(text)
    assert got[0] == {"store": "古本市場 東住吉店", "pref": "大阪府",
                      "title": "ワンピースカード抽選販売(ブースターパック 神の支配)",
                      "url": "https://livepocket.jp/e/07lnd", "deadline_text": "11/29(日)23:59"}
    assert got[1]["url"] == "https://livepocket.jp/e/a5-yn" and got[2]["pref"] == "千葉県"


def test_x_collect_osaka_city_only(settings, tmp_path, monkeypatch):
    from lottery.collectors import x_account
    monkeypatch.setenv("X_BEARER_TOKEN", "dummy")

    class R:
        def __init__(self, j): self._j = j
        def raise_for_status(self): pass
        def json(self): return self._j

    class S:
        calls = []
        def get(self, url, headers=None, params=None, timeout=None):
            S.calls.append((url, params))
            if "/users/by/username/" in url:
                return R({"data": {"id": "42"}})
            return R({"data": [{"id": "900", "text": POST, "entities": {"urls": [
                {"url": "https://t.co/AAA", "expanded_url": "https://livepocket.jp/e/07lnd"},
                {"url": "https://t.co/BBB", "expanded_url": "https://livepocket.jp/e/a5-yn"}]}}],
                "meta": {"newest_id": "900"}})
    src = {"id": "x", "accounts": ["OnchainOutlaw"], "allow_stores": []}
    res = x_account.collect(src, settings, tmp_path, session=S())
    assert [(i.store, i.apply_url, i.area, i.category) for i in res.items] == [
        ("古本市場 東住吉店", "https://livepocket.jp/e/07lnd", "東住吉", "ワンピース")]
    it = res.items[0]
    assert it.apply_end == datetime(2026, 11, 29, 23, 59, tzinfo=JST)
    assert it.source_url == "https://x.com/OnchainOutlaw/status/900"
    assert any("茨木" in n for n in res.notes)
    # 2回目は since_id つきで新しい投稿だけ
    x_account.collect(src, settings, tmp_path, session=S())
    assert S.calls[-1][1]["since_id"] == "900"
    assert sum("/users/by/username/" in c[0] for c in S.calls) == 1


def test_x_without_token_skips(settings, tmp_path, monkeypatch):
    from lottery.collectors import x_account
    monkeypatch.delenv("X_BEARER_TOKEN", raising=False)
    assert x_account.collect({"id": "x", "accounts": ["a"]}, settings, tmp_path).status == "skipped"


def test_x_info_account_store_from_text(settings):
    hits = [SearchHit("https://x.com/onepiecenyuka/status/1",
                      "ワンピースカードゲーム速報 - 抽選 再販予約通知 on X: \"楽天ブックスで「神の支配」抽選受付が告知\"",
                      "楽天ブックスで「ONE PIECEカードゲーム 神の支配」抽選受付が告知されました 📅受付期間 2026/11/13(金) 10:00 〜 2026/11/18(水) 23:59"),
            SearchHit("https://x.com/someoneelse/status/2", "別アカウント ワンピースカード 抽選", "楽天ブックス 抽選")]
    src = {"id": "x_op", "area": "全国・通販", "queries": ["q"], "url_must_contain_any": ["x.com/onepiecenyuka/"]}
    res = web_search.collect(src, None, settings, FakeSearch(hits), [6])
    assert len(res.items) == 1
    it = res.items[0]
    assert it.store == "楽天ブックス" and it.category == "ワンピース" and it.area == "全国・通販"
    assert it.apply_end == datetime(2026, 11, 18, 23, 59, tzinfo=JST)


def test_cut_field_and_display_name():
    assert web_search.cut_field("12月1日(火)14:00~12月7日(月)16:59 🎯抽選結果発表日 ・30th") == "12月1日(火)14:00~12月7日(月)16:59"
    assert web_search.cut_field("12月4日(金) 18時 🛒購入期間 12月4日") == "12月4日(金) 18時"
    assert "抽選" not in web_search.title_body('ワンピースカードゲーム速報 - 抽選 再販予約通知 on X: "【新カード公開】"')


JOSHIN = """<html><body><header>menu</header><h1>抽選販売について</h1>
<h2>ポケモンカードゲーム</h2>
<ul><li>MEGA 拡張パック 『ハドウシーカー』</li><li>スタートデッキ100『バトルコレクション』</li><li>※写真と実際の商品は異なる場合があります</li></ul>
<p>11/17(火) からの抽選販売の応募受付は終了いたしました。</p>
<h3>当選発表・ご購入について</h3>
<p>ハドウシーカーは11/27(金)午後以降・12/4(金)午後以降、順次メールにてご案内させていただきます。</p>
<h2>抽選販売の注意事項</h2><p>注意</p></body></html>"""


def test_page_watch_joshin(settings):
    from lottery.collectors import page_watch
    f, _ = fetcher_with({"https://joshinweb.jp/robots.txt": (200, "User-agent: *\nDisallow: /cgi-bin/\n"),
                         "https://joshinweb.jp/toy/c_chusen.html": JOSHIN})
    res = page_watch.collect({"id": "j", "url": "https://joshinweb.jp/toy/c_chusen.html", "store": "Joshin webショップ"},
                             f, settings)
    assert len(res.items) == 1
    it = res.items[0]
    assert it.category == "ポケカ" and "ハドウシーカー" in it.title and "※" not in it.title
    assert it.status_text == "受付終了"
    assert it.result_text.startswith("ハドウシーカーは11/27(金)午後以降")
    assert is_ended(it, datetime(2026, 11, 28, tzinfo=JST))


def test_joshin_title_from_snippet(settings):
    hits = [SearchHit("https://joshinweb.jp/toy/c_chusen.html", "c chusen",
                      "抽選販売について ポケモンカードゲーム こちらは下記商品の抽選販売となります。 ・ポケモンカードゲーム MEGA 拡張パック『ストームエメラルダ』 ・ポケモンカードゲーム スターターセットex『イーブイex』 ※スターターセットのご応募はいずれか一つ")]
    src = {"id": "jw", "store": "Joshin webショップ", "queries": ["q"],
           "url_must_contain_any": ["joshinweb.jp/toy/c_chusen"], "title_prefix": "Joshin web 抽選販売："}
    it = web_search.collect(src, None, settings, FakeSearch(hits), [6]).items[0]
    assert it.title.startswith("Joshin web 抽選販売：ポケモンカードゲーム MEGA 拡張パック『ストームエメラルダ』")
    assert it.category == "ポケカ"


def test_start_only_announcement_ends_after_5_days():
    t0 = datetime(2026, 11, 17, 13, 0, tzinfo=JST)
    lot = Lottery(title="Joshin", store="J", apply_start=t0)
    assert not is_ended(lot, t0 + timedelta(days=3))
    assert is_ended(lot, t0 + timedelta(days=6))
