"""スマホ向け静的HTML（docs/index.html）と data.json を生成。"""
from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path

from .models import Lottery
from .storage import is_ended


def _fmt(dt: datetime | None) -> str:
    if not dt:
        return ""
    wd = "月火水木金土日"[dt.weekday()]
    return dt.strftime(f"%Y/%m/%d({wd}) %H:%M")


def build_rows(lots: list[Lottery], now: datetime) -> list[dict]:
    rows = []
    for l in lots:
        ended = is_ended(l, now)
        rows.append({
            "category": l.category,
            "title": l.title,
            "store": l.store,
            "area": l.area,
            "start": _fmt(l.apply_start),
            "end": _fmt(l.apply_end),
            "end_ts": l.apply_end.timestamp() if l.apply_end else None,
            "period_text": l.apply_period_text,
            "result": l.result_text,
            "purchase": l.purchase_text,
            "method": l.method,
            "kind": l.method_kind,
            "conditions": l.conditions,
            "apply_url": l.apply_url,
            "source_url": l.source_url,
            "first_seen": _fmt(l.first_seen),
            "status": "終了" if ended else "受付中・予定",
            "is_new": bool(l.first_seen and now - l.first_seen <= timedelta(hours=48)),
            "closing": bool(l.apply_end and not ended and l.apply_end - now <= timedelta(hours=24)),
        })
    big = float("inf")
    rows.sort(key=lambda r: (r["status"] == "終了",
                             r["end_ts"] if r["end_ts"] is not None else big,
                             r["title"]))
    return rows


def render(lots: list[Lottery], qr_pending: list[dict], report: list[dict],
           now: datetime, out_dir: str | Path) -> Path:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    rows = build_rows(lots, now)
    payload = {
        "generated_at": _fmt(now),
        "rows": rows,
        "qr_pending": qr_pending,
        "report": report,
    }
    (out / "data.json").write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    data_js = json.dumps(payload, ensure_ascii=False).replace("</", "<\\/")
    html = TEMPLATE.replace("__DATA__", data_js).replace("__GENERATED__", payload["generated_at"])
    path = out / "index.html"
    path.write_text(html, encoding="utf-8")
    return path


