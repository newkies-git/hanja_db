"""일반적_해석이 비어 있는 항목을 영문 위키낱말사전(한어) Glyph origin 등에서 가져와 한국어로 채운다.

  python3 -m han_db_tools wiktionary-fill
  python3 -m han_db_tools wiktionary-fill --dry-run --limit 30
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

from han_db_tools.han_word_bundle import load_han_for_vocab_edit, save_han_after_vocab_edit

API = "https://en.wiktionary.org/w/api.php"
UA = "HanDbEtymologyFill/1.0 (Educational JSON; Python urllib)"


def _http_get_json(params: dict) -> dict:
    q = urllib.parse.urlencode(params)
    req = urllib.request.Request(f"{API}?{q}", headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode("utf-8"))


def fetch_wikitext(title: str) -> str | None:
    data = _http_get_json(
        {
            "action": "query",
            "titles": title,
            "prop": "revisions",
            "rvprop": "content",
            "format": "json",
            "formatversion": "2",
        }
    )
    pages = data.get("query", {}).get("pages", [])
    if not pages or pages[0].get("missing"):
        return None
    revs = pages[0].get("revisions") or []
    if not revs:
        return None
    return revs[0].get("content")


def extract_chinese_section(wikitext: str) -> str:
    m = re.search(r"==Chinese==\s*(.*?)(?=\n==[^=\s])", wikitext, re.DOTALL)
    return m.group(1) if m else ""


def extract_subsection(section: str, heading: str) -> str:
    pat = rf"===+\s*{re.escape(heading)}\s*===+\s*(.*?)(?=\n===[^=\s]|$)"
    m = re.search(pat, section, re.DOTALL | re.IGNORECASE)
    return m.group(1).strip() if m else ""


def strip_wiki_links(s: str) -> str:
    return re.sub(r"\[\[([^]|]+)(?:\|([^]]+))?\]\]", lambda m: m.group(2) or m.group(1), s)


def strip_templates_deep(s: str) -> str:
    prev = None
    while prev != s:
        prev = s
        s = re.sub(r"\{\{[^{}]*?\}\}", "", s, flags=re.DOTALL)
    s = re.sub(r"\{\{.*?\}\}", "", s, flags=re.DOTALL)
    return re.sub(r"\s+", " ", s).strip()


def parse_han_compound(block: str) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    for m in re.finditer(r"\{\{Han compound\|([^|}\n]+)\|([^|}\n]+)", block):
        a, b = m.group(1).strip(), m.group(2).strip()
        a = strip_wiki_links(a).strip()
        b = strip_wiki_links(b).strip()
        if a and b:
            out.append((a, b))
    return out


def meaning_teaser(meaning: str, max_len: int = 55) -> str:
    t = (meaning or "").strip()
    if not t:
        return "해당 글자의 뜻"
    t = re.split(r"[.。]", t, maxsplit=1)[0].strip()
    t = t.split(" 등")[0].split(",")[0].split("·")[0].strip()
    return (t[:max_len] + "…") if len(t) > max_len else t


def build_korean_interpretation(
    char: str,
    glyph_block: str,
    etym_block: str,
    gong: str,
    uimi: str,
    ok_fetch: bool,
) -> str:
    """위키에서 온 블록과 DB 필드를 합쳐 한국어 일반적_해석 문장을 만든다."""
    mshort = meaning_teaser(uimi)
    combined = f"{glyph_block}\n{etym_block}"

    compounds = parse_han_compound(combined)
    if compounds:
        a, b = compounds[0]
        return (
            f"영문 위키낱말사전 한어(Chinese) 항목의 글자 원형 설명에 따르면, "
            f"{a}와 {b}의 결합으로 보는 형성자(形聲)적 분해가 자주 인용된다. "
            f"한국어 한자 학습에서는 앞서 적은 구성 분석과 함께, 주로 「{mshort}」에 가까운 쓰임으로 받아들이면 된다."
        )

    plain_g = strip_templates_deep(glyph_block) if glyph_block else ""
    plain_e = strip_templates_deep(etym_block) if etym_block else ""
    snippet = (plain_g + " " + plain_e).strip()
    snippet = re.sub(r"^#+\s*", "", snippet)

    if ok_fetch and len(snippet) > 25:
        # 영문·기호만 과다하면 요약만 한국어로
        if re.search(r"[가-힣]", snippet):
            tail = snippet[:120].strip()
            return (
                f"영문 위키낱말사전 한어 항목에 실린 설명 일부를 옮기면, {tail}"
                f"{'…' if len(snippet) > 120 else ''} "
                f"한국어에서는 「{mshort}」로 쓰인다는 점을 중심으로 이해하면 된다."
            )
        # 영문만 있을 때: 학술 요지만 한국어로
        if re.search(r"compound|phonetic|semantic|ideograph|inherited|From", snippet, re.I):
            return (
                f"영문 위키낱말사전 등에 따르면, 이 글자는 두 부분의 결합·계승 어원으로 정리되는 경우가 많다. "
                f"한국어 문맥에서는 「{mshort}」에 해당하는 용법이 일반적이다."
            )

    if gong.strip():
        tail = gong.strip()
        if len(tail) > 200:
            tail = tail[:200] + "…"
        return (
            f"앞의 구성 분석({tail})을 바탕으로, 통상 이 글자는 「{mshort}」에 해당하는 뜻과 용법으로 쓰인다고 보면 된다. "
            f"(세부 학설은 사전·교재마다 표현이 다를 수 있다.)"
        )

    return (
        f"이 글자는 한국어에서는 주로 「{mshort}」의 뜻으로 쓰이며, "
        f"자형에 대한 자세한 설명은 국어사전·한자 사전을 함께 참고하는 것이 좋다."
    )


def fill_entries(
    entries: list[dict],
    *,
    limit: int | None,
    dry_run: bool,
    delay_sec: float,
) -> tuple[int, int, int]:
    n_ok = n_skip = n_fail = 0
    count = 0
    for e in entries:
        if not isinstance(e, dict):
            continue
        ey = e.get("어원")
        if not isinstance(ey, dict):
            continue
        if str(ey.get("일반적_해석", "")).strip():
            continue
        if limit is not None and count >= limit:
            break
        count += 1

        ch = e.get("char")
        if not isinstance(ch, str) or len(ch) != 1:
            n_fail += 1
            continue

        gong = str(ey.get("구성_분석", "") or "")
        uimi = str(e.get("의미", "") or "")

        wt = None
        ok_fetch = False
        try:
            wt = fetch_wikitext(ch)
            ok_fetch = wt is not None
            time.sleep(delay_sec)
        except OSError:
            ok_fetch = False

        glyph_b = etym_b = ""
        if wt:
            zh = extract_chinese_section(wt)
            glyph_b = extract_subsection(zh, "Glyph origin")
            etym_b = extract_subsection(zh, "Etymology")

        text = build_korean_interpretation(
            ch, glyph_b, etym_b, gong, uimi, ok_fetch
        )
        if not dry_run:
            ey["일반적_해석"] = text
        n_ok += 1

    return n_ok, n_skip, n_fail


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--db",
        type=Path,
        default=Path(__file__).resolve().parent.parent / "han_db.json",
    )
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--delay", type=float, default=0.12, help="요청 간 대기(초)")
    args = parser.parse_args(argv)

    p: Path = args.db
    if not p.is_file():
        print(f"없음: {p}", file=sys.stderr)
        return 1

    doc, wdoc, wp = load_han_for_vocab_edit(p)
    entries = doc.get("entries")
    if not isinstance(entries, list):
        print("entries 오류", file=sys.stderr)
        return 1

    n_ok, _, n_fail = fill_entries(
        entries,
        limit=args.limit,
        dry_run=args.dry_run,
        delay_sec=args.delay,
    )
    print(f"처리 시도: {n_ok} (dry_run={args.dry_run}), 실패: {n_fail}")

    if args.dry_run:
        return 0

    doc["version"] = max(int(doc.get("version") or 3), 3)
    save_han_after_vocab_edit(p, doc, wdoc, wp)
    print(f"저장: {p}" + (f" · 사이드카: {wp.name}" if wdoc is not None else ""))
    return 0
