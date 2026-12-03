"""把图放进正文：三个技术图位，以及写作代理用 [FIGURE: 图题 | 画面描述] 标出的插图。

闸门只数插图数量，不判断画面质量（按用户要求）。
"""

from __future__ import annotations

import concurrent.futures
import hashlib
import json
import re
import time
from collections.abc import Callable, Mapping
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
            "kind": "inline" if inline else "technical",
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
    event("生图", f"图位 {slot} 开始生成", ag=run_events.custom("figure.started", {"slot": slot}))
    for attempt in range(len(_RETRY_DELAYS) + 1):
        try:
            return images.render(work, slot, cache, generator=generator)
        except (ImageConnectionError, ConnectionError, TimeoutError) as error:
            if attempt == len(_RETRY_DELAYS):
                _failed(event, slot, error)
                raise FigurePlacementError(f"插图 {slot} 生成失败：{error}") from error
            delay = _RETRY_DELAYS[attempt]
            event("生图重试", f"图位 {slot} 连接失败，{delay} 秒后自动重试。",
                  ag=run_events.custom("figure.retry", {"slot": slot, "delay": delay}))  # fmt: skip
            time.sleep(delay)
        except (images.FigureError, RuntimeError, ValueError) as error:
            _failed(event, slot, error)
            raise FigurePlacementError(f"插图 {slot} 生成失败：{error}") from error
    raise AssertionError("生图重试循环未返回")  # pragma: no cover


def _failed(event: EventFn, slot: str, error: Exception) -> None:
    event(
        "生图",
        f"图位 {slot} 生成失败：{str(error)[:300]}",
        ag=run_events.custom("figure.failed", {"slot": slot, "error": str(error)[:200]}),
    )


_FIGURE_LEAD = re.compile(r"[^。！？\n]*(?:下图|如图|见图|图示|图中)[^。！？\n]*[。！？]?\s*$")


def _remove_mark(text: str, mark: str) -> str:
    """删掉一个图位标记，连同紧挨在它前面、指向这张图的引出句（如“……如下图所示。”）。

    只删引出句不留图，后面若是表格，报告体闸会判“引出句与图表错配”而阻断出件。
    """
    at = text.find(mark)
    if at < 0:
        return text
    before, after = text[:at].rstrip(), text[at + len(mark) :].lstrip("\n")
    lead = _FIGURE_LEAD.search(before)
    if lead:
        before = before[: lead.start()].rstrip()
    if not before:
        return after
    return before + ("\n\n" + after if after else "\n")


def _drop_extra_marks(
    sections: dict[str, str], need: Mapping[str, int], extra: int, event: EventFn
) -> None:
    found = {key: FIGURE_MARK.findall(sections[key]) for key in sorted(sections)}
    capacity = sum(need.values()) + extra
    keep = {key: min(len(marks), need.get(key, 0)) for key, marks in found.items()}
    spare = capacity - sum(keep.values())
    for key, marks in found.items():
        more = min(max(0, spare), len(marks) - keep[key])
        keep[key] += more
        spare -= more
    for key, marks in found.items():
        dropped = marks[keep[key] :]
        if not dropped:
            continue
        for caption, scene in dropped:
            mark = f"[FIGURE: {caption} | {scene}]"
            sections[key] = _remove_mark(sections[key], mark)
        event(
            "配图",
            f"{key} 写了 {len(marks)} 个图位标记，规划 {need.get(key, 0)} 张，"
            f"删掉多出的 {len(dropped)} 个（每张图都要付费）",
            ag=run_events.custom(
                "figures.dropped",
                {
                    "section": key,
                    "marks": len(marks),
                    "kept": keep[key],
                    "planned": need.get(key, 0),
                },
            ),  # fmt: skip
        )


def render_marked(  # noqa: PLR0913 - 限量参数是关键字参数，打包反而难读
    work: Path,
    sections: dict[str, str],
    event: EventFn,
    cache: images.CacheLike,
    *,
    generator: images.ImageGenerator | None = None,
    need: Mapping[str, int] | None = None,
    extra: int = 0,
) -> dict[str, dict[str, Any]]:
    """把各节的插图标记交给生图，并在原位换成图片行（就地修改 sections）。

    need 给出时限制张数（每张图都要付费）：总数最多为规划张数之和加 extra。
    先保证每节自己的规划张数，
    余量再按节号顺序分给多写的标记；超出的标记从正文里删掉，不生成。

    Returns:
        图位编号（小节号 + a/b/c…）→ 图片登记。

    Raises:
        FigurePlacementError: 生成失败或有标记没回填。
    """
    if need is not None:
        _drop_extra_marks(sections, need, extra, event)
    jobs = json.loads((work / "figure-jobs.json").read_text())
    marks = []
    for key in sorted(sections):
        for i, (caption, scene) in enumerate(FIGURE_MARK.findall(sections[key])):
            slot = f"{key}{chr(ord('a') + i)}"
            prompt = IMAGE_STYLE + scene.strip() + IMAGE_TAIL
            jobs[slot] = {"caption": caption.strip()[:_CAPTION_CHARS], "prompt": prompt}
            marks.append((key, slot, caption, scene))
    # 图位清单随定稿正文一起持久化；每个图位记下所在小节和那一版正文的指纹
    declared = [
        {"slot": slot, "section": key, "caption": caption.strip()[:_CAPTION_CHARS],
         "text": hashlib.sha256(sections[key].encode()).hexdigest()[:12]}
        for key, slot, caption, _ in marks
    ]  # fmt: skip
    event(
        "配图",
        f"正文插图 {len(marks)} 张",
        ag=run_events.custom("figures.declared", {"kind": "inline", "slots": declared}),
    )
    if not marks:
        return {}
    write_json(work / "figure-jobs.json", jobs)
    results: dict[str, dict[str, Any]] = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=_WORKERS) as pool:
        futures = {
            pool.submit(_render_with_retry, work, slot, event, cache, generator): slot
            for _, slot, _, _ in marks
        }
        # 按实际完成顺序报告，慢图不压住已经出好的图
        for future in concurrent.futures.as_completed(futures):
            slot = futures[future]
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
