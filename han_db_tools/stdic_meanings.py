#!/usr/bin/env python3
"""표준국어대사전 Open API(search.do)로 `단어` 배열의 meaning을 맞춘다.

동작:
  1. 각 요소의 `hangul`만 search.do의 검색어 `q`에 넣어 조회한다. 한자(`hanja`)는 검색에 쓰지 않는다.
  2. 결과 항목 중 `origin`(한자 표기)이 요소의 `hanja`와 일치하는 것을 선택
     (NFKC 정규화, `小逕/小徑`처럼 슬래시로 이체자가 나열된 경우도 비교)
  3. 해당 항목의 `sense.definition`을 HTML 제거 후 `meaning`에 반영한다.
  4. API 오류·검색 결과 없음·한자 불일치·뜻풀이 공백이면 `meaning`을 `"NA"`로 둔다.

`--only-na`: 위와 동일한 검색·매칭 규칙으로, **`meaning`이 이미 `"NA"`인 단어만** 다시 조회해 뜻을 채우거나(성공 시) 그대로/다시 `NA`로 둔다.

인증키(우선순위): 환경변수 `STDICT_API_KEY` 또는 `API_KEY` → `--key-file` → 같은 폴더 `.env`(같은 이름) → `.stdict_api_key`. 저장소에 키·`.env`를 커밋하지 말 것.

  python3 -m han_db_tools stdic-meanings --limit 10 --delay 0.15
  python3 -m han_db_tools stdic-meanings --only-na --all --batch-size 50 --delay 0.15
  STDICT_API_KEY=... python3 -m han_db_tools stdic-meanings --limit 10 --delay 0.15
  STDICT_API_KEY=... python3 -m han_db_tools stdic-meanings --all --batch-size 50 --delay 0.15
  STDICT_API_KEY=... python3 -m han_db_tools stdic-meanings --batch 0

스키마: `meaning` 문자열만 쓰고 `meanings`·`stdict_target_code`는 제거한다.

API 문서: https://stdict.korean.go.kr/openapi/openApiInfo.do
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import unicodedata
import urllib.parse
import urllib.request
from pathlib import Path

from han_db_tools.han_word_bundle import load_han_for_vocab_edit, save_han_after_vocab_edit
from han_db_tools.word_relate import sync_relate

API_SEARCH = "https://stdict.korean.go.kr/api/search.do"
UA = "HanDbStdictUpdate/1.0 (urllib; educational)"
MEANING_NA = "NA"


def _read_first_noncomment_line(path: Path) -> str:
    try:
        if not path.is_file():
            return ""
        for line in path.read_text(encoding="utf-8").splitlines():
            s = line.strip()
            if s and not s.startswith("#"):
                return s
    except OSError:
        pass
    return ""


def _dotenv_unquote(val: str) -> str:
    val = val.strip()
    if len(val) >= 2 and val[0] == val[-1] and val[0] in "\"'":
        return val[1:-1].strip()
    return val


def _read_stdict_from_dotenv(dotenv_path: Path) -> str:
    """`.env`에서 `STDICT_API_KEY` 또는 `API_KEY` 값을 사용."""
    if not dotenv_path.is_file():
        return ""
    try:
        text = dotenv_path.read_text(encoding="utf-8")
    except OSError:
        return ""
    for key in ("STDICT_API_KEY", "API_KEY"):
        for raw in text.splitlines():
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            if line.startswith("export "):
                line = line[7:].strip()
            m = re.match(rf"^{re.escape(key)}\s*=\s*(.*)$", line)
            if not m:
                continue
            return _dotenv_unquote(m.group(1))
    return ""


def resolve_stdic_api_key(*, json_path: Path, key_file: Path | None) -> str:
    """환경변수 → --key-file → `.env` → `.stdict_api_key`."""
    k = (os.environ.get("STDICT_API_KEY") or os.environ.get("API_KEY") or "").strip()
    if k:
        return k
    base = json_path.resolve()
    dir_ = base.parent if base.is_file() else base
    if key_file is not None:
        k = _read_first_noncomment_line(key_file)
        if k:
            return k
    k = _read_stdict_from_dotenv(dir_ / ".env")
    if k:
        return k
    return _read_first_noncomment_line(dir_ / ".stdict_api_key")

def strip_html(s: str) -> str:
    t = re.sub(r"<[^>]+>", "", s)
    t = re.sub(r"\s+", " ", t).strip()
    return t


def fetch_search(hangul: str, api_key: str, *, num: int = 100) -> list[dict]:
    """`q`에는 한글 표제어만 전달한다(한자 검색 없음)."""
    num = max(10, min(100, num))
    q = urllib.parse.urlencode(
        {
            "key": api_key,
            "q": hangul,
            "req_type": "json",
            "num": str(num),
        },
        encoding="utf-8",
    )
    req = urllib.request.Request(f"{API_SEARCH}?{q}", headers={"User-Agent": UA})
    last_err: Exception | None = None
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=45) as r:
                raw = r.read().decode("utf-8")
            if not raw.strip():
                raise ValueError("빈 응답")
            data = json.loads(raw)
            break
        except (OSError, ValueError, json.JSONDecodeError) as e:
            last_err = e
            time.sleep(0.5 * (attempt + 1))
    else:
        raise RuntimeError(f"search.do 실패({hangul}): {last_err}") from last_err
    if "error" in data:
        raise RuntimeError(data["error"])
    ch = data.get("channel") or {}
    items = ch.get("item")
    if items is None:
        return []
    if isinstance(items, dict):
        return [items]
    return list(items)


def _norm_hanja(s: str) -> str:
    return unicodedata.normalize("NFKC", (s or "").strip())


def _origin_variants(origin_raw: str) -> list[str]:
    """API origin에 'A/B' 이체 나열이 있으면 각각 분리."""
    s = (origin_raw or "").strip()
    if not s:
        return []
    parts = re.split(r"[/／]", s)
    return [p.strip() for p in parts if p.strip()]


def pick_by_hanja(items: list[dict], hanja: str) -> dict | None:
    want = _norm_hanja(hanja)
    for it in items:
        for variant in _origin_variants(it.get("origin") or ""):
            if _norm_hanja(variant) == want:
                return it
    return None


def definition_from_item(item: dict) -> str:
    sense = item.get("sense") or {}
    if isinstance(sense, list):
        sense = sense[0] if sense else {}
    raw = sense.get("definition") or ""
    return strip_html(str(raw))


def update_word_in_entry(
    entry: dict,
    hangul: str,
    hanja: str,
    definition: str,
    *,
    head_char: str | None = None,
) -> bool:
    """`meaning`을 API 뜻풀이 또는 `MEANING_NA`로 설정."""
    words = entry.get("단어")
    if not isinstance(words, list):
        return False
    for w in words:
        if not isinstance(w, dict):
            continue
        if w.get("hangul") == hangul and w.get("hanja") == hanja:
            w["meaning"] = definition
            w.pop("meanings", None)
            w.pop("stdict_target_code", None)
            sync_relate(w, force=True, head_char=head_char)
            return True
    return False


def collect_word_slots(doc: dict, *, meaning_na_only: bool = False) -> list[tuple[str, str, str]]:
    """(부모 한자 char, hangul, hanja) 순서대로 단어 슬롯 목록.

    meaning_na_only=True 이면 `meaning`이 정확히 \"NA\"인 항목만 포함한다.
    """
    out: list[tuple[str, str, str]] = []
    entries = doc.get("entries")
    if not isinstance(entries, list):
        return out
    for e in entries:
        if not isinstance(e, dict):
            continue
        ch = e.get("char")
        if not isinstance(ch, str) or not ch:
            continue
        for w in e.get("단어") or []:
            if not isinstance(w, dict):
                continue
            if meaning_na_only and w.get("meaning") != MEANING_NA:
                continue
            hangul = w.get("hangul")
            hanja = w.get("hanja")
            if isinstance(hangul, str) and hangul.strip() and isinstance(hanja, str) and hanja.strip():
                out.append((ch, hangul.strip(), hanja.strip()))
    return out


def entry_by_char(entries: list, char: str) -> dict | None:
    for e in entries:
        if isinstance(e, dict) and e.get("char") == char:
            return e
    return None


def _mutate_word_slots(
    entries: list,
    slots: list[tuple[str, str, str]],
    api_key: str,
    delay_sec: float,
) -> tuple[int, int, int]:
    hangul_cache: dict[str, list[dict]] = {}
    ok = na_cnt = miss = 0

    for char, hangul, hanja in slots:
        if hangul not in hangul_cache:
            try:
                hangul_cache[hangul] = fetch_search(hangul, api_key)
            except (OSError, RuntimeError) as e:
                print(f"[오류] 검색 실패 {hangul}: {e}", file=sys.stderr)
                hangul_cache[hangul] = []
            if delay_sec > 0:
                time.sleep(delay_sec)

        items = hangul_cache.get(hangul) or []
        it = pick_by_hanja(items, hanja)
        ent = entry_by_char(entries, char)
        if not ent:
            miss += 1
            continue

        if not it:
            print(f"[NA] 매칭 없음 {char} {hangul} ({hanja})", file=sys.stderr)
            if update_word_in_entry(ent, hangul, hanja, MEANING_NA, head_char=char):
                na_cnt += 1
            else:
                miss += 1
            continue

        defn = definition_from_item(it)
        if not defn:
            print(f"[NA] 뜻 비어 있음 {hangul} ({hanja})", file=sys.stderr)
            if update_word_in_entry(ent, hangul, hanja, MEANING_NA, head_char=char):
                na_cnt += 1
            else:
                miss += 1
            continue

        if update_word_in_entry(ent, hangul, hanja, defn, head_char=char):
            ok += 1
        else:
            miss += 1

    return ok, na_cnt, miss


def run_batch_slice(
    path: Path,
    api_key: str,
    slots: list[tuple[str, str, str]],
    *,
    delay_sec: float,
) -> tuple[int, int, int]:
    """slots 각각에 대해 API 반영. (뜻풀이 반영, NA 표시, 슬롯 갱신 불가) 건수."""
    doc, wdoc, wp = load_han_for_vocab_edit(path)
    entries = doc.get("entries")
    if not isinstance(entries, list):
        raise SystemExit("entries 없음")

    ok, na_cnt, miss = _mutate_word_slots(entries, slots, api_key, delay_sec)
    save_han_after_vocab_edit(path, doc, wdoc, wp)
    return ok, na_cnt, miss


def run_batch(
    path: Path,
    api_key: str,
    batch_index: int,
    batch_size: int,
    delay_sec: float,
    *,
    meaning_na_only: bool,
) -> int:
    doc, _, _ = load_han_for_vocab_edit(path)
    all_slots = collect_word_slots(doc, meaning_na_only=meaning_na_only)
    n = len(all_slots)
    if n == 0:
        print("단어 슬롯 없음", file=sys.stderr)
        return 1
    start = batch_index * batch_size
    chunk = all_slots[start : start + batch_size]
    if not chunk:
        print(f"배치 {batch_index}: 범위 없음 (전체 {n})")
        return 0
    ok, na_cnt, miss = run_batch_slice(path, api_key, chunk, delay_sec=delay_sec)
    print(
        f"배치 {batch_index}: 뜻 {ok}, NA {na_cnt}, 오류 {miss}, "
        f"구간 {start}–{start + len(chunk) - 1}",
    )
    return 0


def run_all_batches(
    path: Path,
    api_key: str,
    batch_size: int,
    delay_sec: float,
    *,
    meaning_na_only: bool,
) -> int:
    doc, _, _ = load_han_for_vocab_edit(path)
    all_slots = collect_word_slots(doc, meaning_na_only=meaning_na_only)
    total = len(all_slots)
    nbatch = (total + batch_size - 1) // batch_size
    label = 'meaning=="NA" 슬롯만' if meaning_na_only else "전체 단어 슬롯"
    print(f"{label} {total}개, 배치 크기 {batch_size}, 배치 수 {nbatch}")
    tot_ok = tot_na = tot_miss = 0
    for bi in range(nbatch):
        start = bi * batch_size
        chunk = all_slots[start : start + batch_size]
        ok, na_cnt, miss = run_batch_slice(path, api_key, chunk, delay_sec=delay_sec)
        tot_ok += ok
        tot_na += na_cnt
        tot_miss += miss
        print(
            f"[{bi + 1}/{nbatch}] 뜻 {ok}, NA {na_cnt}, 오류 {miss} "
            f"(누적 뜻 {tot_ok}, NA {tot_na})",
        )
    print(f"완료: 총 뜻 {tot_ok}, NA {tot_na}, 오류 {tot_miss}, 저장: {path}")
    return 0


def run_limit(
    path: Path,
    api_key: str,
    limit: int,
    delay_sec: float,
    *,
    meaning_na_only: bool,
) -> int:
    """`collect_word_slots` 순서의 앞에서부터 limit개만 처리."""
    doc, _, _ = load_han_for_vocab_edit(path)
    all_slots = collect_word_slots(doc, meaning_na_only=meaning_na_only)
    if not all_slots:
        print("단어 슬롯 없음", file=sys.stderr)
        return 1
    chunk = all_slots[: max(0, limit)]
    if not chunk:
        print("--limit 이 0 이하입니다.", file=sys.stderr)
        return 1
    ok, na_cnt, miss = run_batch_slice(path, api_key, chunk, delay_sec=delay_sec)
    print(
        f"처음 {len(chunk)}개 슬롯: 뜻 {ok}, NA {na_cnt}, 오류 {miss}, 저장: {path}",
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--db",
        type=Path,
        default=Path(__file__).resolve().parent.parent / "han_db.json",
    )
    parser.add_argument(
        "--batch",
        type=int,
        default=None,
        metavar="N",
        help="0부터 시작하는 배치 번호(한 배치당 --batch-size 개 슬롯)",
    )
    parser.add_argument(
        "--batch-size",
        type=int,
        default=50,
        help="배치당 단어 슬롯 수 (기본 50)",
    )
    parser.add_argument(
        "--all",
        action="store_true",
        dest="all_batches",
        help="모든 배치를 순서대로 처리하고 매 배치마다 저장",
    )
    parser.add_argument(
        "--delay",
        type=float,
        default=0.12,
        help="같은 한글 재검색이 아닐 때 API 호출 후 대기(초)",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        metavar="N",
        help="단어 슬롯을 앞에서부터 N개만 처리(--batch/--all 과 함께 쓰지 말 것)",
    )
    parser.add_argument(
        "--key-file",
        type=Path,
        default=None,
        metavar="PATH",
        help="API 인증키가 적힌 파일(첫 비주석 줄). STDICT_API_KEY 가 없을 때 사용",
    )
    parser.add_argument(
        "--only-na",
        action="store_true",
        help="`meaning`이 \"NA\"인 단어만 대상으로 한다(--all/--batch/--limit 과 함께)",
    )
    args = parser.parse_args(argv)

    mode_count = sum(
        [
            bool(args.all_batches),
            args.limit is not None,
            args.batch is not None,
        ]
    )
    if mode_count > 1:
        print(
            "--all, --limit, --batch 중 하나만 지정하세요.",
            file=sys.stderr,
        )
        return 1

    key = resolve_stdic_api_key(json_path=args.db, key_file=args.key_file)
    if not key:
        print(
            "인증키가 없습니다. STDICT_API_KEY 또는 API_KEY 환경변수, --key-file, "
            "또는 han_db.json 과 같은 폴더의 .env / .stdict_api_key 를 확인하세요.",
            file=sys.stderr,
        )
        return 1

    if args.all_batches:
        return run_all_batches(
            args.db,
            key,
            args.batch_size,
            args.delay,
            meaning_na_only=args.only_na,
        )
    if args.limit is not None:
        if args.batch is not None:
            print("--limit 과 --batch 는 함께 쓸 수 없습니다.", file=sys.stderr)
            return 1
        if args.limit < 1:
            print("--limit 은 1 이상이어야 합니다.", file=sys.stderr)
            return 1
        return run_limit(
            args.db,
            key,
            args.limit,
            args.delay,
            meaning_na_only=args.only_na,
        )
    if args.batch is not None:
        return run_batch(
            args.db,
            key,
            args.batch,
            args.batch_size,
            args.delay,
            meaning_na_only=args.only_na,
        )

    print(
        "--limit N, --batch N, 또는 --all 을 지정하세요. "
        "NA만 재처리할 때는 --only-na 와 함께 쓰세요.",
        file=sys.stderr,
    )
    return 1
