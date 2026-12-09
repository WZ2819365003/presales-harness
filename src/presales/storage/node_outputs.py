"""各节点的最终产物原文：从运行目录读出来，按固定编号写进账本 node_outputs 表。

工作台 Tab 2 左边是这棵编号树，右边是选中节点的原文，全部从数据库取：

    一、消化素材   1.1 用户输入  1.2 联网检索  1.3 汇总交底
    二、统稿规划   2.1 规划      2.2 要求分配
    三、写作与配图 3.1… 各节终稿，最后一项是配图
    四、质量闸     4.1… 各章写后检查结论
    五、生成 Word  装配进 Word 的四章正文

只记最终结果，不记过程稿。每次同步按运行整体重建（覆盖式），阶段结束时和收尾时各同步一次。
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from presales.storage.ledger_db import NodeOutput

_CN = "一二三四五六七八九十"  # 章号、批次的中文序数
_CHAPTER = re.compile(r"^##\s+([一二三四五六七八九十])、(.+)$")
_SECTION = re.compile(r"^###\s+(\d)\.(\d)\s+(.+)$")


@dataclass(frozen=True)
class Output:
    """一个节点：编号、父编号、标题、原文（分组节点没有原文）。"""

    node: str
    parent: str | None
    title: str
    text: str | None = None
    source: str | None = None


_FIXED_CARDS = {"1": "intake", "1.1": "input", "1.2": "web", "1.3": "brief", "2.1": "plan",
                "2.2": "allocation", "3": "writing", "4": "gates", "5.1": "word"}  # fmt: skip


def card_of(row: Output) -> str | None:
    """这个节点对应看板上哪张卡片（卡片"详情"按它跳到 Tab 2）。"""
    if row.node in _FIXED_CARDS:
        return _FIXED_CARDS[row.node]
    source = row.source or ""
    if match := re.search(r"section-(\d+)\.json$", source):
        return f"sec:{match[1]}"
    if match := re.search(r"chapter-(\d+)-hooks\.json$", source):
        return f"gate:{match[1]}"
    if "#" in source and source.startswith("workspace/figure-jobs.json"):
        return f"img:{source.split('#', 1)[1]}"
    if row.parent == "3" and row.title == "配图":
        return "figures"
    if row.parent == "3" and (match := re.fullmatch(r"3\.(\d+)", row.node)):
        return f"wave:{match[1]}"
    return None


def _read(path: Path) -> str | None:
    return path.read_text() if path.is_file() else None


def _json(path: Path) -> Any:
    try:
        return json.loads(path.read_text())
    except (FileNotFoundError, ValueError):
        return None


def _outline(run_dir: Path) -> tuple[dict[str, str], dict[str, str]]:
    """大纲里的章名（01 → 现状与建设需求）和节名（11 → 资源现状与证据缺口）。"""
    chapters: dict[str, str] = {}
    sections: dict[str, str] = {}
    text = _read(run_dir / "workspace/project/预处理/大纲.md") or ""
    for line in text.splitlines():
        if match := _CHAPTER.match(line.strip()):
            chapters[f"{_CN.index(match[1]) + 1:02}"] = match[2].strip()
        elif match := _SECTION.match(line.strip()):
            sections[match[1] + match[2]] = match[3].strip()
    return chapters, sections


def _user_input(run_dir: Path) -> Output:
    """用户提交的原话（文本栏）和附件清单；早期运行没有文本栏时用归档原文或交底。"""
    folder = run_dir / "input"
    typed = _read(folder / "文本栏.md")
    attachments = sorted(p.name for p in (folder / "attachments").glob("*") if p.is_file())
    if typed is not None or attachments:
        parts = [typed.strip()] if typed else []
        if attachments:
            parts.append("附件：\n" + "\n".join(f"- {name}" for name in attachments))
        return Output("1.1", "1", "用户输入", "\n\n".join(parts), "input/文本栏.md")
    for name in ("客户原文.md", "原文.md"):
        if (folder / name).is_file():
            return Output("1.1", "1", "用户输入", _read(folder / name), f"input/{name}")
    brief = (_json(run_dir / "status.json") or {}).get("brief")
    return Output("1.1", "1", "用户输入", brief, "status.json")


def _search_log(run_dir: Path) -> tuple[Any, str]:
    """联网检索记录：运行目录 input/ 里的副本；早期运行到原整理单目录找。"""
    copy = run_dir / "input/param-search.json"
    if copy.is_file():
        return _json(copy), "input/param-search.json"
    intake = (_json(run_dir / "input/intake.json") or {}).get("id")
    if intake and re.fullmatch(r"[\w-]+", intake):
        original = run_dir.parent.parent / "intakes" / intake / "work/logs/param-search.json"
        return _json(original), f"intakes/{intake}/work/logs/param-search.json"
    return None, ""


def _pretty(text: Any) -> str:
    """模型回答是一整行 JSON 时按缩进排开（内容不变）。"""
    raw = str(text or "")
    try:
        return json.dumps(json.loads(raw, strict=False), ensure_ascii=False, indent=2)
    except ValueError:
        return raw


def _web_search(run_dir: Path) -> Output:
    first = _intake_search(run_dir)
    refs = _json(run_dir / "workspace/logs/web-refs.json")
    if not isinstance(refs, dict):
        return first
    lines = ["## 大纲后补充检索（公开参考，不是客户数据）", ""]
    lines += ["| 指标 | 数值 | 适用条件 | 来源 |", "|---|---|---|---|"]
    lines += [
        f"| {r['指标']} | {r['数值']}{r['单位']} | {r['适用条件']} | {r['来源']} |"
        for r in refs.get("参考") or []
    ] or ["| — | 没有查到有来源的数 | — | — |"]
    ideas = refs.get("建议测算项") or []
    if ideas:
        lines += ["", "检索建议补充的测算项：", *(f"- {i['项']}：{i['测算方法']}" for i in ideas)]
    failed = [t for t, a in (refs.get("检索") or {}).items() if isinstance(a, str)]
    if failed:
        lines += ["", f"检索失败的方向：{'、'.join(failed)}"]
    text = "\n".join(lines)
    if first.text:
        text = f"{first.text}\n\n{text}"
    return Output("1.2", "1", "联网检索", text, "workspace/logs/web-refs.json")


def _intake_search(run_dir: Path) -> Output:
    log, source = _search_log(run_dir)
    if not isinstance(log, dict):
        return Output("1.2", "1", "联网检索", None)
    if log.get("错误"):
        return Output("1.2", "1", "联网检索", f"检索失败：{log['错误']}", source)
    answer = log.get("回答") or {}
    asked = "、".join(log.get("缺的参数") or []) or "无"
    rows = next((r for r in log.get("处理") or [] if r.get("名称") == "资源清单"), None)
    parts = [
        f"检索的参数：{asked}",
        *([f"资料里没有资源清单，一并检索：{rows['原因']}"] if rows else []),
        "",
        _pretty(answer.get("text")),
    ]
    urls = answer.get("urls") or []
    if urls:
        parts += ["", "引用网页：", *(f"- {u}" for u in urls)]
    return Output("1.2", "1", "联网检索", "\n".join(parts).strip(), source)


def _calc_table(record: Any) -> list[str]:
    """测算项与参数表：计入/未计入、每个参数的取值和出处（大纲确认时可据此提意见）。"""
    if not isinstance(record, dict):
        return []
    lines = [f"## 测算项与参数（{record.get('披露', '')}披露）", ""]
    lines += ["| 测算项 | 结论 | 说明 |", "|---|---|---|"]
    lines += [f"| {r['名称']} | 计入 | {r['表达式']} |" for r in record.get("计入") or []]
    lines += [f"| {r['名称']} | 未计入 | {r['原因']} |" for r in record.get("未计入") or []]
    lines += ["", "| 参数 | 取值 | 单位 | 出处 |", "|---|---|---|---|"]
    lines += [
        f"| {p['标签']} | {p['取值']:g} | {p['单位']} | {p['出处']} |"
        for p in record.get("参数") or []
    ]
    lines += [f"| {p['标签']} | 待补 | — | {p['原因']} |" for p in record.get("待补") or []]
    if not record.get("完整"):
        lines += ["", "必要成本缺数据：成品不出净收益、净现值和回收期。"]
    return [*lines, ""]


def _plan(run_dir: Path) -> tuple[Output, Output]:
    board = _json(run_dir / "workspace/logs/state-board.json") or {}
    plan = board.get("plan") or {}
    outline = _read(run_dir / "workspace/project/预处理/大纲.md")
    lines: list[str] = []
    if outline:
        lines += [outline.strip(), ""]
    config = _json(run_dir / "workspace/project/配置/项目配置.json") or {}
    lines += _calc_table(config.get("测算"))
    if plan.get("要点"):
        lines.append("## 要点")
        for point in plan["要点"]:
            back = "、".join(point.get("指回") or [])
            refer = f"，指回 {back}" if back else ""
            head = f"- {point.get('id', '')} {point.get('内容', '')}"
            lines.append(f"{head}（主述 {point.get('主述', '')}{refer}）")
        lines.append("")
    for key, units in (plan.get("单元") or {}).items():
        lines.append(f"## {key} 节单元")
        lines += [f"- {u.get('标题', '')}：{u.get('覆盖', '')}" for u in units]
        lines.append("")
    first = Output("2.1", "2", "规划", "\n".join(lines).strip() or None,
                   "workspace/logs/state-board.json")  # fmt: skip

    lines = []
    listing = _json(run_dir / "workspace/要求清单.json") or {}
    numbered = [
        r for folder in listing.get("folders") or [] for r in folder.get("requirements") or []
    ]
    owners = plan.get("要求") or {}
    if numbered:
        lines.append("## 客户要求")
        for i, text in enumerate(numbered, 1):
            owner = owners.get(f"R{i}")
            lines.append(f"- R{i} {text}" + (f" → 由 {owner} 节回应" if owner else ""))
        lines.append("")
    for key, section in (plan.get("各节") or {}).items():
        lines.append(f"## {key} 节")
        lines += [f"- 须展开：{item}" for item in section.get("须展开") or []]
        lines += [f"- 不写：{item}" for item in section.get("不写") or []]
        lines.append("")
    second = Output("2.2", "2", "要求分配", "\n".join(lines).strip() or None,
                    "workspace/logs/state-board.json")  # fmt: skip
    return first, second


def _sections(run_dir: Path, names: dict[str, str]) -> list[Output]:
    """各节终稿按写作批次分组：节号第二位是批次（11、21… 第一批，12、22… 第二批）。

    3.1 第一批 → 3.1.1、3.1.2 …；3.2 第二批 → 3.2.1 …
    """
    logs = run_dir / "workspace/logs"
    keys = sorted(
        m[1]
        for p in logs.glob("section-*.json")
        if (m := re.fullmatch(r"section-(\d+)\.json", p.name))
    )
    batches: dict[int, list[str]] = {}
    for key in keys:
        batches.setdefault(int(key[1:]), []).append(key)
    rows = []
    for i, order in enumerate(sorted(batches), 1):
        group = f"3.{i}"
        label = f"第{_CN[order - 1]}批" if 0 < order <= len(_CN) else f"第 {order} 批"
        rows.append(Output(group, "3", label))
        for j, key in enumerate(batches[order], 1):
            body = (_json(logs / f"section-{key}.json") or {}).get("body")
            title = names.get(key) or f"{key} 节"
            source = f"workspace/logs/section-{key}.json"
            rows.append(Output(f"{group}.{j}", group, title, body, source))
    return rows


def _slot_order(slot: str) -> tuple[int, str]:
    digits = re.match(r"\d+", slot)
    return (int(digits[0]) if digits else 0, slot)


def _figures(run_dir: Path, number: int) -> list[Output]:
    """配图一组，每张图一个子节点：图题、提示词、图片文件。"""
    jobs = _json(run_dir / "workspace/figure-jobs.json") or {}
    done = _json(run_dir / "workspace/logs/figures.json") or {}
    if not jobs and not done:
        return []
    group = f"3.{number}"
    rows = [Output(group, "3", "配图")]
    for j, slot in enumerate(sorted(set(jobs) | set(done), key=_slot_order), 1):
        job, image = jobs.get(slot) or {}, done.get(slot) or {}
        caption = image.get("caption") or job.get("caption") or f"图位 {slot}"
        lines = [f"图题：{caption}", f"图位：{slot}"]
        if job.get("prompt"):
            lines.append(f"提示词：{job['prompt']}")
        if image.get("filename"):
            lines.append(f"图片：{image['filename']}")
        source = f"workspace/figure-jobs.json#{slot}"
        rows.append(Output(f"{group}.{j}", group, caption, "\n".join(lines), source))
    return rows


def _gates(run_dir: Path, chapters: dict[str, str]) -> list[Output]:
    logs = run_dir / "workspace/logs"
    rows = []
    for i, path in enumerate(sorted(logs.glob("chapter-*-hooks.json")), 1):
        key = path.name.split("-")[1]
        receipt = _json(path) or {}
        released = receipt.get("released_with")
        verdict = "按初稿放行" if released else "检查通过"
        lines = [f"结论：{verdict}", f"送审稿：{receipt.get('draft', '')}"]
        if released:
            lines += ["", "未通过的原因：", released]
        lines += _section_gates(logs, key)
        title = f"第 {int(key)} 章 {chapters.get(key, '')}".strip()
        rows.append(Output(f"4.{i}", "4", title, "\n".join(lines), f"workspace/logs/{path.name}"))
    return rows


def _section_gates(logs: Path, chapter: str) -> list[str]:
    """本章各节在写作闸的最终结论（检查通过 / 按初稿放行）。"""
    lines = []
    for path in sorted(logs.glob(f"section-{int(chapter)}?.json")):
        record = _json(path) or {}
        key = path.stem.split("-")[1]
        left = record.get("released_with")
        verdict = "按初稿放行" if left else "检查通过"
        lines.append(f"- {key} 节写作检查：{verdict}，第 {record.get('attempt', '?')} 稿")
        lines += [f"  - 遗留：{p}" for p in left or []]
        lines += [f"  - 删去：{r}" for r in record.get("removed") or []]
    return ["", "各节写作检查：", *lines] if lines else []


def _word(run_dir: Path, chapters: dict[str, str]) -> Output | None:
    approved = run_dir / "workspace/project/中间件/已审"
    files = sorted(approved.glob("0*.md")) if approved.is_dir() else []
    if not files:
        return None
    status = _json(run_dir / "status.json") or {}
    head = f"交付文件：交付/{status['filename']}\n\n" if status.get("filename") else ""
    body = "\n\n".join(p.read_text().strip() for p in files)
    return Output("5.1", "5", "装配正文", head + body, "workspace/project/中间件/已审")


def collect(run_dir: Path) -> list[Output]:
    """读运行目录，按固定编号列出全部节点。没产出的节点原文为空。"""
    chapters, names = _outline(run_dir)
    sections = _sections(run_dir, names)
    figures = _figures(run_dir, sum(1 for row in sections if row.parent == "3") + 1)
    word = _word(run_dir, chapters)
    brief = run_dir / "workspace/project/输入/交底.md"
    groups = [
        Output("1", None, "一、消化素材"),
        Output("2", None, "二、统稿规划"),
        Output("3", None, "三、写作与配图"),
        Output("4", None, "四、质量闸"),
        Output("5", None, "五、生成 Word"),
    ]
    rows: Iterable[Output | None] = [
        groups[0],
        _user_input(run_dir),
        _web_search(run_dir),
        Output(
            "1.3",
            "1",
            "汇总交底",
            _read(brief) or (_json(run_dir / "status.json") or {}).get("brief"),
            "workspace/project/输入/交底.md",
        ),  # fmt: skip
        groups[1],
        *_plan(run_dir),
        groups[2],
        *sections,
        *figures,
        groups[3],
        *_gates(run_dir, chapters),
        groups[4],
        word,
    ]
    return [row for row in rows if row is not None]


def sync_outputs(session: Session, run_id: str, run_dir: Path) -> int:
    """把各节点原文写进账本（覆盖本运行的旧行）。调用方负责提交事务。返回行数。"""
    session.execute(delete(NodeOutput).where(NodeOutput.run_id == run_id))
    rows = [
        NodeOutput(
            run_id=run_id,
            node=o.node,
            parent=o.parent,
            position=i,
            title=o.title,
            card=card_of(o),
            text=o.text,
            source=o.source,
            sha256=hashlib.sha256(o.text.encode()).hexdigest() if o.text else None,
        )
        for i, o in enumerate(collect(run_dir))
    ]
    session.add_all(rows)
    return len(rows)


def load_outputs(session: Session, run_id: str) -> list[NodeOutput]:
    """按树的顺序取出本运行的全部节点。"""
    return list(
        session.scalars(
            select(NodeOutput).where(NodeOutput.run_id == run_id).order_by(NodeOutput.position)
        )
    )
