"""日付・ラベル抽出などのテキスト処理。推測では埋めない方針。"""
from __future__ import annotations

import re
import unicodedata
from datetime import datetime, timedelta, timezone

from bs4 import BeautifulSoup

# 日本はサマータイムがないので固定の +9時間で十分（Windowsでタイムゾーンデータが無くても動く）
JST = timezone(timedelta(hours=9), "JST")

_DATE_RE = re.compile(
    r"(?:(?P<y>20\d{2})\s*[年/.\-]\s*)?"
    r"(?P<m>\d{1,2})\s*[月/.\-]\s*(?P<d>\d{1,2})\s*日?"
    r"\s*(?:[(（](?P<w>[月火水木金土日])[^)）]{0,3}[)）])?"
    r"\s*(?:(?P<H>\d{1,2})\s*[:時]\s*(?P<M>\d{2})?\s*分?)?"
)
_RANGE_SPLIT = re.compile(r"\s*[~〜～]\s*")


def nfkc(s: str) -> str:
    return unicodedata.normalize("NFKC", s or "")


def now_jst() -> datetime:
    return datetime.now(JST)


def _mk(y, m, d, H, M, end: bool) -> datetime | None:
    try:
        if H is None:
            # 時刻なし: 開始は0:00、締切はその日の23:59（日付自体は書かれている値のみ使用）
            H, M = (23, 59) if end else (0, 0)
        H = int(H)
        M = int(M or 0)
        if H == 24:
            H, M = 23, 59
        return datetime(int(y), int(m), int(d), H, M, tzinfo=JST)
    except (ValueError, TypeError):
        return None


def parse_one(text: str, end: bool = False, year_hint: int | None = None) -> datetime | None:
    """1つの日時を解析。年が書かれていない場合は year_hint（同じ欄に書かれた年）だけを使う。"""
    t = nfkc(text)
    mt = _DATE_RE.search(t)
    if not mt:
        return None
    y = mt.group("y") or year_hint
    if not y:
        y = year_from_weekday(mt.group("m"), mt.group("d"), mt.group("w"))
    if not y:
        return None
    return _mk(y, mt.group("m"), mt.group("d"), mt.group("H"), mt.group("M"), end)


def year_from_weekday(m, d, w, base: datetime | None = None) -> int | None:
    """年が書かれていない日付は、書かれた曜日と一致する年（今年の前後1年）が1つだけのときに限りその年にする。
    曜日が無い・一致する年が無い／複数ある場合は空のまま（推測しない）。"""
    if not w:
        return None
    base = base or now_jst()
    hits = []
    for y in (base.year - 1, base.year, base.year + 1):
        try:
            if "月火水木金土日"[datetime(y, int(m), int(d)).weekday()] == w:
                hits.append(y)
        except ValueError:
            pass
    return hits[0] if len(hits) == 1 else None


def parse_range(text: str) -> tuple[datetime | None, datetime | None]:
    """「2026年11月16日(月) 15:15 〜2026年11月23日(月) 23:59」形式を (開始, 終了) に。

    - 終了側に年がなければ開始側の年を使う（同じ欄の情報のみ）。
    - 終了が開始より前になる場合は、年跨ぎ（12月→1月）のときだけ翌年とし、
      それ以外は表記ミスの可能性があるので終了を空にする（推測しない）。
    """
    t = nfkc(text)
    parts = _RANGE_SPLIT.split(t, maxsplit=1)
    if len(parts) == 1:
        # 「〜11月23日まで」のような締切のみの表記
        if re.search(r"まで|締切|迄", t):
            return None, parse_one(t, end=True)
        return parse_one(t), None
    start = parse_one(parts[0])
    hint = start.year if start else None
    end_dt = parse_one(parts[1], end=True, year_hint=hint)
    if start and end_dt and end_dt < start:
        end_has_year = bool(re.match(r"\s*20\d{2}", parts[1]))
        if not end_has_year and start.month == 12 and end_dt.month <= 2:
            end_dt = end_dt.replace(year=end_dt.year + 1)
        else:
            end_dt = None
    return start, end_dt


def page_lines(html: str) -> list[str]:
    soup = BeautifulSoup(html, "lxml")
    for tag in soup(["script", "style", "noscript", "header", "footer", "nav"]):
        tag.decompose()
    text = soup.get_text("\n")
    lines = [re.sub(r"[ \t　]+", " ", nfkc(x)).strip() for x in text.splitlines()]
    return [x for x in lines if x]


def label_value(lines: list[str], labels: list[str], max_follow: int = 2) -> str:
    """「ラベル：値」または「ラベル」の次行の値を返す。見つからなければ空。"""
    for label in labels:
        lab = nfkc(label)
        for i, line in enumerate(lines):
            stripped = line.strip("【】[]■●◆・ ")
            if stripped.startswith(lab):
                after = stripped[len(lab):]
                # 「応募期間を過ぎての…」のような文中の語はラベルとみなさない
                if after and not re.match(r"[\s:：\]】)）0-9]", after):
                    continue
                rest = after.lstrip(":：]】)） ").strip()
                if rest:
                    return rest
                follow = [l for l in lines[i + 1:i + 1 + max_follow] if l]
                if follow:
                    return " ".join(follow[:1])
    return ""


def detect_category(text: str, categories: dict[str, list[str]]) -> str:
    t = nfkc(text).lower()
    hits = [cat for cat, kws in categories.items() if any(nfkc(k).lower() in t for k in kws)]
    return hits[0] if len(hits) == 1 else ("／".join(hits) if hits else "")


def detect_area(text: str, areas: list[dict], other: str) -> str:
    t = nfkc(text)
    for a in areas:
        if any(nfkc(k) in t for k in a.get("keywords", [])):
            return a["name"]
    return other


_TAG = re.compile(r"<[^>]+>")


def strip_tags(s: str) -> str:
    return _TAG.sub("", s or "")


_RANGE_IN_TEXT = re.compile(
    r"((?:20\d{2}\s*[年/.]\s*)?\d{1,2}\s*[月/]\s*\d{1,2}\s*日?\s*(?:[(（][^)）]{1,4}[)）])?\s*(?:\d{1,2}\s*[:時]\s*(?:\d{2})?\s*分?)?"
    r"\s*[~〜～]\s*"
    r"(?:20\d{2}\s*[年/.]\s*)?\d{1,2}\s*[月/]\s*\d{1,2}\s*日?\s*(?:[(（][^)）]{1,4}[)）])?\s*(?:\d{1,2}\s*[:時]\s*(?:\d{2})?\s*分?)?)")


def find_range_text(text: str) -> str:
    """本文中の「12月1日(火)～12月7日(月)」のような期間表記を原文のまま取り出す。"""
    m = _RANGE_IN_TEXT.search(nfkc(text))
    return m.group(1).strip() if m else ""


def shorten(s: str, n: int = 200) -> str:
    s = re.sub(r"\s+", " ", s or "").strip()
    return s if len(s) <= n else s[: n - 1] + "…"
