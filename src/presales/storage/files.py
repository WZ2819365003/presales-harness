"""本地文件的小工具。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any


def write_json(path: Path, value: Any) -> None:
    """先写临时文件再替换，避免写到一半时被读到残缺内容。"""
    temp = path.with_name(path.name + ".new")
    temp.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n")
    temp.replace(path)


def read_json(path: Path) -> Any:
    """读取 JSON 文件。"""
    return json.loads(path.read_text())
