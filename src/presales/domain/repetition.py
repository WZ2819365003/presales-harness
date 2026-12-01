"""跨节重复率：把各节正文切成固定长度的汉字片段，统计出现在两节及以上的片段占比。"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass

_NON_HAN = re.compile(r"[^一-鿿]")
_MIN_SECTIONS = 2
_EXAMPLE_COUNT = 5
_EXAMPLE_MIN_SECTIONS = 3


@dataclass(frozen=True)
class Repetition:
    """重复率结果。"""

    ratio: float
    examples: list[str]


def prose_han_only(body: str) -> str:
    """只留正文段落里的汉字（去掉表格、标题、标记行）。"""
    prose = "".join(ln for ln in body.splitlines() if not ln.startswith(("|", "#", "[")))
    return _NON_HAN.sub("", prose)


def measure(bodies: Mapping[str, str], shingle: int) -> Repetition | None:
    """计算跨节重复率。

    Args:
        bodies: 小节编号 → 正文。
        shingle: 片段长度（汉字）。

    Returns:
        少于两节时返回 None。
    """
    texts = {key: prose_han_only(body) for key, body in bodies.items()}
    if len(texts) < _MIN_SECTIONS:
        return None
    owners: dict[str, set[str]] = {}
    for key, text in texts.items():
        for i in range(len(text) - shingle + 1):
            owners.setdefault(text[i : i + shingle], set()).add(key)
    total = sum(max(0, len(t) - shingle + 1) for t in texts.values())
    shared = sum(
        1
        for text in texts.values()
        for i in range(len(text) - shingle + 1)
        if len(owners[text[i : i + shingle]]) > 1
    )
    common = sorted(
        (span for span, keys in owners.items() if len(keys) >= _EXAMPLE_MIN_SECTIONS),
        key=lambda span: (-len(owners[span]), span),
    )[:_EXAMPLE_COUNT]
    examples = [f"{span}（{len(owners[span])} 节）" for span in common]
    return Repetition(shared / total if total else 0.0, examples)
