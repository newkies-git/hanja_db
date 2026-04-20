"""통합 CLI."""

from __future__ import annotations

import argparse
import importlib
import sys
from collections.abc import Callable
from pathlib import Path

ArgvBuilder = Callable[[argparse.Namespace], list[str]]


def repo_root() -> Path:
    return Path(__file__).resolve().parent.parent


def build_parser() -> argparse.ArgumentParser:
    root = repo_root()
    p = argparse.ArgumentParser(
        prog="han_db_tools",
        description="han_db.json 보강·외부 API",
    )
    sub = p.add_subparsers(dest="cmd", required=True)

    sp = sub.add_parser("sokja-naver", help="네이버 API로 속자→본자")
    sp.add_argument("--db", type=Path, default=root / "han_db.json")
    sp.add_argument("--delay", type=float, default=0.12)
    sp.add_argument("--dry-run", action="store_true")

    sp = sub.add_parser("stdic-meanings", help="표준국어대사전 API로 meaning")
    sp.add_argument("--db", type=Path, default=root / "han_db.json")
    sp.add_argument("--batch", type=int, default=None, metavar="N")
    sp.add_argument("--batch-size", type=int, default=50)
    sp.add_argument("--all", action="store_true", dest="all_batches")
    sp.add_argument("--delay", type=float, default=0.12)
    sp.add_argument("--limit", type=int, default=None, metavar="N")
    sp.add_argument("--key-file", type=Path, default=None, metavar="PATH")
    sp.add_argument("--only-na", action="store_true")

    sp = sub.add_parser("wiktionary-fill", help="위키로 어원.일반적_해석 채움")
    sp.add_argument("--db", type=Path, default=root / "han_db.json")
    sp.add_argument("--dry-run", action="store_true")
    sp.add_argument("--limit", type=int, default=None)
    sp.add_argument("--delay", type=float, default=0.12)

    sp = sub.add_parser(
        "fill-data-txt",
        help="data.txt 글자 스텁 추가·biaukaiTC JSON 맵으로 필드 보강",
    )
    sp.add_argument("--data", type=Path, default=root / "data.txt")
    sp.add_argument("--db", type=Path, default=root / "han_db.json")
    sp.add_argument("--biaukai-map", type=Path, default=None)
    sp.add_argument("--dry-run", action="store_true")

    return p


def _argv_sokja(a: argparse.Namespace) -> list[str]:
    t = ["--db", str(a.db), "--delay", str(a.delay)]
    if a.dry_run:
        t.append("--dry-run")
    return t


def _argv_stdic(a: argparse.Namespace) -> list[str]:
    t = ["--db", str(a.db), "--delay", str(a.delay)]
    if a.key_file is not None:
        t += ["--key-file", str(a.key_file)]
    if a.all_batches:
        t.append("--all")
    if a.limit is not None:
        t += ["--limit", str(a.limit)]
    if a.batch is not None:
        t += ["--batch", str(a.batch)]
    if a.only_na:
        t.append("--only-na")
    t += ["--batch-size", str(a.batch_size)]
    return t


def _argv_wiktionary(a: argparse.Namespace) -> list[str]:
    t = ["--db", str(a.db), "--delay", str(a.delay)]
    if a.dry_run:
        t.append("--dry-run")
    if a.limit is not None:
        t += ["--limit", str(a.limit)]
    return t


def _argv_fill_data(a: argparse.Namespace) -> list[str]:
    t = ["--data", str(a.data), "--db", str(a.db)]
    if a.biaukai_map is not None:
        t += ["--biaukai-map", str(a.biaukai_map)]
    if a.dry_run:
        t.append("--dry-run")
    return t


_COMMANDS: dict[str, tuple[str, ArgvBuilder]] = {
    "sokja-naver": ("han_db_tools.sokja_naver", _argv_sokja),
    "stdic-meanings": ("han_db_tools.stdic_meanings", _argv_stdic),
    "wiktionary-fill": ("han_db_tools.wiktionary_fill", _argv_wiktionary),
    "fill-data-txt": ("han_db_tools.fill_data_txt", _argv_fill_data),
}


def main(argv: list[str] | None = None) -> int:
    argv = argv if argv is not None else sys.argv[1:]
    args = build_parser().parse_args(argv)
    mod_name, build = _COMMANDS[args.cmd]
    run = importlib.import_module(mod_name).main
    return run(build(args))
