"""资料库：把客户的全部资料整理成三层，写作代理按需往下翻（借鉴 OpenViking 的分层上下文）。

资料多了以后不能整份塞给写作模型，整理成一份要点又会丢细节。这里照 OpenViking 的做法：
每份资料一个目录，目录里三层文件，写作时先看总览，需要再打开概览，还要细节再搜原文。

    资料库/
      摘要.md   概览.md                ← 整个资料包：一句话、总览
                                         （项目全貌、各资料在哪、关键数字速查）
      01-调研纪要/
        摘要.md                        ← L0：一句话，这份资料是什么、对写方案有什么用
        概览.md                        ← L1：按主题的要点，保留数字、条件、客户原话，标注块号
        原文-01.md  原文-02.md …       ← L2：原文，一字不改，按块号分段

和 OpenViking 一样：
- 三层在写入时一次生成，自底向上（大文件先分段概括 → 目录 → 整个资料库），由模型生成；
- 摘要、概览只在目录一级，文件的要点汇进所在目录的概览；
- 用哪一层由代理自己决定：摘要判断相关不相关，概览用来计划，原文需要时再读。

不同之处：文件名用 摘要.md / 概览.md 而不是隐藏的 .abstract.md / .overview.md
（代理的列目录工具常跳过隐藏文件）；不做向量检索——资料包是一个项目的规模，
代理用 read / grep 直接翻就够了（OpenViking 最新文档也去掉了递归检索）。

生成好的资料库按输入指纹复用：续跑、重跑同一份资料不再花钱。
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from presales.agents.context import RunContext
from presales.domain import messages
from presales.domain import run_events as ag
from presales.intake.models import Block
from presales.storage.files import read_json, write_json

FOLDER = "资料库"
ABSTRACT = "摘要.md"
OVERVIEW = "概览.md"
STEP = "library"
SESSION_PREFIX = "lib"
MAX_SESSIONS = 24
"""整理资料库最多开的会话数（每次整理一个目录用一个新会话，互不干扰）。"""

_OPTIONAL = frozenset({"要求"})
REQUIREMENTS_PER_FOLDER = 8
"""每份资料最多列几条具体要求（交给规划逐条分配）。"""
MANIFEST_VERSION = 2
"""资料库格式版本：加了“要求”之后旧资料库要重建。"""
PART_CHARS = 15_000
"""原文分段的大小；一个目录的原文超过两段时先分段概括，再汇总成目录概览。"""
ABSTRACT_CHARS = 200
OVERVIEW_CHARS = 4_000
_ATTEMPTS = 2
_JSON = re.compile(r"\{.*\}", re.S)
_UNSAFE = re.compile(r"[\\/:*?\"<>|\s]+")

_PART_FIELDS = {"概要": "这一段的要点，不超过 1500 字，保留数字、条件、原话并标注块号"}
_FOLDER_FIELDS = {
    "摘要": f"一句话，不超过 {ABSTRACT_CHARS // 2} 字：这份资料是什么、写方案时用它查什么",
    "概览": (
        f"按主题分小标题的要点，不超过 {OVERVIEW_CHARS - 1000} 字；"
        "数字、单位、日期、条件、客户原话照抄并标注块号，如 [S012]；前后不一致的说法都写出并注明"
    ),
    "要求": (
        f"列表，最多 {REQUIREMENTS_PER_FOLDER} 条：这份资料里客户或甲方提出的具体要求、限制和条件"
        "（会影响方案怎么写或怎么做的那种，例如必须满足的指标、不允许的做法、商务条件、时间安排），"
        "每条不超过 60 字，数字照抄并标注块号；没有就给空列表"
    ),
}
_ROOT_FIELDS = {
    "摘要": "一句话：这是哪个客户、什么项目、要解决什么问题",
    "概览": (
        f"整个资料包的总览，不超过 {OVERVIEW_CHARS - 1000} 字：项目全貌；客户要什么、顾虑什么；"
        "关键数字速查（照抄并标注块号）；哪类信息在哪份资料里（写目录名）；资料之间不一致的地方"
    ),
}

LIBRARIAN_SYSTEM = (
    "你是售前方案团队的资料整理员。你把客户提供的资料整理成写作同事能快速查找的要点。"
    "只依据给你的资料，不补充资料里没有的信息；数字、单位、日期、条件、客户原话一律照抄并标注块号；"
    "资料里前后说法不一致（例如先估算后修正）时两种都写出来并注明哪个是后来的。只输出 JSON。"
)


class LibraryError(RuntimeError):
    """资料库整理失败（模型连续给不出合格的 JSON）。"""


@dataclass(frozen=True)
class Library:
    """整理好的资料库。"""

    root: Path
    folders: list[dict[str, Any]]
    """每个目录：path（相对工作区）、name、abstract、requirements（具体要求列表）。"""
    overview: str
    """整个资料包的总览。"""
    reused: bool

    @property
    def requirements(self) -> list[dict[str, str]]:
        """全部资料里的具体要求，编号 R1、R2……（交给规划逐条分配到小节）。"""
        return number_requirements(self.folders)

    def writer_brief(self) -> str:
        """写作用的交底：总览 + 目录清单 + 怎么往下翻。"""
        listing = "\n".join(f"- {f['path']}/：{f['abstract']}" for f in self.folders)
        return (
            f"客户资料都在工作区的 {FOLDER}/ 目录里（只读），分三层：下面的总览和目录清单；"
            f"每份资料的要点 {FOLDER}/<目录>/{OVERVIEW}；原文 {FOLDER}/<目录>/原文-NN.md。\n"
            "写这一节之前必须先翻查资料，不能只凭下面的总览动笔：\n"
            "1. 按本节的规划要点，从目录清单里挑出相关的 1–3 份资料，"
            f"用 read 打开它们的 {OVERVIEW}；\n"
            "2. 本节要写的数字、门槛、日期、约束和客户原话，用 grep 在 "
            f"{FOLDER}/ 里搜关键词，到原文里核对后再写；\n"
            "3. 资料里有、和本节相关的具体事实"
            "（数字、日期、限制条件、客户的明确要求）要写进去，"
            "不要只写泛泛的原则。\n"
            f"写进方案的数字以原文为准。只读 {FOLDER}/ 里的文件，不要读写其他文件；"
            "翻查过程不要写进正文，最后只输出本节正文。\n\n"
            f"## 资料总览\n{self.overview}\n\n## 目录\n{listing}"
        )

    def planner_brief(self) -> str:
        """规划用：总览 + 各目录概览（规划没有工具，一次给全要点）。"""
        parts = [f"## 资料总览\n{self.overview}"]
        for folder in self.folders:
            text = (self.root.parent / folder["path"] / OVERVIEW).read_text()
            parts.append(f"## {folder['name']}\n{text}")
        return "\n\n".join(parts)


def total_chars(blocks: Sequence[Block]) -> int:
    """资料原文总字数。"""
    return sum(len(b.text) for b in blocks)


def load_blocks(input_dir: Path) -> list[Block]:
    """运行目录 input/intake.json 里的全部提取块（附件输入才有）。"""
    path = input_dir / "intake.json"
    if not path.is_file():
        return []
    return [Block.model_validate(b) for b in read_json(path).get("blocks") or []]


def wanted(mode: str, blocks: Sequence[Block], limit: int) -> bool:
    """这一轮用不用资料库。

    Args:
        mode: library（总用）、full（不用，整份原文）、auto（资料超过整理上限才用）。
        blocks: 全部提取块。
        limit: 整理上限（intake.max_context_chars）；超过它，现行做法只能给降层后的原文。
    """
    if not blocks or mode in ("full", "openviking"):
        return False
    return mode == "library" or total_chars(blocks) > limit


def build(ctx: RunContext, blocks: Sequence[Block], roles: Mapping[str, str]) -> Library:
    """整理资料库（同一份资料已整理过就直接复用）。

    Raises:
        LibraryError: 某次整理连续给不出合格的 JSON。
    """
    root = ctx.work / FOLDER
    fingerprint = _fingerprint(blocks, roles)
    manifest = root / "manifest.json"
    saved = read_json(manifest) if manifest.is_file() else {}
    if saved.get("fingerprint") == fingerprint and saved.get("version") == MANIFEST_VERSION:
        library = Library(root, saved["folders"], (root / OVERVIEW).read_text(), reused=True)
        _announce(ctx, library, blocks, calls=0)
        return library
    ctx.event("资料库", f"整理资料库：{len(blocks)} 个原文块", ag=ag.step_started(STEP))
    root.mkdir(parents=True, exist_ok=True)
    calls = _Counter()
    folders = []
    for index, (name, group) in enumerate(_by_file(blocks).items(), start=1):
        folder = root / f"{index:02}-{_safe(name)}"
        folders.append(_build_folder(ctx, folder, name, roles.get(name, "其他"), group, calls))
    overview = _build_root(ctx, root, folders, calls)
    write_json(manifest, {"fingerprint": fingerprint, "version": MANIFEST_VERSION,
                          "folders": folders})  # fmt: skip
    library = Library(root, folders, overview, reused=False)
    _announce(ctx, library, blocks, calls=calls.n)
    return library


# ---- 内部 --------------------------------------------------------------------


class _Counter:
    def __init__(self) -> None:
        self.n = 0

    def next(self) -> int:
        self.n += 1
        return self.n


def _fingerprint(blocks: Sequence[Block], roles: Mapping[str, str]) -> str:
    payload = json.dumps([[b.id, b.file, b.text] for b in blocks] + [sorted(roles.items())],
                         ensure_ascii=False)  # fmt: skip
    return hashlib.sha256(payload.encode()).hexdigest()


def _by_file(blocks: Sequence[Block]) -> dict[str, list[Block]]:
    groups: dict[str, list[Block]] = {}
    for block in blocks:
        groups.setdefault(block.file, []).append(block)
    return groups


def _safe(name: str) -> str:
    stem = name.rsplit(".", 1)[0] if "." in name else name
    return _UNSAFE.sub("-", stem).strip("-")[:40] or "资料"


def _render(blocks: Sequence[Block]) -> str:
    return "\n\n".join(f"## {b.id} · {b.locator}\n{b.text}" for b in blocks)


def _parts(blocks: Sequence[Block]) -> list[list[Block]]:
    parts: list[list[Block]] = [[]]
    size = 0
    for block in blocks:
        if parts[-1] and size + len(block.text) > PART_CHARS:
            parts.append([])
            size = 0
        parts[-1].append(block)
        size += len(block.text)
    return parts


def _build_folder(  # noqa: PLR0913 - 目录整理需要这几样
    ctx: RunContext,
    folder: Path,
    name: str,
    role: str,
    blocks: Sequence[Block],
    calls: _Counter,
) -> dict[str, str]:
    folder.mkdir(parents=True, exist_ok=True)
    parts = _parts(blocks)
    for i, part in enumerate(parts, start=1):
        (folder / f"原文-{i:02}.md").write_text(f"# {name}（第 {i} 段）\n\n{_render(part)}\n")
    head = f"资料名称：{name}\n资料角色：{role}\n"
    if len(parts) <= 2:  # noqa: PLR2004 - 两段以内直接整份概括
        material = _render(blocks)
    else:
        # 大文件自底向上：先逐段概括，再汇总成目录概览
        summaries = []
        for i, part in enumerate(parts, start=1):
            text = head + f"这是第 {i}/{len(parts)} 段原文：\n\n" + _render(part)
            value = _ask(ctx, calls, "分段", text, _PART_FIELDS)
            summaries.append(f"### 第 {i} 段（{folder.name}/原文-{i:02}.md）\n{value['概要']}")
        material = "各段概要：\n\n" + "\n\n".join(summaries)
    value = _ask(ctx, calls, "目录", head + "\n" + material, _FOLDER_FIELDS)
    abstract = value["摘要"].strip()[:ABSTRACT_CHARS]
    requirements = _requirements(value["要求"])
    (folder / "要求.md").write_text("".join(f"- {r}\n" for r in requirements) or "（无）\n")
    (folder / ABSTRACT).write_text(abstract + "\n")
    (folder / OVERVIEW).write_text(value["概览"].strip()[:OVERVIEW_CHARS] + "\n")
    return {"path": f"{FOLDER}/{folder.name}", "name": name, "abstract": abstract,
            "requirements": requirements}  # fmt: skip


def _build_root(
    ctx: RunContext, root: Path, folders: Sequence[dict[str, str]], calls: _Counter
) -> str:
    material = "\n\n".join(
        f"## {f['name']}（{f['path']}/）\n摘要：{f['abstract']}\n\n"
        + (root.parent / f["path"] / OVERVIEW).read_text()
        for f in folders
    )
    prompt = "下面是一个客户资料包里各份资料的摘要和概览：\n\n" + material
    value = _ask(ctx, calls, "总览", prompt, _ROOT_FIELDS)
    (root / ABSTRACT).write_text(value["摘要"].strip()[:ABSTRACT_CHARS] + "\n")
    overview = value["概览"].strip()[:OVERVIEW_CHARS]
    (root / OVERVIEW).write_text(overview + "\n")
    return overview


def _ask(
    ctx: RunContext, calls: _Counter, what: str, material: str, fields: Mapping[str, str]
) -> dict[str, str]:
    """一次整理调用：每次用新会话（互不干扰），输出 JSON，字段不全就重试一次。"""
    spec = "\n".join(f'- "{k}"：{v}' for k, v in fields.items())
    prompt = f"{material}\n\n只输出一个 JSON 对象，字段：\n{spec}"
    n = calls.next()
    session = f"{SESSION_PREFIX}{n}"
    for attempt in range(1, _ATTEMPTS + 1):
        reply, _ = ctx.sessions.ask(session, f"资料库-{what}-{n}-{attempt}",
                                    {messages.HEAD: prompt}, agent="librarian")  # fmt: skip
        value = _parse(reply, fields)
        if value is not None:
            return value
        prompt = f"上一次的输出不是合格的 JSON 或缺字段。重新只输出 JSON，字段：\n{spec}"
    raise LibraryError(f"资料库整理（{what}）连续 {_ATTEMPTS} 次没有给出合格的 JSON。")


def _parse(reply: str, fields: Mapping[str, str]) -> dict[str, str] | None:
    """取出 JSON 并把每个字段变成文字。

    模型常把概览写成“主题 → 要点列表”的对象而不是一段文字；内容一样好用，转成 Markdown 即可。
    """
    found = _JSON.search(reply)
    if not found:
        return None
    try:
        value = json.loads(found.group(0), strict=False)
    except ValueError:
        return None
    if not isinstance(value, dict):
        return None
    out = {k: _as_text(value.get(k)).strip() for k in fields}
    # “要求”可以为空（这份资料里没有具体要求），其余字段必须有内容
    return out if all(v for k, v in out.items() if k not in _OPTIONAL) else None


def _requirements(text: str) -> list[str]:
    """“要求”字段（已转成 “- …” 行）→ 列表；“无”、空行去掉，最多 REQUIREMENTS_PER_FOLDER 条。"""
    rows = [line.strip().lstrip("-•*").strip() for line in text.splitlines()]
    rows = [r[:80] for r in rows if r and r not in ("无", "（无）", "没有")]
    return rows[:REQUIREMENTS_PER_FOLDER]


def _as_text(value: Any, depth: int = 0) -> str:
    """字符串原样；对象的键当小标题、值逐层展开；列表一项一行。"""
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return "\n".join(
            f"- {_as_text(v, depth + 1).strip()}" for v in value if v not in (None, "")
        )
    if isinstance(value, dict):
        mark = "#" * min(3 + depth, 6)
        return "\n\n".join(
            f"{mark} {k}\n{_as_text(v, depth + 1).strip()}" for k, v in value.items()
        )
    return "" if value is None else str(value)


REQUIREMENTS_FILE = "要求清单.json"


def number_requirements(folders: Sequence[Mapping[str, Any]]) -> list[dict[str, str]]:
    """各资料的具体要求汇成一张表，编号 R1、R2……（交给规划逐条分配到小节）。"""
    rows: list[dict[str, str]] = []
    for folder in folders:
        for text in folder.get("requirements") or []:
            rows.append({"id": f"R{len(rows) + 1}", "text": text, "source": folder["name"]})
    return rows


def extract_requirements(
    ctx: RunContext, blocks: Sequence[Block], roles: Mapping[str, str]
) -> list[dict[str, str]]:
    """资料不多、不建资料库时：逐份资料读原文，只列具体要求（同一份资料已列过就复用）。

    和资料库里的“要求”同一个口径、同样编号，规划照样逐条分配到小节。
    """
    path = ctx.work / REQUIREMENTS_FILE
    fingerprint = _fingerprint(blocks, roles)
    saved = read_json(path) if path.is_file() else {}
    if saved.get("fingerprint") == fingerprint and saved.get("version") == MANIFEST_VERSION:
        rows = number_requirements(saved["folders"])
        _announce_requirements(ctx, rows, calls=0, reused=True)
        return rows
    ctx.event("资料整理", "逐份资料列出具体要求", ag=ag.step_started(STEP))
    calls = _Counter()
    folders = []
    fields = {"要求": _FOLDER_FIELDS["要求"]}
    for name, group in _by_file(blocks).items():
        head = f"资料名称：{name}\n资料角色：{roles.get(name, '其他')}\n\n"
        items: list[str] = []
        for part in _parts(group):
            items += _requirements(_ask(ctx, calls, "要求", head + _render(part), fields)["要求"])
        unique = list(dict.fromkeys(items))  # 分段列出时可能重复
        folders.append({"name": name, "requirements": unique[:REQUIREMENTS_PER_FOLDER]})
    write_json(path, {"fingerprint": fingerprint, "version": MANIFEST_VERSION, "folders": folders})
    rows = number_requirements(folders)
    _announce_requirements(ctx, rows, calls=calls.n, reused=False)
    return rows


def _announce_requirements(
    ctx: RunContext, rows: Sequence[Mapping[str, str]], *, calls: int, reused: bool
) -> None:
    how = "复用已列出的清单" if reused else f"整理 {calls} 次"
    ctx.event(
        "资料整理",
        f"从原文列出具体要求 {len(rows)} 条（{how}）",
        ag=ag.step_finished(
            STEP, mode="requirements", requirements=len(rows), calls=calls, reused=reused
        ),  # fmt: skip
    )


def _announce(ctx: RunContext, library: Library, blocks: Sequence[Block], *, calls: int) -> None:
    how = "复用已整理的资料库" if library.reused else f"整理 {calls} 次"
    ctx.event(
        "资料库",
        f"资料库 {len(library.folders)} 份资料、原文 {total_chars(blocks)} 字（{how}）",
        ag=ag.step_finished(
            STEP,
            folders=len(library.folders),
            chars=total_chars(blocks),
            calls=calls,
            reused=library.reused,
            requirements=len(library.requirements),
        ),  # fmt: skip
    )
