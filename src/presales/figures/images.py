"""生成或取回一个图位的图片：本地占位图、跨项目缓存（同提示词复用）、经 Mac mini 调豆包生图。

配图模式（写在工作区 figure-policy.json）：
* cache-first：同提示词有缓存就复用，没有才生成（默认）；
* cache-only：只用缓存，缺图直接报错，保证不花钱；
* generate：全部重新生成；
* placeholder：画本地占位图，不调用任何接口（开发与离线回放用）。
"""

from __future__ import annotations

import hashlib
import io
import json
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from botocore.exceptions import BotoCoreError, ClientError
from PIL import Image, ImageDraw, ImageFont

from presales.llm import mini_bridge
from presales.storage.files import write_json
from presales.storage.object_store import ObjectNotFoundError, ObjectStore

ImageGenerator = Callable[[str], tuple[bytes, dict[str, Any]]]

MODES = ("cache-first", "cache-only", "generate", "placeholder")
DEFAULT_MODE = "cache-first"
_PLACEHOLDER_SIZE = (1600, 900)
_PLACEHOLDER_FONTS = (
    "/System/Library/Fonts/PingFang.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
)
_PNG = b"\x89PNG\r\n\x1a\n"
_JPEG = b"\xff\xd8\xff"
_CAPTION_CHARS = 28


class FigureError(RuntimeError):
    """图位不能生成（未批准、只用缓存却缺图、格式不支持）。"""


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def placeholder_png(caption: str, slot: str) -> bytes:
    """开发用占位图：浅灰底，写图位与图题。不调用任何接口，结果可复现。"""
    image = Image.new("RGB", _PLACEHOLDER_SIZE, (236, 240, 236))
    draw = ImageDraw.Draw(image)
    font: Any = ImageFont.load_default()
    for path in _PLACEHOLDER_FONTS:
        try:
            font = ImageFont.truetype(path, 56)
            break
        except OSError:
            continue
    draw.rectangle((40, 40, 1560, 860), outline=(120, 150, 130), width=6)
    draw.text((100, 380), f"示意图占位 {slot}", fill=(60, 80, 70), font=font)
    draw.text((100, 480), caption[:_CAPTION_CHARS], fill=(60, 80, 70), font=font)
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def policy(work: Path) -> str:
    """本轮的配图模式。"""
    path = work / "figure-policy.json"
    mode = json.loads(path.read_text()).get("mode") if path.is_file() else DEFAULT_MODE
    return mode if mode in MODES else DEFAULT_MODE


REMOTE_PREFIX = "cache/images/"
_REMOTE_ERRORS = (BotoCoreError, ClientError, ObjectNotFoundError, OSError, ValueError)


@dataclass(frozen=True)
class ImageCache:
    """跨运行图片缓存，两级：本机目录在前，对象存储在后（可选）。

    远端命中时顺手拷回本机；新图两边都存。远端出错一律当作没命中，不让一轮运行因缓存失败。
    """

    local: Path
    remote: ObjectStore | None = None


CacheLike = Path | ImageCache


def _as_cache(cache: CacheLike) -> ImageCache:
    return cache if isinstance(cache, ImageCache) else ImageCache(cache)


def _local_hit(folder: Path, key: str) -> tuple[Path, dict[str, Any]] | None:
    meta_path = folder / f"{key}.json"
    if not meta_path.is_file():
        return None
    meta = json.loads(meta_path.read_text())
    image = folder / meta["cache_file"]
    if not image.is_file() or _sha(image.read_bytes()) != meta["sha256"]:
        return None
    return image, meta


def _pull_remote(cache: ImageCache, key: str) -> None:
    """远端有就拷回本机（核验哈希后才落盘）。"""
    if cache.remote is None:
        return
    try:
        meta = json.loads(cache.remote.get(f"{REMOTE_PREFIX}{key}.json"))
        data = cache.remote.get(REMOTE_PREFIX + meta["cache_file"])
    except _REMOTE_ERRORS:
        return
    if _sha(data) != meta.get("sha256"):
        return
    cache.local.mkdir(parents=True, exist_ok=True)
    (cache.local / meta["cache_file"]).write_bytes(data)
    write_json(cache.local / f"{key}.json", meta)


def cached(cache: CacheLike, prompt: str) -> tuple[Path, dict[str, Any]] | None:
    """缓存里同提示词的图（按哈希核验完整），没有时返回 None。"""
    store = _as_cache(cache)
    key = _sha(prompt.encode())
    hit = _local_hit(store.local, key)
    if hit is None:
        _pull_remote(store, key)
        hit = _local_hit(store.local, key)
    return hit


