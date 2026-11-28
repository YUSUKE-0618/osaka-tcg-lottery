"""Web検索プロバイダ（公式APIのみ。検索エンジンのHTMLをスクレイピングしない）。

環境変数でどれか1つを設定します:
  - BRAVE_API_KEY                         … Brave Search API
  - GOOGLE_CSE_KEY と GOOGLE_CSE_CX       … Google Programmable Search (Custom Search JSON API)
どれも無い場合、検索は行わず「検索API未設定」と報告します。
"""
from __future__ import annotations

import os
import time
from dataclasses import dataclass

import requests


@dataclass
class SearchHit:
    url: str
    title: str
    snippet: str


class SearchUnavailable(Exception):
    pass


class BaseSearch:
    name = "base"

    def __init__(self, min_interval_sec: float = 1.0, timeout: float = 20):
        self.min_interval = max(1.0, min_interval_sec)
        self.timeout = timeout
        self._last = 0.0

    def _throttle(self):
        wait = self.min_interval - (time.monotonic() - self._last)
        if wait > 0:
            time.sleep(wait)
        self._last = time.monotonic()

    def search(self, query: str, freshness: str = "pw") -> list[SearchHit]:
        raise NotImplementedError


class BraveSearch(BaseSearch):
    name = "Brave Search API"
    URL = "https://api.search.brave.com/res/v1/web/search"

    def __init__(self, key: str, **kw):
        super().__init__(**kw)
        self.key = key

    def search(self, query: str, freshness: str = "pw") -> list[SearchHit]:
        self._throttle()
        params = {"q": query, "count": 20, "country": "JP", "search_lang": "jp"}
        if freshness:
            params["freshness"] = freshness
        r = requests.get(self.URL, params=params,
                         headers={"X-Subscription-Token": self.key, "Accept": "application/json"},
                         timeout=self.timeout)
        r.raise_for_status()
        data = r.json()
        out = []
        for it in (data.get("web") or {}).get("results", []):
            snip = " ".join([it.get("description", "")] + list(it.get("extra_snippets") or []))
            out.append(SearchHit(it.get("url", ""), it.get("title", ""), snip))
        return out


class GoogleCSE(BaseSearch):
    name = "Google Custom Search JSON API"
    URL = "https://www.googleapis.com/customsearch/v1"

    def __init__(self, key: str, cx: str, **kw):
        super().__init__(**kw)
        self.key, self.cx = key, cx

    def search(self, query: str, freshness: str = "pw") -> list[SearchHit]:
        self._throttle()
        params = {"key": self.key, "cx": self.cx, "q": query, "num": 10, "lr": "lang_ja"}
        if freshness:
            params["dateRestrict"] = {"pd": "d1", "pw": "w1", "pm": "m1"}.get(freshness, "w1")
        r = requests.get(self.URL, params=params,
                         timeout=self.timeout)
        r.raise_for_status()
        return [SearchHit(it.get("link", ""), it.get("title", ""), it.get("snippet", ""))
                for it in r.json().get("items", [])]


def make_search_from_env(min_interval_sec: float = 1.0) -> BaseSearch | None:
    if os.environ.get("BRAVE_API_KEY"):
        return BraveSearch(os.environ["BRAVE_API_KEY"], min_interval_sec=min_interval_sec)
    if os.environ.get("GOOGLE_CSE_KEY") and os.environ.get("GOOGLE_CSE_CX"):
        return GoogleCSE(os.environ["GOOGLE_CSE_KEY"], os.environ["GOOGLE_CSE_CX"],
                         min_interval_sec=min_interval_sec)
    return None
