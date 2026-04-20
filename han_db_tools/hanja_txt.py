"""CJK 추출·`data.txt`에서 한자 글자 목록."""

from __future__ import annotations

import re
import unicodedata
from pathlib import Path

# 확장 B~F(20000–2EBEF)·G(30000–323AF)까지. U+2CEAF 이후 누락 방지.
_CJK = re.compile(
    r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff"
    r"\U00020000-\U0002EBEF\U00030000-\U000323AF]"
)


def cjk_ordered(hanja: str) -> list[str]:
    """한자어 표기에서 CJK 글자만 순서대로 (relate 용)."""
    return _CJK.findall(unicodedata.normalize("NFKC", hanja or ""))


def _normalize_cjk_token(s: str) -> str:
    t = (s or "").strip()
    return unicodedata.normalize("NFKC", t) if t else t


def iter_chars_data_txt(path: Path) -> list[str]:
    """data.txt: 빈 줄·'한자' 헤더 제외, 줄에서 첫 CJK 한 자씩(중복 제거 순서 유지)."""
    out: list[str] = []
    seen: set[str] = set()
    text = path.read_text(encoding="utf-8")
    for raw in text.splitlines():
        s = raw.strip()
        if not s or s == "한자":
            continue
        m = _CJK.search(_normalize_cjk_token(s))
        if not m:
            continue
        ch = m.group(0)
        if ch not in seen:
            seen.add(ch)
            out.append(ch)
    return out