def remember(cache: CacheLike, prompt: str, data: bytes, meta: dict[str, Any]) -> None:
    """把新生成的图存进缓存（本机，以及配置了的对象存储）。"""
    store = _as_cache(cache)
    store.local.mkdir(parents=True, exist_ok=True)
    key = _sha(prompt.encode())
    suffix = meta["suffix"]
    (store.local / f"{key}{suffix}").write_bytes(data)
    stored = {k: v for k, v in meta.items() if k != "suffix"}
    record = {**stored, "cache_file": f"{key}{suffix}", "sha256": _sha(data)}
    write_json(store.local / f"{key}.json", record)
    if store.remote is None:
        return
    try:
        store.remote.put(f"{REMOTE_PREFIX}{key}{suffix}", data, "image/" + suffix[1:])
        body = json.dumps(record, ensure_ascii=False).encode()
        store.remote.put(f"{REMOTE_PREFIX}{key}.json", body, "application/json")
    except _REMOTE_ERRORS:
        return


def _image_suffix(data: bytes) -> str:
    if data.startswith(_PNG):
        return ".png"
    if data.startswith(_JPEG):
        return ".jpg"
    raise FigureError("豆包返回的图像格式不受支持。")


def _reuse_record(
    dest: Path, record: Path, fingerprint: str, caption: str, mode: str
) -> dict[str, Any] | None:
    if not record.is_file():
        return None
    old = json.loads(record.read_text())
    if bool(old.get("placeholder")) != (mode == "placeholder") or old.get("caption") != caption:
        return None
    if mode == "generate" and old.get("figure_mode") != "generate":
        return None
    path = dest / old["filename"]
    if (
        path.is_file()
        and old["prompt_sha256"] == fingerprint
        and old["sha256"] == _sha(path.read_bytes())
    ):
        return old
    return None


def _obtain(
    slot: str, task: dict[str, str], mode: str, cache: CacheLike, generator: ImageGenerator
) -> tuple[bytes, dict[str, Any]]:
    """按模式取得图片字节与元数据（元数据含 suffix）。"""
    if mode == "placeholder":
        data = placeholder_png(task["caption"], slot)
        return data, {
            "model": "本地占位图",
            "request_id": "",
            "placeholder": True,
            "suffix": ".png",
        }
    hit = cached(cache, task["prompt"]) if mode != "generate" else None
    if hit:
        image, cache_meta = hit
        meta = {k: v for k, v in cache_meta.items() if k not in ("cache_file", "sha256")}
        return image.read_bytes(), {**meta, "reused_from_cache": True, "suffix": image.suffix}
    if mode == "cache-only":
        raise FigureError(
            f"图位 {slot} 在缓存中没有同提示词的图，当前为只用缓存模式，不调用豆包生图。"
        )
    data, meta = generator(task["prompt"])
    meta = {**meta, "suffix": _image_suffix(data)}
    remember(cache, task["prompt"], data, meta)
    return data, meta


def render(
    work: Path, slot: str, cache: CacheLike, *, generator: ImageGenerator | None = None
) -> dict[str, Any]:
    """生成或取回一个已批准图位的图片，存进素材库并登记。

    Args:
        work: 工作区（figure-jobs.json 里登记了图位的图题与提示词）。
        slot: 图位编号。
        cache: 跨项目图片缓存目录。
        generator: 本机生图连接，为空时使用 Mini。

    Returns:
        图片登记：图题、文件名、哈希、来源模型与调用编号等。

    Raises:
        FigureError: 图位未批准、只用缓存却缺图、格式不支持。
    """
    plan = json.loads((work / "figure-jobs.json").read_text())
    if slot not in plan:
        raise FigureError(f"图位 {slot} 未批准。")
    task = plan[slot]
    dest = work / "project/素材库/AI生图"
    dest.mkdir(parents=True, exist_ok=True)
    record = dest / f"fig{slot}.json"
    fingerprint = _sha(task["prompt"].encode())
    mode = policy(work)
    reused = _reuse_record(dest, record, fingerprint, task["caption"], mode)
    if reused is not None:
        return {**reused, "reused_from_run": True}
    data, meta = _obtain(slot, task, mode, cache, generator or mini_bridge.generate_image)
    suffix = meta.pop("suffix")
    output = dest / f"fig{slot}{suffix}"
    temporary = output.with_suffix(".partial")
    temporary.write_bytes(data)
    temporary.replace(output)
    result = {
        **meta,
        "slot": slot,
        "caption": task["caption"],
        "filename": output.name,
        "sha256": _sha(data),
        "prompt_sha256": fingerprint,
        "figure_mode": mode,
    }
    write_json(record, result)
    return result