TEMPLATE = r"""<!DOCTYPE html>
<html lang="ja">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="robots" content="noindex">
<title>大阪市内 ポケカ・ワンピース 抽選情報</title>
<style>
:root{--bg:#f6f5f2;--card:#fff;--ink:#1d1d1f;--sub:#6b6b70;--line:#e4e2dc;
--poke:#d64545;--op:#2a5db0;--new:#0f8a5f;--close:#c2410c;--web:#374151;--qr:#7c3aed}
*{box-sizing:border-box}
body{margin:0;font-family:-apple-system,BlinkMacSystemFont,"Hiragino Sans","Noto Sans JP",sans-serif;
background:var(--bg);color:var(--ink);font-size:15px;line-height:1.5}
header{position:sticky;top:0;z-index:5;background:var(--bg);padding:12px 14px 8px;border-bottom:1px solid var(--line)}
h1{font-size:17px;margin:0 0 2px}
.upd{color:var(--sub);font-size:12px}
.filters{display:flex;gap:6px;flex-wrap:wrap;margin-top:8px}
.filters select,.filters label{font-size:14px;padding:6px 8px;border:1px solid var(--line);border-radius:8px;background:#fff}
main{padding:10px 12px 40px;max-width:760px;margin:0 auto}
.card{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:12px;margin:10px 0}
.card.ended{opacity:.55}
.badges{display:flex;gap:4px;flex-wrap:wrap;margin-bottom:4px}
.b{font-size:11px;font-weight:700;padding:2px 7px;border-radius:999px;color:#fff;white-space:nowrap}
.b.poke{background:var(--poke)}.b.op{background:var(--op)}.b.cat{background:#555}
.b.new{background:var(--new)}.b.close{background:var(--close)}
.b.web{background:var(--web)}.b.qr{background:var(--qr)}.b.end{background:#999}
.title{font-weight:700;font-size:15.5px;margin:2px 0}
.meta{color:var(--sub);font-size:13px}
dl{display:grid;grid-template-columns:5.5em 1fr;gap:2px 8px;margin:8px 0 0;font-size:13.5px}
dt{color:var(--sub)}dd{margin:0;word-break:break-all}
.deadline{font-weight:700}
dl.key{font-size:14.5px;grid-template-columns:5em 1fr;background:#faf9f6;border-radius:8px;padding:8px 10px}
dl.key dt{font-weight:700;color:var(--ink)}
.na{color:#a0a0a5;font-size:12.5px}
details.more{margin-top:8px;font-size:13px}
details.more summary{color:var(--sub)}
.links{display:flex;gap:8px;margin-top:10px;flex-wrap:wrap}
.links a{font-size:13.5px;text-decoration:none;padding:7px 12px;border-radius:8px;border:1px solid var(--line);color:var(--ink)}
.links a.apply{background:var(--ink);color:#fff;border-color:var(--ink)}
h2{font-size:15px;margin:22px 0 6px}
.empty{color:var(--sub);padding:16px 4px}
details{margin-top:18px}
summary{cursor:pointer;color:var(--sub)}
table{border-collapse:collapse;font-size:12.5px;width:100%}
td,th{border-bottom:1px solid var(--line);padding:5px 4px;text-align:left;vertical-align:top}
.note{font-size:12px;color:var(--sub);margin-top:16px}
</style>
</head>
<body>
<header>
  <h1>大阪市内 ポケカ・ワンピース 抽選情報</h1>
  <div class="upd">最終更新 __GENERATED__（6時間ごとに自動更新）</div>
  <div class="filters">
    <select id="fcat"><option value="">カテゴリ: すべて</option><option>ポケカ</option><option>ワンピース</option></select>
    <select id="farea"><option value="">エリア: すべて</option></select>
    <label><input type="checkbox" id="fended"> 終了も表示</label>
  </div>
</header>
<main>
  <div id="list"></div>
  <h2>要来店（店頭QR）の店舗</h2>
  <div id="qr"></div>
  <details><summary>取得状況（情報源ごと）</summary><div id="report"></div></details>
  <p class="note">このページは情報収集・表示のみです。申込・ログイン・購入は行いません。申込はリンク先でご自身で行ってください。
  取得できなかった項目は空欄です（推測で埋めていません）。必ずリンク先の原文をご確認ください。</p>
</main>
<script>
const DATA = __DATA__;
const $ = s => document.querySelector(s);
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const safeUrl = u => /^https?:\/\//.test(u || "") ? u : "";
const AREA_ORDER = ["天王寺・阿倍野","梅田","心斎橋","日本橋・なんば","東住吉","大阪市内その他","八尾（大阪市外）","堺・鳳（大阪市外）","オンライン","全国・通販"];
const areas = [...new Set(DATA.rows.map(r => r.area).filter(Boolean))]
  .sort((a,b) => { const i = x => { const k = AREA_ORDER.indexOf(x); return k < 0 ? 99 : k; }; return i(a) - i(b); });
for (const a of areas) { const o = document.createElement("option"); o.textContent = a; $("#farea").appendChild(o); }
try { const s = JSON.parse(localStorage.getItem("f") || "{}"); $("#fcat").value = s.c || ""; $("#farea").value = s.a || ""; $("#fended").checked = !!s.e; } catch (e) {}

function catBadge(c){ if(!c) return ""; const cls = c==="ポケカ"?"poke":c==="ワンピース"?"op":"cat"; return `<span class="b ${cls}">${esc(c)}</span>`; }
function row(label, v, cls=""){ return v ? `<dt>${label}</dt><dd class="${cls}">${esc(v)}</dd>` : ""; }
function must(label, v, cls=""){ return `<dt>${label}</dt><dd class="${cls}">${v ? esc(v) : '<span class="na">未掲載（情報源で確認）</span>'}</dd>`; }
function period(r){
  if (r.period_text) return r.period_text;
  if (r.start || r.end) return `${r.start || "?"} 〜 ${r.end || "?"}`;
  return "";
}
function cleanTitle(t){
  // 「○○ on X: "本文"」は「本文」だけにして長さをそろえる
  const m = /^(.+?) on X: "?([\s\S]*)$/.exec(t || "");
  let body = m ? m[2] : (t || ""), via = m ? `Xの投稿（${m[1]}）` : "";
  body = body.replace(/https?:\/\/t\.co\/\S+/g, "").replace(/\s+/g, " ").trim();
  if (body.length > 70) body = body.slice(0, 69) + "…";
  return {body, via};
}
function card(r){
  const ended = r.status === "終了";
  const ct = cleanTitle(r.title);
  const kind = r.kind === "Web申込" ? '<span class="b web">Web申込</span>'
    : r.kind === "要来店（店頭QR）" ? '<span class="b qr">要来店QR</span>' : '<span class="b qr">要来店（店頭）</span>';
  const apply = safeUrl(r.apply_url), src = safeUrl(r.source_url);
  return `<div class="card ${ended?"ended":""}">
    <div class="badges">${catBadge(r.category)}${kind}${r.is_new?'<span class="b new">新着48h</span>':""}${r.closing?'<span class="b close">締切24h以内</span>':""}${ended?'<span class="b end">終了</span>':""}</div>
    <div class="title">${esc(ct.body)}</div>
    <div class="meta">${esc(r.store)}${r.area?" ・ "+esc(r.area):""}${ct.via?" ・ "+esc(ct.via):""}</div>
    <dl class="key">
      ${must("抽選期間", period(r))}
      ${must("結果発表", r.result)}
      ${row("購入期間", r.purchase)}
    </dl>
    <div class="links">
      ${apply ? `<a class="apply" href="${esc(apply)}" target="_blank" rel="noopener">申込ページを開く</a>` : ""}
      ${src ? `<a class="${apply ? "" : "apply"}" href="${esc(src)}" target="_blank" rel="noopener">${apply ? "情報源" : "詳細を見る（申込リンクはこちらで確認）"}</a>` : ""}
    </div>
    <details class="more"><summary>申込方法・条件など</summary><dl>
      ${row("申込方法", r.method)}${row("条件", r.conditions)}${row("初検出", r.first_seen)}
      ${row("申込URL", apply)}${row("情報源URL", src)}
    </dl></details>
  </div>`;
}
function draw(){
  const c = $("#fcat").value, a = $("#farea").value, e = $("#fended").checked;
  try { localStorage.setItem("f", JSON.stringify({c, a, e})); } catch (_) {}
  const rows = DATA.rows.filter(r => (!c || (r.category||"").includes(c)) && (!a || r.area === a) && (e || r.status !== "終了"));
  $("#list").innerHTML = rows.length ? rows.map(card).join("") : '<div class="empty">条件に合う抽選情報はありません。</div>';
  const qr = DATA.qr_pending.filter(q => !a || q.area === a);
  $("#qr").innerHTML = qr.length ? qr.map(q => `<div class="card"><div class="badges"><span class="b qr">要来店（店頭QR）</span></div>
    <div class="title">${esc(q.store)}</div><div class="meta">${esc(q.area)}</div>
    <dl>${row("受付期間", q.period || "")}</dl>
    <div class="meta">申込URLは未検出です。店頭のQRコードから申し込んでください。</div></div>`).join("")
    : '<div class="empty">該当なし</div>';
}
$("#report").innerHTML = "<table><tr><th>情報源</th><th>状態</th><th>件数</th><th>理由</th></tr>" +
  DATA.report.map(s => `<tr><td>${esc(s.name)}</td><td>${esc(s.status)}</td><td>${s.count}</td><td>${esc(s.reason)}</td></tr>`).join("") + "</table>";
["#fcat","#farea","#fended"].forEach(s => $(s).addEventListener("change", draw));
draw();
</script>
</body>
</html>
"""
