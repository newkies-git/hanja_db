"""han_db.json 과 같은 폴더의 han_word_db.json 사이드카.

파일 형식(일반 단어 DB): 최상위 **JSON 배열**. 각 원소는 단어·숙어 한 건이며 **별도 `char` 필드는 없다**.
head 한자는 **`relate` 배열의 첫 요소**로만 표현한다(이체자 등으로 `relate`에 없으면 맨 앞에 head를 붙인다).

구버전: 항목에 `char`가 있거나, 루트가 `{ 글자: […] }`·`[{ char, 단어, 숙어 }]`, `{ entries }` 인 경우 읽을 때 정규화한다.

내부(in-memory)는 `{ 글자: [항목…] }` 로 묶어 attach/detach 한다.
han_db.json에는 `단어`·`숙어` 키를 두지 않는다. 로드 시 사이드카에서만 메모리에 붙였다가 저장 전에 떼어 쓴다.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

from han_db_tools.hanja_txt import cjk_ordered
from han_db_tools.json_io import save_json_doc


def sidecar_path(han_db_path: Path) -> Path:
    return han_db_path.resolve().parent / "han_word_db.json"


def sidecar_exists(han_db_path: Path) -> bool:
    return sidecar_path(han_db_path).is_file()


def strip_vocab_keys_from_han_entries(han_doc: dict[str, Any]) -> None:
    """디스크·메모리에서 han 항목의 단어·숙어 키를 제거한다."""
    for e in han_doc.get("entries", []) or []:
        if isinstance(e, dict):
            e.pop("단어", None)
            e.pop("숙어", None)


def ensure_head_in_relate(head: str, item: dict[str, Any]) -> None:
    """head 한자가 `relate` 맨 앞에 오도록 맞춘다."""
    rel = list(item.get("relate") or [])
    if not rel:
        hj = str(item.get("hanja") or "")
        if hj:
            rel = cjk_ordered(hj)
    if head in rel:
        item["relate"] = [head] + [x for x in rel if x != head]
    else:
        item["relate"] = [head] + rel


def _finalize_word_doc_heads(out: dict[str, list[Any]]) -> None:
    for ch, items in out.items():
        if not isinstance(ch, str) or not ch:
            continue
        if not isinstance(items, list):
            continue
        for it in items:
            if isinstance(it, dict):
                ensure_head_in_relate(ch, it)


def _normalize_sidecar_raw(raw: Any) -> dict[str, list[Any]]:
    """디스크 여러 형식 → 내부 { 글자: [항목…] }."""
    out: dict[str, list[Any]] = {}
    if isinstance(raw, list):
        if not raw:
            return out
        sample = raw[0]
        if isinstance(sample, dict) and sample.get("char") and (
            isinstance(sample.get("단어"), list) or isinstance(sample.get("숙어"), list)
        ):
            for row in raw:
                if not isinstance(row, dict):
                    continue
                ch = row.get("char")
                if not isinstance(ch, str) or not ch:
                    continue
                merged: list[Any] = []
                for key in ("단어", "숙어"):
                    part = row.get(key)
                    if isinstance(part, list):
                        merged.extend(copy.deepcopy(part))
                if merged:
                    out[ch] = merged
            _finalize_word_doc_heads(out)
            return out
        for item in raw:
            if not isinstance(item, dict):
                continue
            ch = item.get("char")
            if not isinstance(ch, str) or not ch:
                rel = item.get("relate")
                if isinstance(rel, list) and rel and isinstance(rel[0], str):
                    ch = rel[0]
            if not isinstance(ch, str) or not ch:
                continue
            body = copy.deepcopy(item)
            body.pop("char", None)
            out.setdefault(ch, []).append(body)
        _finalize_word_doc_heads(out)
        return out
    if isinstance(raw, dict):
        ent = raw.get("entries")
        if isinstance(ent, list):
            return _normalize_sidecar_raw(ent)
        for k, v in raw.items():
            if k in ("version", "description", "entries"):
                continue
            if not isinstance(k, str) or not k:
                continue
            if isinstance(v, list):
                out[k] = copy.deepcopy(v)
        _finalize_word_doc_heads(out)
        return out
    return out


def load_sidecar(word_path: Path) -> dict[str, Any]:
    """내부 표현: 글자 키 → 통합 어휘 배열."""
    raw: Any = json.loads(word_path.read_text(encoding="utf-8"))
    return _normalize_sidecar_raw(raw)


def save_sidecar(word_path: Path, doc: dict[str, Any]) -> None:
    """내부 dict → 디스크: 단일 배열, `char` 없음."""
    flat: list[dict[str, Any]] = []
    for ch, items in doc.items():
        if not isinstance(ch, str) or not ch:
            continue
        if not isinstance(items, list):
            continue
        for it in items:
            if not isinstance(it, dict):
                continue
            body = copy.deepcopy(it)
            body.pop("char", None)
            ensure_head_in_relate(ch, body)
            flat.append(body)
    with word_path.open("w", encoding="utf-8") as f:
        json.dump(flat, f, ensure_ascii=False, indent=2)
        f.write("\n")


def attach_vocab(han_doc: dict[str, Any], word_doc: dict[str, Any]) -> None:
    """han entries에 word_doc 배열을 나누어 단어·숙어로 붙인다."""
    for e in han_doc.get("entries", []) or []:
        if not isinstance(e, dict):
            continue
        ch = e.get("char")
        if not isinstance(ch, str) or not ch:
            continue
        row = word_doc.get(ch)
        if row and isinstance(row, list):
            du: list[Any] = []
            su: list[Any] = []
            for item in row:
                if not isinstance(item, dict):
                    continue
                it = copy.deepcopy(item)
                if "hangul_reading" in it:
                    su.append(it)
                else:
                    du.append(it)
            e["단어"] = du
            e["숙어"] = su
        else:
            e.pop("단어", None)
            e.pop("숙어", None)


def detach_vocab(han_doc: dict[str, Any], word_doc: dict[str, Any]) -> None:
    """han의 단어·숙어를 순서대로 이어 붙여 word_doc에 쓴다."""
    for e in han_doc.get("entries", []) or []:
        if not isinstance(e, dict):
            continue
        ch = e.get("char")
        if not isinstance(ch, str) or not ch:
            continue
        merged = copy.deepcopy(e.get("단어") or []) + copy.deepcopy(e.get("숙어") or [])
        for it in merged:
            if isinstance(it, dict):
                ensure_head_in_relate(ch, it)
        word_doc[ch] = merged
        e.pop("단어", None)
        e.pop("숙어", None)


def load_han_for_vocab_edit(han_path: Path) -> tuple[dict[str, Any], dict[str, Any] | None, Path]:
    """han_db 로드 후 사이드카가 있으면 attach. 반환: (han_doc, word_doc|None, word_path)."""
    han_doc = json.loads(han_path.read_text(encoding="utf-8"))
    strip_vocab_keys_from_han_entries(han_doc)
    wp = sidecar_path(han_path)
    if not wp.is_file():
        return han_doc, None, wp
    word_doc = load_sidecar(wp)
    attach_vocab(han_doc, word_doc)
    return han_doc, word_doc, wp


def save_han_after_vocab_edit(han_path: Path, han_doc: dict[str, Any], word_doc: dict[str, Any] | None, wp: Path) -> None:
    if word_doc is not None:
        detach_vocab(han_doc, word_doc)
        save_sidecar(wp, word_doc)
    strip_vocab_keys_from_han_entries(han_doc)
    save_json_doc(han_path, han_doc)


def ensure_word_row(word_doc: dict[str, Any], char: str) -> list[Any]:
    """글자 키의 통합 어휘 배열. 없으면 빈 리스트."""
    cur = word_doc.get(char)
    if not isinstance(cur, list):
        word_doc[char] = []
    return word_doc[char]
