"""大阪市内 ポケカ／ワンピースカード 抽選情報の収集 → 保存 → HTML生成。

使い方:
  python main.py                 # 収集して docs/index.html を更新
  python main.py --render-only   # 収集せず、保存済みデータからHTMLだけ作り直す
  python main.py --only livepocket,pokemoncenter_online   # 一部の情報源だけ実行

申込・ログイン・購入は一切行いません（情報収集と表示のみ）。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from lottery.collectors import html_links, livepocket, manual, page_watch, qr_search, web_search, x_account
from lottery.collectors.base import SourceResult
from lottery.config import load_config
from lottery.http import PoliteFetcher
from lottery.render import render
from lottery.search import make_search_from_env
from lottery.storage import Store, is_ended
from lottery.textutil import now_jst

ROOT = Path(__file__).resolve().parent


def run_source(src: dict, fetcher: PoliteFetcher, settings: dict, searcher,
               query_budget: list[int] | None = None) -> SourceResult:
    t = src["type"]
    name = src.get("name", src["id"])
    if not src.get("enabled", True):
        return SourceResult(src["id"], name, status="disabled", reason="sources.yaml で無効化")
    if t == "excluded":
        return SourceResult(src["id"], name, status="excluded", reason=src.get("reason", ""))
    try:
        if t == "livepocket":
            return livepocket.collect(src, fetcher, settings)
        if t == "html_links":
            return html_links.collect(src, fetcher, settings)
        if t == "qr_search":
            return qr_search.collect(src, fetcher, settings, searcher)
        if t == "page_watch":
            return page_watch.collect(src, fetcher, settings)
        if t == "x_account":
            return x_account.collect(src, settings, ROOT)
        if t == "manual":
            return manual.collect(src, ROOT)
        if t == "web_search":
            return web_search.collect(src, fetcher, settings, searcher,
                                      query_budget if query_budget is not None else [99])
        return SourceResult(src["id"], name, status="error", reason=f"未知の type: {t}")
    except Exception as e:  # 1つの情報源の失敗で全体を止めない
        return SourceResult(src["id"], name, status="error", reason=f"{type(e).__name__}: {e}")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--config", default=str(ROOT / "sources.yaml"))
    ap.add_argument("--db", default=str(ROOT / "data" / "lotteries.db"))
    ap.add_argument("--out", default=str(ROOT / "docs"))
    ap.add_argument("--only", default="", help="カンマ区切りの source id")
    ap.add_argument("--render-only", action="store_true")
    args = ap.parse_args(argv)

    cfg = load_config(args.config)
    settings = cfg["settings"]
    now = now_jst()
    store = Store(args.db)
    results: list[SourceResult] = []

    if not args.render_only:
        fetcher = PoliteFetcher(settings["user_agent"], settings["min_interval_sec"], settings["timeout_sec"])
        searcher = make_search_from_env(settings["min_interval_sec"])
        only = {s.strip() for s in args.only.split(",") if s.strip()}
        # 1回の実行で使う検索APIの上限（6時間ごと×1日4回×30日 ≒ 月の使用回数に効く）
        query_budget = [int(settings.get("search_max_queries_per_run", 6))]
        # 検索APIの上限があるので、web_search の情報源は実行ごとに順番を回す（全部に順番が来る）
        sources = list(cfg["sources"])
        ws = [s for s in sources if s["type"] == "web_search"]
        if ws:
            k = (now.toordinal() * 4 + now.hour // 6) % len(ws)
            ws = ws[k:] + ws[:k]
            sources = [s for s in sources if s["type"] != "web_search"] + ws
        for src in sources:
            if only and src["id"] not in only:
                continue
            print(f"[{src['id']}] 取得中…", flush=True)
            r = run_source(src, fetcher, settings, searcher, query_budget)
            new = sum(store.upsert(it, now) for it in r.items)
            store.commit()
            r.notes.insert(0, f"新規 {new} 件")
            results.append(r)
            print(f"[{src['id']}] {r.status} 取得 {len(r.items)} 件（新規 {new}） {r.reason}", flush=True)
        print(f"HTTPリクエスト数: {fetcher.request_count}")

    # Web検索由来のデータは、今の絞り込み条件（ノイズ語）に合わなくなったものを消す
    ws = {s["id"]: s for s in cfg["sources"] if s["type"] == "web_search"}
    noise = settings.get("search_noise_words", web_search.DEFAULT_NOISE_WORDS)

    def _stale_ws(l):
        src = ws.get(l.source_id)
        if not src:
            return False
        must = src.get("must_contain_any", [])
        wrong_store = must and not any(m in l.title or m in l.source_url for m in must)
        return web_search.is_noise(l.title, noise) or bool(wrong_store)
    removed = store.prune(_stale_ws)
    if removed:
        print(f"絞り込み条件に合わないWeb検索データを {removed} 件削除")
    lots = store.all()
    qr_pending = [p for r in results for p in r.qr_pending]
    # 申込URLつきの抽選が受付中・予定にある店舗は「要来店（店頭QR）」欄から外す
    live_stores = {l.store for l in lots if l.apply_url and not is_ended(l, now)}
    qr_pending = [p for p in qr_pending if p["store"] not in live_stores]
    report = [r.summary() for r in results]
    report_path = Path(args.out) / "report.json"
    if args.only and not args.render_only and report_path.exists():
        prev = json.loads(report_path.read_text(encoding="utf-8"))
        ran = {r.source_id for r in results}
        report = [s for s in prev.get("sources", []) if s["id"] not in ran] + report
        qr_pending = [p for p in prev.get("qr_pending", []) if p.get("source_id") not in ran] + qr_pending
    if args.render_only and report_path.exists():
        prev = json.loads(report_path.read_text(encoding="utf-8"))
        report, qr_pending = prev.get("sources", []), prev.get("qr_pending", [])
    path = render(lots, qr_pending, report, now, args.out)
    active = [l for l in lots if not is_ended(l, now)]
    if not args.render_only:
        report_path.write_text(json.dumps({"generated_at": now.isoformat(), "sources": report,
                                           "qr_pending": qr_pending}, ensure_ascii=False, indent=1),
                               encoding="utf-8")
    store.close()

    print("\n==== 結果 ====")
    print(f"保存件数 合計 {len(lots)} 件（受付中・予定 {len(active)} 件／終了 {len(lots) - len(active)} 件）")
    for s in report:
        line = f"- {s['name']}: {s['status']} / {s['count']} 件"
        if s["reason"]:
            line += f" / 理由: {s['reason']}"
        print(line)
    print(f"HTML: {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
