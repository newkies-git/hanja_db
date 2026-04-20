"""네이버 한자사전 검색으로 속자(俗字) 항목을 본자로 정리한다."""

from __future__ import annotations

import argparse
import copy
import json
import re
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

from han_db_tools.han_word_bundle import load_han_for_vocab_edit, save_han_after_vocab_edit

API_SEARCH = "https://hanja.dict.naver.com/api3/ccko/search"
UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)

RE_BONJA = re.compile(
    r"([\U00003400-\U00004DBF\U00004E00-\U00009FFF\U0000F900-\U0000FAFF"
    r"\U00020000-\U0002CEAF])\s*\(본자\)",
)


def fetch_letter_first_item(char: str) -> dict | None:
    q = urllib.parse.urlencode({"query": char}, encoding="utf-8")
    url = f"{API_SEARCH}?{q}"
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": UA,
            "Accept": "application/json, text/plain, */*",
            "Referer": "https://hanja.dict.naver.com/",
        },
    )
    last_err: BaseException | None = None
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                data = json.loads(r.read().decode("utf-8"))
            break
        except OSError as e:
            last_err = e
            time.sleep(0.6 * (attempt + 1))
    else:
        raise last_err  # type: ignore[misc]
    srm = data.get("searchResultMap") or {}
    srlist = srm.get("searchResultListMap") or {}
    letter = srlist.get("LETTER") or {}
    items = letter.get("items")
    if not items:
        return None
    if isinstance(items, dict):
        return items
    return items[0] if items else None


def parse_bonja_from_etcexplain(etc: str) -> str | None:
    if not etc or "속자(俗字)" not in etc or "(본자)" not in etc:
        return None
    m = RE_BONJA.search(etc)
    return m.group(1) if m else None


def char_to_unicode(ch: str) -> str:
    if not ch or len(ch) != 1:
        return ""
    return f"U+{ord(ch):04X}"


def word_key(w: dict) -> tuple[str, str]:
    return (str(w.get("hangul") or ""), str(w.get("hanja") or ""))


def merge_words(dst: list, src: list) -> None:
    seen = {word_key(w) for w in dst if isinstance(w, dict)}
    for w in src:
        if not isinstance(w, dict):
            continue
        k = word_key(w)
        if k not in seen:
            dst.append(w)
            seen.add(k)


def _sidecar_item_key(w: dict) -> tuple[Any, ...]:
    if "hangul_reading" in w:
        return ("s", str(w.get("hanja") or ""), str(w.get("hangul_reading") or ""))
    return ("w", str(w.get("hangul") or ""), str(w.get("hanja") or ""))


def _merge_sidecar_vocab(dst: list, src: list) -> None:
    seen = {_sidecar_item_key(x) for x in dst if isinstance(x, dict)}
    for w in src:
        if not isinstance(w, dict):
            continue
        k = _sidecar_item_key(w)
        if k not in seen:
            dst.append(copy.deepcopy(w))
            seen.add(k)


def _sidecar_migrate_char(word_doc: dict, old_ch: str, new_ch: str) -> None:
    """속자 키를 본자 키로 옮긴다."""
    if old_ch not in word_doc:
        return
    old_list = word_doc.pop(old_ch)
    if not isinstance(old_list, list):
        old_list = []
    if new_ch in word_doc and isinstance(word_doc[new_ch], list):
        _merge_sidecar_vocab(word_doc[new_ch], old_list)
    else:
        word_doc[new_ch] = copy.deepcopy(old_list)


def _sidecar_prune_orphans(word_doc: dict, han_chars: set[str]) -> None:
    for k in list(word_doc.keys()):
        if k not in han_chars:
            word_doc.pop(k, None)


def normalize_sokja_attr(entry: dict, sok: str) -> None:
    prev = entry.get("속자")
    if prev is None or prev == "":
        entry["속자"] = sok
    elif isinstance(prev, str):
        if prev != sok:
            entry["속자"] = [prev, sok]
    elif isinstance(prev, list):
        if sok not in prev:
            prev.append(sok)
    else:
        entry["속자"] = sok


