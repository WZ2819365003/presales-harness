"""用火山引擎托管的 OpenViking 代替自建资料库（对照实验用的资料用法 context_mode=openviking）。

和自建资料库同一个接口（writer_brief / planner_brief），
规划和写作不用知道背后是哪一种：
- 把这一轮的原件（附件 + 文本栏）上传到 viking://resources/presales/<运行编号>/，
  由 OpenViking 生成各层摘要；
- 规划看 OpenViking 的总览和各资料概览；
- 写作通过 MCP 用 OpenViking 的只读检索工具（find / search / grep / read …）按需翻查。
同一份原件已上传过就复用（续跑不重传）。具体要求仍在本地从原文列（和自建资料库对照时口径一致）。
"""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from presales.agents.context import RunContext
from presales.domain import run_events as ag
from presales.llm.openviking import SERVER, Viking
from presales.storage.files import read_json, write_json

ROOT = "viking://resources/presales/"
MANIFEST = "openviking.json"
STEP = "library"


@dataclass(frozen=True)
class VikingShelf:
    """上传到 OpenViking 的这一轮资料。"""

    target: str
    overview: str
    folders: list[dict[str, str]]
    """每份资料：uri、abstract、overview。"""
    reused: bool

    def writer_brief(self) -> str:
        """写作用的交底：OpenViking 的总览 + 资料清单 + 怎么检索。"""
        listing = "\n".join(f"- {f['uri']}：{f['abstract'][:160]}" for f in self.folders)
        return (
            f"客户资料都在 OpenViking 里（{self.target}），只能用 {SERVER} 的只读工具查：\n"
            f"- {SERVER}_find / {SERVER}_search：按意思检索，target_uri 填 {self.target}；\n"
            f"- {SERVER}_grep：按关键词在原文里搜，uri 填 {self.target}；\n"
            f"- {SERVER}_read：读某个文件的原文。\n"
            "写这一节之前必须先检索资料，不能只凭下面的总览动笔：\n"
            "1. 按本节的规划要点检索相关资料；\n"
            "2. 本节要写的数字、门槛、日期、约束和客户原话，到原文里核对后再写；\n"
            "3. 资料里有、和本节相关的具体事实（数字、日期、限制条件、客户的明确要求）要写进去，"
            "不要只写泛泛的原则。\n"
            "写进方案的数字以原文为准。检索过程不要写进正文，最后只输出本节正文。\n\n"
            f"## 资料总览\n{self.overview}\n\n## 资料清单\n{listing}"
        )

    def planner_brief(self) -> str:
        """规划用：总览 + 各资料概览。"""
        parts = [f"## 资料总览\n{self.overview}"]
        parts += [f"## {f['uri']}\n{f['overview']}" for f in self.folders]
        return "\n\n".join(parts)


def source_files(input_dir: Path) -> list[Path]:
    """这一轮的原件：附件 + 文本栏。"""
    files = (
        sorted((input_dir / "attachments").glob("*"))
        if (input_dir / "attachments").is_dir()
        else []
    )
    text = input_dir / "文本栏.md"
    return [f for f in files if f.is_file()] + ([text] if text.is_file() else [])


def build(ctx: RunContext, viking: Viking, run_id: str, files: Sequence[Path]) -> VikingShelf:
    """上传原件、等 OpenViking 分层，读回总览和各资料概览。

    Raises:
        VikingError: 上传或处理失败。
    """
    target = f"{ROOT}{run_id}/"
    digest = hashlib.sha256()
    for f in files:
        digest.update(f.name.encode() + b"\0" + f.read_bytes())
    fingerprint = digest.hexdigest()
    manifest = ctx.work / MANIFEST
    saved = read_json(manifest) if manifest.is_file() else {}
    reused = saved.get("fingerprint") == fingerprint and saved.get("target") == target
    if not reused:
        ctx.event("资料库", f"上传 {len(files)} 份资料到 OpenViking", ag=ag.step_started(STEP))
        viking.delete(target)  # 上次半途而废的残留
        for f in files:
            viking.add_file(f.name, f.read_bytes(), target)
        write_json(manifest, {"fingerprint": fingerprint, "target": target})
    folders = [{**f, "overview": viking.overview(f["uri"])} for f in viking.folders(target)]
    shelf = VikingShelf(target, viking.overview(target), folders, reused)
    how = "复用已上传的资料" if reused else f"上传 {len(files)} 份"
    ctx.event(
        "资料库",
        f"OpenViking 资料 {len(folders)} 份（{how}）",
        ag=ag.step_finished(
            STEP, folders=len(folders), calls=0, reused=reused, mode="openviking"
        ),  # fmt: skip
    )
    return shelf
