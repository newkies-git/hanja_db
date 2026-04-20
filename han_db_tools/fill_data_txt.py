"""data.txt에 나온 한자가 han_db에 없으면 스텁으로 추가하고, biaukaiTC JSON 맵으로 빈 필드만 채운다.

기존 항목은 **덮어쓰지 않는다**. `의미`·`부수` 등이 이미 채워져 있으면 유지하고, `NA`/0/빈 배열·빈 문자열일 때만 맵 값을 반영한다.

biaukaiTC: `--biaukai-map` JSON은 글자(키) → 부분 필드 객체.
예: {"價": {"의미": "…", "획수": 15, "부수": "…", "동의어": [], "반의어": [], "유의어": []}}

동의어·반의어·유의어 항목 형식은 기존 han_db와 동일한 객체 배열을 권장한다.
"""

from __future__ import annotations

import argparse
import copy
import json
import sys
from pathlib import Path
from typing import Any

from han_db_tools.hanja_txt import iter_chars_data_txt
from han_db_tools.han_word_bundle import (
    ensure_head_in_relate,
    ensure_word_row,
    load_han_for_vocab_edit,
    save_han_after_vocab_edit,
)

_ALLOWED_OVER = frozenset(
    {"의미", "획수", "부수", "동의어", "반의어", "유의어", "unicode", "음훈", "어원", "단어", "숙어"}
)


def _str_empty_or_na(val: Any) -> bool:
    if val is None:
        return True
    t = str(val).strip()
    return t == "" or t == "NA"


def _list_empty(val: Any) -> bool:
    return not isinstance(val, list) or len(val) == 0


def _stroke_empty(val: Any) -> bool:
    if val is None or val == "":
        return True
    if isinstance(val, int):
        return val == 0
    if isinstance(val, str):
        t = val.strip()
        return t == "" or t == "NA"
    return False


def _unicode_empty(val: Any) -> bool:
    if val is None:
        return True
    return str(val).strip() == ""


def _merge_biaukai_into_existing(
    entry: dict, info: dict[str, Any], wdoc: dict[str, Any] | None = None
) -> int:
    """이미 있는 항목: 비어 있거나 placeholder인 필드만 갱신. 변경 횟수(필드 단위) 반환."""
    n = 0
    for key, val in info.items():
        if key not in _ALLOWED_OVER:
            continue

        if key == "의미":
            if not _str_empty_or_na(entry.get("의미")):
                continue
            entry["의미"] = val
            n += 1
            continue

        if key == "부수":
            if not _str_empty_or_na(entry.get("부수")):
                continue
            entry["부수"] = val
            n += 1
            continue

        if key == "획수":
            if not _stroke_empty(entry.get("획수")):
                continue
            entry["획수"] = val
            n += 1
            continue

        if key == "unicode":
            if not _unicode_empty(entry.get("unicode")):
                continue
            entry["unicode"] = val
            n += 1
            continue

        if key in ("동의어", "반의어", "유의어"):
            if not _list_empty(entry.get(key)):
                continue
            entry[key] = val
            n += 1
            continue

        if key in ("단어", "숙어"):
            if wdoc is not None:
                ch = entry.get("char")
                if not isinstance(ch, str) or not ch or not isinstance(val, list):
                    continue
                row = ensure_word_row(wdoc, ch)
                if key == "단어":
                    if any(isinstance(x, dict) and "hangul_reading" not in x for x in row):
                        continue
                else:
                    if any(isinstance(x, dict) and "hangul_reading" in x for x in row):
                        continue
                have: set[tuple[str, str]] = set()
                for x in row:
                    if isinstance(x, dict) and "hangul_reading" not in x:
                        hg = (str(x.get("hangul") or "")).strip()
                        hj = (str(x.get("hanja") or "")).strip()
                        if hg and hj:
                            have.add((hg, hj))
                added_here = 0
                for it in val:
                    if not isinstance(it, dict):
                        continue
                    if key == "단어" and "hangul_reading" in it:
                        continue
                    if key == "숙어" and "hangul_reading" not in it:
                        continue
                    hg = (str(it.get("hangul") or "")).strip()
                    hj = (str(it.get("hanja") or "")).strip()
                    if not hg or not hj or (hg, hj) in have:
                        continue
                    have.add((hg, hj))
                    cit = copy.deepcopy(it)
                    ensure_head_in_relate(ch, cit)
                    row.append(cit)
                    added_here += 1
                n += added_here
                continue
            if not _list_empty(entry.get(key)):
                continue
            entry[key] = val
            n += 1
            continue

        if key == "음훈":
            if not isinstance(val, dict):
                continue
            cur = entry.setdefault("음훈", {"primary": {"음": "NA", "훈": "NA"}, "variants": []})
            if not isinstance(cur, dict):
                cur = {"primary": {"음": "NA", "훈": "NA"}, "variants": []}
                entry["음훈"] = cur
            prim_cur = cur.setdefault("primary", {"음": "NA", "훈": "NA"})
            prim_inc = val.get("primary") if isinstance(val.get("primary"), dict) else {}
            for f in ("음", "훈"):
                if not _str_empty_or_na(prim_cur.get(f)):
                    continue
                if f in prim_inc and not _str_empty_or_na(prim_inc.get(f)):
                    prim_cur[f] = prim_inc[f]
                    n += 1
            if _list_empty(cur.get("variants")) and isinstance(val.get("variants"), list) and val["variants"]:
                cur["variants"] = list(val["variants"])
                n += 1
            continue

        if key == "어원":
            if not isinstance(val, dict):
                continue
            cur = entry.setdefault("어원", {"구성_분석": "NA", "일반적_해석": "NA"})
            if not isinstance(cur, dict):
                cur = {"구성_분석": "NA", "일반적_해석": "NA"}
                entry["어원"] = cur
            for subk in ("구성_분석", "일반적_해석"):
                if not _str_empty_or_na(cur.get(subk)):
                    continue
                if subk in val and not _str_empty_or_na(val.get(subk)):
                    cur[subk] = val[subk]
                    n += 1
            continue

    return n


