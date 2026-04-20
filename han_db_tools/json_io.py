"""han_db.json 등 JSON 문서 저장."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any


def save_json_doc(path: Path, doc: dict[str, Any]) -> None:
    with path.open("w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=2)
        f.write("\n")
