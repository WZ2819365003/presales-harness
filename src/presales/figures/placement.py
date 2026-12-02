"""把图放进正文：三个技术图位，以及写作代理用 [FIGURE: 图题 | 画面描述] 标出的插图。

闸门只数插图数量，不判断画面质量（按用户要求）。
"""

from __future__ import annotations

import concurrent.futures
import json
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from presales.domain import run_events
from presales.domain.text import FIGURE_MARK
from presales.figures import images
from presales.llm.mini_bridge import ImageConnectionError
from presales.storage.files import write_json

IMAGE_STYLE = "横向企业售前技术示意图，白底，蓝色为主、橙色只作强调，扁平矢量信息图风格，留白充足。"
IMAGE_TAIL = "图中只用正确的简体中文短标签，不写数字、日期、金额和品牌，不画人物照片，文字不变形。"
INLINE_STYLE = "范式二 流程与关系图"
_RETRY_DELAYS = (2, 6)
_WORKERS = 4
_CAPTION_CHARS = 64

EventFn = Callable[..., None]


class FigurePlacementError(RuntimeError):
    """插图生成失败或标记没有全部回填。"""


def _how(data: dict[str, Any]) -> str:
    if data.get("reused_from_run"):
        return "复用本轮已生成的图，未重新调用模型"
    if data.get("placeholder"):
        return "生成本地占位图，未调用豆包"
    if data.get("reused_from_cache"):
        return f"复用缓存中同提示词的图（{data.get('model', '')}），未调用豆包"
    return f"由 {data['model']} 生成，调用编号 {data['request_id']}"


def _figure_event(slot: str, data: dict[str, Any], *, inline: bool) -> dict[str, Any]:
    """一张图出好了：哪个图位、图题、是不是占位或复用。"""
    return run_events.custom(
        "figure",
        {
            "slot": slot,
            "caption": data.get("caption"),
            "inline": inline,
            "placeholder": bool(data.get("placeholder")),
            "reused": bool(data.get("reused_from_cache") or data.get("reused_from_run")),
        },
    )


def render_technical(
    work: Path,
    slot: str,
    event: EventFn,
    cache: images.CacheLike,
    *,
    generator: images.ImageGenerator | None = None,
) -> dict[str, Any]:
    """技术图位：代码直接生图（或复用缓存、或占位），不让主代理跑一轮模型只为调用工具。"""
    data = _render_with_retry(work, slot, event, cache, generator)
    event("生图", f"{slot} {_how(data)}", ag=_figure_event(slot, data, inline=False))
    return data


def _render_with_retry(
    work: Path,
    slot: str,
    event: EventFn,
    cache: images.CacheLike,
    generator: images.ImageGenerator | None,
) -> dict[str, Any]:
    for attempt in range(len(_RETRY_DELAYS) + 1):
        try:
            return images.render(work, slot, cache, generator=generator)
        except (ImageConnectionError, ConnectionError, TimeoutError) as error:
            if attempt == len(_RETRY_DELAYS):
                raise FigurePlacementError(f"插图 {slot} 生成失败：{error}") from error
            delay = _RETRY_DELAYS[attempt]
            event("生图重试", f"图位 {slot} 连接失败，{delay} 秒后自动重试。")
            time.sleep(delay)
        except (images.FigureError, RuntimeError, ValueError) as error:
            raise FigurePlacementError(f"插图 {slot} 生成失败：{error}") from error
    raise AssertionError("生图重试循环未返回")  # pragma: no cover


def render_marked(
    work: Path,
    sections: dict[str, str],
    event: EventFn,
    cache: images.CacheLike,
    *,
    generator: images.ImageGenerator | None = None,
) -> dict[str, dict[str, Any]]:
    """把各节的插图标记交给生图，并在原位换成图片行（就地修改 sections）。

    Returns:
        图位编号（小节号 + a/b/c…）→ 图片登记。

    Raises:
        FigurePlacementError: 生成失败或有标记没回填。
    """
    jobs = json.loads((work / "figure-jobs.json").read_text())
    marks = []
    for key in sorted(sections):
        for i, (caption, scene) in enumerate(FIGURE_MARK.findall(sections[key])):
            slot = f"{key}{chr(ord('a') + i)}"
            prompt = IMAGE_STYLE + scene.strip() + IMAGE_TAIL
            jobs[slot] = {"caption": caption.strip()[:_CAPTION_CHARS], "prompt": prompt}
            marks.append((key, slot, caption, scene))
    if not marks:
        return {}
    write_json(work / "figure-jobs.json", jobs)
    results: dict[str, dict[str, Any]] = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=_WORKERS) as pool:
        futures = {
            slot: pool.submit(_render_with_retry, work, slot, event, cache, generator)
            for _, slot, _, _ in marks
        }
        for slot, future in futures.items():
            data = future.result()
            results[slot] = data
            event(
                "生图",
                f"插图 {slot}「{data['caption']}」{_how(data)}",
                ag=_figure_event(slot, data, inline=True),
            )
    placed = {}
    for key, slot, caption, scene in marks:
        data = results[slot]
        asset = f"[IMAGE_ASSET: 素材库/AI生图/{data['filename']} | {data['caption']}]"
        sections[key] = sections[key].replace(f"[FIGURE: {caption} | {scene}]", asset, 1)
        placed[slot] = {**data, "inline": True, "范式": INLINE_STYLE}
    leftover = [k for k, v in sections.items() if FIGURE_MARK.search(v)]
    if leftover:
        raise FigurePlacementError(f"插图标记未全部回填：{leftover}")
    return placed