def _apply_biaukai_to_new_stub(entry: dict, info: dict[str, Any]) -> None:
    """새 스텁: 맵에 있는 키만 기본 스텁 위에 설정(스텁은 비어 있음에 가깝다)."""
    for key, val in info.items():
        if key in _ALLOWED_OVER:
            entry[key] = val


def _stub(char: str) -> dict:
    code = ord(char)
    return {
        "char": char,
        "unicode": f"U+{code:04X}",
        "의미": "NA",
        "부수": "NA",
        "획수": 0,
        "동의어": [],
        "반의어": [],
        "유의어": [],
        "어원": {"구성_분석": "NA", "일반적_해석": "NA"},
        "음훈": {"primary": {"음": "NA", "훈": "NA"}, "variants": []},
    }


def _load_biaukai_map(path: Path | None) -> dict[str, Any]:
    if path is None or not path.is_file():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        print(f"biaukai-map 읽기 실패: {e}", file=sys.stderr)
        return {}
    if not isinstance(raw, dict):
        print("biaukai-map 최상위는 객체(글자→필드)여야 합니다.", file=sys.stderr)
        return {}
    out: dict[str, Any] = {}
    for k, v in raw.items():
        if isinstance(k, str) and len(k) == 1 and isinstance(v, dict):
            out[k] = v
    return out


def run(
    *,
    data_path: Path,
    db_path: Path,
    biaukai_map_path: Path | None,
    dry_run: bool,
) -> int:
    chars = iter_chars_data_txt(data_path)
    bmap = _load_biaukai_map(biaukai_map_path)

    doc, wdoc, wp = load_han_for_vocab_edit(db_path)
    entries = doc.get("entries")
    if not isinstance(entries, list):
        print("entries 오류", file=sys.stderr)
        return 1

    by_char: dict[str, int] = {}
    for i, e in enumerate(entries):
        if isinstance(e, dict) and isinstance(e.get("char"), str) and e["char"]:
            by_char[e["char"]] = i

    added = 0
    patched = 0
    for ch in chars:
        info = bmap.get(ch)
        if ch in by_char:
            if info:
                ent = entries[by_char[ch]]
                if isinstance(ent, dict):
                    patched += _merge_biaukai_into_existing(ent, info, wdoc)
            continue
        ent = _stub(ch)
        if info:
            info_han = {k: v for k, v in info.items() if k not in ("단어", "숙어")}
            if info_han:
                _apply_biaukai_to_new_stub(ent, info_han)
            if wdoc is not None:
                sub = {k: v for k, v in info.items() if k in ("단어", "숙어")}
                if sub:
                    patched += _merge_biaukai_into_existing(ent, sub, wdoc)
        entries.append(ent)
        by_char[ch] = len(entries) - 1
        added += 1

    print(
        f"data.txt 글자 수(순서 유지): {len(chars)} | "
        f"스텁 추가: {added} | 기존 항목에서 보강한 필드 수(비어 있던 곳만): {patched}"
    )

    if dry_run:
        return 0

    save_han_after_vocab_edit(db_path, doc, wdoc, wp)
    print(f"저장: {db_path}")
    return 0


def main(argv: list[str] | None = None) -> int:
    root = Path(__file__).resolve().parent.parent
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--data", type=Path, default=root / "data.txt")
    p.add_argument("--db", type=Path, default=root / "han_db.json")
    p.add_argument(
        "--biaukai-map",
        type=Path,
        default=None,
        help="biaukaiTC 등에서 만든 글자→필드 JSON (선택)",
    )
    p.add_argument("--dry-run", action="store_true")
    args = p.parse_args(argv)

    if not args.data.is_file() or not args.db.is_file():
        print("--data 또는 --db 파일이 없습니다.", file=sys.stderr)
        return 1

    return run(
        data_path=args.data,
        db_path=args.db,
        biaukai_map_path=args.biaukai_map,
        dry_run=args.dry_run,
    )
