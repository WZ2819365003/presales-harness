#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""按「块名关键词 + 块型」从写法样板库召回 top-3，产出可审计的写法提炼卡。

**刻意不引入向量库**：排序只用关键词重叠与结构特征（段数 / 有没有表 / 有没有图），
每一条召回都能被复现、被人工推翻。哪个词命中了、结构分怎么来的，卡片里逐条写明。

**它和 `fetch_reference.py` 的分工**：
- `fetch_reference` 是**定点取料**——你已经知道要照哪一节，把那一节整段拿来。
- `retrieve_format_reference` 是**按块型找料**——你只知道这一块是块型几、叫什么名字，
  由它到 `assets/写法样板库/` 里挑三个最贴的 approved 样板，并把「段落节奏 / 总分方式 /
  表放在第几步 / 图插在哪」提炼成一张卡，连原文一起写进 `中间件/retrieval_log/<块ID>.md`。

用法：
  python3 lib/scripts/retrieve_format_reference.py "数据采集 字段清单" --block-type 块型05_能力单元实施块
  python3 lib/scripts/retrieve_format_reference.py "实施进度 阶段" --block-type 块型10 --with-table --task-id 5.8 --write
  python3 lib/scripts/retrieve_format_reference.py "风险" --any-block --limit 5
"""
from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _paths import DATA_ROOT, HARNESS_ROOT, project_dir  # noqa: E402

SAMPLE_ROOT = HARNESS_ROOT / "assets" / "写法样板库"
STOPWORDS = {"方案", "系统", "平台", "项目", "建设", "管理", "服务", "功能", "设计", "实施"}
SAME_BLOCK_BONUS = 24
STRUCT_BONUS = 5


@dataclass
class Sample:
    path: Path
    block_dir: str
    meta: dict[str, str]
    borrow: list[str]
    forbid: list[str]
    body: str
    approved: bool = True
    tags: list[str] = field(default_factory=list)

    @property
    def title(self) -> str:
        return self.path.stem.split("_", 1)[-1]

    @property
    def rhythm(self) -> str:
        return self.meta.get("节奏", "")

    @property
    def counts(self) -> tuple[int, int, int, int]:
        match = re.search(r"(\d+)字 / (\d+)段 / (\d+)图 / (\d+)表", self.meta.get("体量", ""))
        return tuple(int(g) for g in match.groups()) if match else (0, 0, 0, 0)  # type: ignore[return-value]


def parse_sample(path: Path) -> Sample | None:
    text = path.read_text(encoding="utf-8")
    if not text.startswith("---"):
        return None
    _, front, body = text.split("---", 2)
    meta: dict[str, str] = {}
    borrow: list[str] = []
    forbid: list[str] = []
    bucket: list[str] | None = None
    for line in front.splitlines():
        if not line.strip():
            continue
        if line.startswith("  - ") and bucket is not None:
            bucket.append(line[4:].strip())
            continue
        key, _, value = line.partition(":")
        key, value = key.strip(), value.strip()
        if key == "可借":
            bucket = borrow
        elif key == "不可借":
            bucket = forbid
        else:
            bucket = None
            meta[key] = value
    return Sample(path=path, block_dir=path.parent.name, meta=meta, borrow=borrow,
                  forbid=forbid, body=body.strip(),
                  approved=meta.get("sample_status") == "approved")


def collect_samples(sample_root: Path = SAMPLE_ROOT) -> list[Sample]:
    samples: list[Sample] = []
    for path in sorted(sample_root.glob("*/*.md")):
        if path.name.startswith("_"):
            continue
        sample = parse_sample(path)
        if sample and sample.approved:
            samples.append(sample)
    return samples


def tokenize(text: str) -> set[str]:
    terms: set[str] = set()
    for part in re.findall(r"[A-Za-z0-9_]+|[一-鿿]+", text):
        if re.fullmatch(r"[A-Za-z0-9_]+", part):
            if len(part) > 1:
                terms.add(part.lower())
            continue
        if len(part) <= 4:
            terms.add(part)
        for size in (2, 3, 4):
            for i in range(max(0, len(part) - size + 1)):
                terms.add(part[i:i + size])
    return {t for t in terms if len(t) > 1 and t not in STOPWORDS}


@dataclass
class Ranked:
    sample: Sample
    score: int
    matched: tuple[str, ...]
    reasons: list[str]


def rank(query: str, samples: list[Sample], block_type: str | None, *,
         want_table: bool = False, want_figure: bool = False,
         paragraphs: int | None = None, any_block: bool = False, limit: int = 3) -> list[Ranked]:
    query_terms = tokenize(query)
    ranked: list[Ranked] = []
    for sample in samples:
        same_block = bool(block_type) and block_type in sample.block_dir
        if block_type and not same_block and not any_block:
            continue
        haystack = "\n".join([sample.title, sample.meta.get("来源节", ""), *sample.borrow, sample.body])
        matched = tuple(sorted(query_terms & tokenize(haystack), key=lambda t: (-len(t), t)))
        score = sum(len(t) for t in matched)
        reasons = [f"关键词重叠 {len(matched)} 项（{'、'.join(matched[:8]) or '无'}）→ +{score}"]
        if same_block:
            score += SAME_BLOCK_BONUS
            reasons.append(f"块型一致（{sample.block_dir}）→ +{SAME_BLOCK_BONUS}")
        _, paras, figs, tabs = sample.counts
        if want_table:
            delta = STRUCT_BONUS if tabs else -STRUCT_BONUS
            score += delta
            reasons.append(f"要求有表，本样板 {tabs} 表 → {delta:+d}")
        if want_figure:
            delta = STRUCT_BONUS if figs else -STRUCT_BONUS
            score += delta
            reasons.append(f"要求有图，本样板 {figs} 图 → {delta:+d}")
        if paragraphs:
            delta = -min(abs(paras - paragraphs), 6)
            score += delta
            reasons.append(f"目标 {paragraphs} 段、本样板 {paras} 段 → {delta:+d}")
        if not matched and not same_block:
            continue
        ranked.append(Ranked(sample=sample, score=score, matched=matched, reasons=reasons))
    ranked.sort(key=lambda r: (-r.score, r.sample.block_dir, r.sample.path.name))
    return ranked[:limit]


def table_step(rhythm: str) -> str:
    marks = [m for m in rhythm.split("·") if m]
    if "表" not in marks:
        return "本样板无表——同类内容不一定要配表，看有没有可枚举项。"
    first = marks.index("表") + 1
    return f"第 {first} 个块（共 {len(marks)} 块）就是表；表前是 {'·'.join(marks[:first - 1]) or '（无）'}。"


def figure_step(rhythm: str) -> str:
    marks = [m for m in rhythm.split("·") if m]
    if "图" not in marks:
        return "本样板无图。"
    positions = [i + 1 for i, m in enumerate(marks) if m == "图"]
    adjacent = any(b - a == 1 for a, b in zip(positions, positions[1:]))
    return (f"图在第 {'、'.join(str(p) for p in positions)} 个块（共 {len(marks)} 块）；"
            + ("注意本样板出现了图图相邻。" if adjacent else "图与图之间均有正文隔开。"))


def build_card(query: str, ranked: list[Ranked], block_type: str | None, task_id: str | None) -> str:
    lines = [
        f"# 写法参照 · {query}" + (f"（块 {task_id}）" if task_id else ""),
        "",
        f"> 块型：{block_type or '未指定'}　｜　召回 {len(ranked)} 条，来自 `assets/写法样板库/`。",
        "> 排序只用关键词重叠与结构特征，无向量库；每条的得分构成逐项列在下面，可复核可推翻。",
        "",
        "## 写法提炼卡（先读这一段，再读原文）",
        "",
    ]
    if not ranked:
        lines += ["- 未召回任何 approved 样板。先确认块型目录名写对了，或该块型尚无样板"
                  "（见对应目录下的 `缺样.md`），此时按 `assets/contracts/块级要素契约.md` 第三节逐槽写。", ""]
    for idx, item in enumerate(ranked, 1):
        sample = item.sample
        chars, paras, figs, tabs = sample.counts
        lines += [
            f"### {idx}. {sample.title}　（{sample.meta.get('来源案例', '')}）",
            f"- **体量**：{chars}字 / {paras}段 / {figs}图 / {tabs}表",
            f"- **段落节奏**：{sample.rhythm or '（未记录）'}",
            f"- **表放在第几步**：{table_step(sample.rhythm)}",
            f"- **图插在哪**：{figure_step(sample.rhythm)}",
        ]
        for note in sample.borrow:
            lines.append(f"- **可借** · {note}")
        lines.append("- **不可借**：" + "；".join(sample.forbid))
        lines.append(f"- **召回依据**：score={item.score}　" + "　".join(item.reasons))
        lines.append(f"- **原样取参**：`{sample.meta.get('取参命令', '')}`")
        lines.append("")
    lines += ["## 样板原文", ""]
    for idx, item in enumerate(ranked, 1):
        lines += [f"### {idx}. {item.sample.title}", "", item.sample.body, ""]
    lines += [
        "---",
        "",
        "🔥 **事实防火墙**：以上全部是其他项目的成品。只借段落节奏、总分结构、表格承载方式与图位；",
        "客户名称、规模、价格、投资收益、政策事实一律不得进入本项目草稿",
        "（`assets/contracts/报告框架与颗粒度.md` 第三节红线）。",
    ]
    return "\n".join(lines).rstrip() + "\n"


def _out_path(project_root: Path | None, task_id: str) -> Path:
    if project_root is None:
        base = project_dir("中间件", create=True)
    else:
        base = project_root / "中间件"
    return base / "retrieval_log" / f"{task_id}.md"


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("query", help="块名关键词，如「数据采集 字段清单」")
    parser.add_argument("--block-type", help="块型目录名或其前缀，如 块型05_能力单元实施块 / 块型05")
    parser.add_argument("--any-block", action="store_true", help="不限定块型，只用它加权")
    parser.add_argument("--with-table", action="store_true", help="本块要配表，优先召回有表的样板")
    parser.add_argument("--with-figure", action="store_true", help="本块要配图，优先召回有图的样板")
    parser.add_argument("--paragraphs", type=int, help="本块预计段数，越接近越优先")
    parser.add_argument("--limit", type=int, default=3, help="召回条数，默认 3")
    parser.add_argument("--task-id", help="块 ID，配合 --write 写 中间件/retrieval_log/<块ID>.md")
    parser.add_argument("--write", action="store_true", help="写入 retrieval_log")
    parser.add_argument("--sample-root", type=Path, default=SAMPLE_ROOT)
    parser.add_argument("--project-root", type=Path, help="项目根目录，默认当前活动项目")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    samples = collect_samples(args.sample_root)
    if not samples:
        print(f"❌ 样板库为空：{args.sample_root}", file=sys.stderr)
        return 2
    ranked = rank(args.query, samples, args.block_type, want_table=args.with_table,
                  want_figure=args.with_figure, paragraphs=args.paragraphs,
                  any_block=args.any_block, limit=args.limit)
    card = build_card(args.query, ranked, args.block_type, args.task_id)
    if args.write:
        if not args.task_id:
            _parser().error("--write 需要同时给 --task-id")
        out = _out_path(args.project_root, args.task_id)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(card, encoding="utf-8")
        print(out)
    else:
        print(card, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