def find_entry_index_with_char(entries: list, ch: str, skip_idx: int | None = None) -> int | None:
    for i, e in enumerate(entries):
        if skip_idx is not None and i == skip_idx:
            continue
        if isinstance(e, dict) and e.get("char") == ch:
            return i
    return None


def run(db_path: Path, *, delay: float, dry_run: bool) -> int:
    doc, wdoc, wp = load_han_for_vocab_edit(db_path)
    entries = doc.get("entries")
    if not isinstance(entries, list):
        print("entries 없음", file=sys.stderr)
        return 1

    by_char: dict[str, list[int]] = {}
    for i, e in enumerate(entries):
        if not isinstance(e, dict):
            continue
        ch = e.get("char")
        if isinstance(ch, str) and len(ch) == 1:
            by_char.setdefault(ch, []).append(i)

    cache: dict[str, dict | None] = {}
    planned: list[tuple[int, str, str]] = []

    for ch in list(by_char.keys()):
        if ch in cache:
            item = cache[ch]
        else:
            try:
                item = fetch_letter_first_item(ch)
            except (OSError, ValueError, json.JSONDecodeError, KeyError) as e:
                print(f"[건너뜀] API {ch!r}: {e}", file=sys.stderr)
                item = None
            cache[ch] = item
            if delay > 0:
                time.sleep(delay)

        if not item:
            continue
        etc = item.get("etcExplain") or ""
        bonja = parse_bonja_from_etcexplain(etc)
        if not bonja or bonja == ch:
            continue
        for idx in by_char[ch]:
            planned.append((idx, bonja, ch))

    if not planned:
        print("속자→본자로 바꿀 항목이 없습니다.")
        return 0

    print(f"후보 {len(planned)}건 (고유 속자 글자 {len({p[2] for p in planned})}개)")
    if dry_run:
        for idx, bonja, sok in planned[:40]:
            ent = entries[idx]
            print(f"  dry-run idx={idx} char={ent.get('char')!r} → {bonja!r}, 속자={sok!r}")
        if len(planned) > 40:
            print(f"  ... 외 {len(planned) - 40}건")
        return 0

    planned.sort(key=lambda t: t[0], reverse=True)
    removed = 0
    for idx, bonja, sok in planned:
        if idx >= len(entries):
            continue
        ent = entries[idx]
        if not isinstance(ent, dict) or ent.get("char") != sok:
            continue

        master_i = find_entry_index_with_char(entries, bonja, skip_idx=idx)
        if master_i is not None:
            master = entries[master_i]
            merge_words(master.get("단어") or [], ent.get("단어") or [])
            normalize_sokja_attr(master, sok)
            if wdoc is not None:
                wdoc.pop(sok, None)
            del entries[idx]
            removed += 1
            continue

        ent["char"] = bonja
        ent["unicode"] = char_to_unicode(bonja)
        normalize_sokja_attr(ent, sok)
        if wdoc is not None:
            _sidecar_migrate_char(wdoc, sok, bonja)

    if wdoc is not None:
        alive = {
            e["char"]
            for e in entries
            if isinstance(e, dict) and isinstance(e.get("char"), str) and e["char"]
        }
        _sidecar_prune_orphans(wdoc, alive)

    save_han_after_vocab_edit(db_path, doc, wdoc, wp)
    print(f"저장: {db_path} (병합으로 제거된 항목 {removed}개)")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        "--db",
        type=Path,
        default=Path(__file__).resolve().parent.parent / "han_db.json",
    )
    ap.add_argument("--delay", type=float, default=0.12, help="요청 간 대기(초)")
    ap.add_argument("--dry-run", action="store_true", help="API만 호출·요약 출력, 저장 안 함")
    args = ap.parse_args(argv)
    return run(args.db, delay=args.delay, dry_run=args.dry_run)
