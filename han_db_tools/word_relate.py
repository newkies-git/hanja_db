"""단어·숙어 레코드의 relate(한자 표기에서 CJK 글자 순서)."""

from __future__ import annotations

from typing import Any

from han_db_tools.hanja_txt import cjk_ordered


def _reorder_relate_head(record: dict[str, Any], head_char: str | None) -> None:
    if not head_char:
        return
    rel = list(record.get("relate") or [])
    if head_char in rel:
        record["relate"] = [head_char] + [x for x in rel if x != head_char]
    else:
        record["relate"] = [head_char] + rel


def sync_relate(
    record: dict[str, Any],
    *,
    hanja_field: str = "hanja",
    force: bool = False,
    head_char: str | None = None,
) -> bool:
    """`hanja`에서 `relate`를 맞춘다. `head_char`가 있으면 맨 앞 글자를 head로 맞춘다."""
    hj = str(record.get(hanja_field) or "").strip()
    if not hj:
        return False
    want = cjk_ordered(hj)
    prev = record.get("relate")
    update_body = force or prev != want
    if update_body:
        record["relate"] = want
    if head_char:
        _reorder_relate_head(record, head_char)
    if not update_body and not head_char:
        return False
    return True
