import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
FIX = Path(__file__).parent / "fixtures"


def fx(name: str) -> str:
    return (FIX / name).read_text(encoding="utf-8")


class FakeResp:
    def __init__(self, url, status, text):
        self.url, self.status_code, self.text = url, status, text
        self.encoding = "utf-8"
        self.headers = {}
        self.apparent_encoding = "utf-8"


class FakeSession:
    """URL→(status, body) の辞書で応答する偽セッション。呼ばれたURLを記録する。"""

    def __init__(self, routes: dict):
        self.routes = routes
        self.headers = {}
        self.calls = []

    def get(self, url, timeout=None, allow_redirects=True, **kw):
        self.calls.append(url)
        for key, val in self.routes.items():
            if url == key or (key.endswith("*") and url.startswith(key[:-1])):
                status, body = val if isinstance(val, tuple) else (200, val)
                return FakeResp(url, status, body)
        return FakeResp(url, 404, "not found")


@pytest.fixture
def settings():
    from lottery.config import load_config
    return load_config(ROOT / "sources.yaml")["settings"]
