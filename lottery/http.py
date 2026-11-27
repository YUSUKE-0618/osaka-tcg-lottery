"""礼儀正しい取得クライアント。

- robots.txt を必ず確認し、禁止されていれば取得しない
- 全サイト共通で min_interval_sec（既定1秒）より短い間隔ではアクセスしない
- ログインページへの転送・CAPTCHA/チャレンジページを検出したら中身を使わない
- フォーム送信やPOSTは一切しない（GETのみ）
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass
from urllib.parse import urlparse
from urllib.robotparser import RobotFileParser

import requests


class FetchBlocked(Exception):
    """robots.txt・ログイン・CAPTCHA などの理由で取得しなかった／使えない。"""


class FetchError(Exception):
    """ネットワークやHTTPエラー。"""


@dataclass
class Page:
    url: str
    final_url: str
    status: int
    text: str


_LOGIN_PATH = re.compile(r"/(login|signin|sign_in|sso|auth)(/|\?|$)", re.I)
_CAPTCHA_MARKERS = (
    "g-recaptcha", "h-captcha", "cf-chl", "challenge-platform",
    "cf-turnstile", "captcha-delivery", "px-captcha",
)


class PoliteFetcher:
    def __init__(self, user_agent: str, min_interval_sec: float = 1.0,
                 timeout_sec: float = 20, session: requests.Session | None = None):
        self.user_agent = user_agent
        self.min_interval = max(1.0, float(min_interval_sec))
        self.timeout = timeout_sec
        self.session = session or requests.Session()
        self.session.headers.update({
            "User-Agent": user_agent,
            "Accept-Language": "ja,en;q=0.5",
        })
        self._last_request = 0.0
        self._robots: dict[str, RobotFileParser | str] = {}
        self.request_count = 0

    # --- 共通: 1秒に1回まで ---
    def _throttle(self) -> None:
        wait = self.min_interval - (time.monotonic() - self._last_request)
        if wait > 0:
            time.sleep(wait)
        self._last_request = time.monotonic()

    def _raw_get(self, url: str, **kw) -> requests.Response:
        self._throttle()
        self.request_count += 1
        try:
            return self.session.get(url, timeout=self.timeout, allow_redirects=True, **kw)
        except requests.RequestException as e:
            raise FetchError(short_error(e)) from e

    # --- robots.txt ---
    def _robots_for(self, url: str) -> RobotFileParser | str:
        p = urlparse(url)
        base = f"{p.scheme}://{p.netloc}"
        if base in self._robots:
            return self._robots[base]
        rp = RobotFileParser()
        try:
            r = self._raw_get(base + "/robots.txt")
        except FetchError as e:
            # 確認できない場合は安全側（取得しない）。接続エラーとして報告する
            self._robots[base] = f"ERR:接続できません（robots.txt を確認できないため取得せず）: {e}"
            return self._robots[base]
        if r.status_code in (401, 403):
            self._robots[base] = f"robots.txt が HTTP {r.status_code}（アクセス拒否）のため取得を見送り"
        elif 400 <= r.status_code < 500:
            rp.parse([])  # robots.txt なし → 制限なし
            self._robots[base] = rp
        elif r.status_code >= 500:
            self._robots[base] = f"robots.txt が HTTP {r.status_code} のため取得を見送り"
        else:
            rp.parse(r.text.splitlines())
            self._robots[base] = rp
        return self._robots[base]

    def allowed(self, url: str) -> tuple[bool, str]:
        rp = self._robots_for(url)
        if isinstance(rp, str):
            if rp.startswith("ERR:"):
                raise FetchError(rp[4:])
            return False, rp
        if not rp.can_fetch(self.user_agent, url):
            return False, "robots.txt で禁止されているパス"
        return True, ""

    # --- 取得本体 ---
    def get(self, url: str, params: dict | None = None) -> Page:
        req_url = requests.Request("GET", url, params=params).prepare().url
        ok, reason = self.allowed(req_url)
        if not ok:
            raise FetchBlocked(reason)
        r = self._raw_get(req_url)
        final = r.url
        if final != req_url:
            ok, reason = self.allowed(final)
            if not ok:
                raise FetchBlocked(f"転送先が {reason}")
        if r.headers.get("x-amzn-waf-action") or (r.status_code == 202 and not r.text.strip()):
            raise FetchBlocked("ボット確認（WAFチャレンジ）が返されたため取得しない（CAPTCHA相当で対象外）")
        if _LOGIN_PATH.search(urlparse(final).path):
            raise FetchBlocked("ログインページに転送された（ログイン必須ページは対象外）")
        if r.status_code >= 400:
            raise FetchError(f"HTTP {r.status_code}")
        if not r.encoding or r.encoding.lower() == "iso-8859-1":
            r.encoding = r.apparent_encoding
        text = r.text
        if detect_captcha(text):
            raise FetchBlocked("CAPTCHA／ボット確認ページを検出（対象外）")
        return Page(url=req_url, final_url=final, status=r.status_code, text=text)


def detect_captcha(html: str) -> bool:
    head = html[:200_000].lower()
    title = re.search(r"<title[^>]*>(.*?)</title>", head, re.S)
    t = title.group(1) if title else ""
    if any(w in t for w in ("captcha", "just a moment", "attention required", "access denied")):
        return True
    # 本文が極端に短く、チャレンジ系マーカーがある場合のみCAPTCHAとみなす
    # （通常ページに reCAPTCHA スクリプトが同梱されているだけのケースを誤検出しないため）
    body_text = re.sub(r"<[^>]+>", " ", re.sub(r"<script.*?</script>", " ", head, flags=re.S))
    short = len(re.sub(r"\s+", "", body_text)) < 1500
    return short and any(m in head for m in _CAPTCHA_MARKERS)


def short_error(e: Exception) -> str:
    msg = str(e)
    m = re.search(r"(\d{3} Forbidden[^)'\"]*|Name or service not known|timed out|Connection refused|"
                  r"Connection reset|certificate verify failed)", msg)
    return f"{type(e).__name__}: {m.group(1) if m else msg[:160]}"
