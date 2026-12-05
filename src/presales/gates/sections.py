"""逐节检查：先做代码层面的结构检查，再调用 Harness 的口语、颗粒度、报告体三道闸。

只返回阻断问题；按目标字数的篇幅只是建议（presales.domain.text.length_advice），不在这里拦。
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from pathlib import Path

from presales.config import WritingConfig
from presales.domain.section import SectionSpec
from presales.domain.text import FIGURE_MARK, prose_han
from presales.runtime import harness

_HEADING = re.compile(r"(?m)^(#{1,6}) (.+?)[ \t]*$")
_TABLE_RULE = re.compile(r"(?m)^\| *[-: ]+\|")
_BLOCKING_COUNT = re.compile(r"阻断\s*([1-9]\d*)\s*处")
_SELFREF_LINE = re.compile(r"(?<![成资])本(?:节(?![约省])|章|维度|小节|表|图)")
_LINT_CHARS = 2000
_HARNESS_CHECKS = (
    ("check_colloquial.py", ()),
    ("check_granularity.py", ("--strict",)),
    ("check_report_style.py", ("--hook",)),
)
_FATAL = 2


OTHER_CUSTOMERS = "logs/other-customers.json"
"""历史案例里其他客户的名称（建运行时从资料角色里取）：方案正文里出现就退回。"""
_CASE_PREFIX = re.compile(r"^[\d\s._-]*(?:历史案例|案例|参考案例)?[\s._—-]*")
_ORG_SUFFIX = re.compile(
    r"(?:有限责任公司|股份有限公司|有限公司|集团|公司|电子厂|工厂|厂|园区|项目)$"
)


def case_customer_names(files: list[str]) -> list[str]:
    """从历史案例的文件名里取客户名称：全称，以及去掉“电子厂、公司”等后缀的简称（至少两个字）。

    例：“06-历史案例-澜川电子厂.docx” → ["澜川电子厂", "澜川"]。
    """
    names: list[str] = []
    for file in files:
        stem = Path(file).stem
        core = _CASE_PREFIX.sub("", stem).strip(" -_—")
        for name in (core, _ORG_SUFFIX.sub("", core)):
            if len(name) >= 2 and name not in names:  # noqa: PLR2004 - 太短的简称容易误伤
                names.append(name)
    return names


_BLOCK_ID = re.compile(r"\[S\d{3,4}(?:[,，、\s]*S?\d{3,4})*\]")
INTERNAL_TERMS = (
    "初估", "已修正", "修正后的", "经复核", "客户交底", "整理要点",
    "历史案例", "写法参考", "不进入现金流", "以原文为准", "块号",
)  # fmt: skip
"""只该留在机制层的内部用语：出现在成品正文里就退回改成正式表述。

“待核验”“待核实”“资料库”不在其中：数据治理、档案管理等方案里它们是正当的业务说法
（如“待核验数据”“设备资料库”），只在写作要求里提醒，不拿来退稿。
"""


def _hit_lines(body: str, matches: Callable[[str], object]) -> str:
    return "、".join(f"第 {n} 行" for n, line in enumerate(body.splitlines(), 1) if matches(line))


def _trace_problems(body: str) -> list[str]:
    """成品是交给客户的正式方案：内部的出处、修正过程和核对用语不能出现在正文里。"""
    found = [t for t in INTERNAL_TERMS if t in body]
    found += sorted(set(_BLOCK_ID.findall(body)))[:3]
    if not found:
        return []
    lines = _hit_lines(body, lambda line: any(t in line for t in found) or _BLOCK_ID.search(line))
    return [
        f"正文出现了只该留在内部的用语或标记「{'、'.join(found)}」。成品是交给客户的正式方案："
        "只写最终采用的数字和结论，删掉出处、块号、修正和核对过程，改成正式的商务表述。"
        f"命中位置：{lines}。"
    ]


SUPERSEDED = "logs/superseded.json"
_NUMBER = re.compile(r"(\d+(?:\.\d+)?)\s*([^\s\d.,，。；;、)）]?)")


def _number_pattern(value: str) -> re.Pattern[str] | None:
    """旧值“520万kWh” → 匹配“520万”“520 万”，不匹配“1520万”“520kW”。"""
    found = _NUMBER.search(value)
    if not found:
        return None
    number, unit = found.groups()
    return re.compile(rf"(?<![\d.]){re.escape(number)}(?![\d.])\s*{re.escape(unit)}")


def _superseded_problems(work: Path, body: str) -> list[str]:
    """资料里被后来修正掉的旧数字（见 agents/corrections.py）不能出现在成品里。"""
    path = work / SUPERSEDED
    rows = json.loads(path.read_text()).get("rows", []) if path.is_file() else []
    problems = []
    for row in rows:
        old, new = _number_pattern(row.get("旧值", "")), _number_pattern(row.get("新值", ""))
        if old is None or (new is not None and old.pattern == new.pattern):
            continue
        if old.search(body):
            problems.append(
                f"正文写了已被修正的旧数字「{row['旧值']}」（{row.get('对象', '')}最终采用"
                f"「{row.get('新值', '')}」）。成品只写最终采用的数字：删掉旧数字以及新旧对比，"
                f"不要改写成“差异待核对”之类。命中位置：{_hit_lines(body, old.search)}。"
            )
    return problems


def _other_customer_problems(work: Path, body: str) -> list[str]:
    path = work / OTHER_CUSTOMERS
    if not path.is_file():
        return []
    named = [n for n in json.loads(path.read_text()) if n in body]
    if not named:
        return []
    lines = _hit_lines(body, lambda line: any(n in line for n in named))
    return [
        f"正文出现了历史案例里其他客户的名称「{'、'.join(named)}」。历史案例只作写法参考："
        "删掉这句；确需表达这条经验时，直接写成本方案自己的判断和做法，不提出处。"
        f"命中位置：{lines}。"
    ]


_SENTENCE = re.compile(r"[^。！？!?；;\n]*[。！？!?；;]?")


def _forbidden(work: Path) -> list[re.Pattern[str]]:
    """不宜进成品的写法：其他客户名称、内部用语、被修正的旧数字。"""
    names = (
        json.loads((work / OTHER_CUSTOMERS).read_text())
        if (work / OTHER_CUSTOMERS).is_file()
        else []
    )
    patterns = [re.compile(re.escape(t)) for t in [*names, *INTERNAL_TERMS]]
    path = work / SUPERSEDED
    rows = json.loads(path.read_text()).get("rows", []) if path.is_file() else []
    for row in rows:
        old, new = _number_pattern(row.get("旧值", "")), _number_pattern(row.get("新值", ""))
        if old is not None and (new is None or old.pattern != new.pattern):
            patterns.append(old)
    return patterns


def scrub(work: Path, body: str) -> tuple[str, list[str]]:
    """多稿改不掉时的兜底：删掉不宜进成品的句子（表格里删整行数据行），去掉块号。

    初稿要体现的是逻辑，不该因为个别措辞让整轮失败；删掉的句子记进机制层日志。

    Returns:
        清理后的正文，以及删掉的句子或表格行。
    """
    patterns = _forbidden(work)
    removed: list[str] = []
    lines = []
    table_row = 0
    for line in _BLOCK_ID.sub("", body).split("\n"):
        table_row = table_row + 1 if line.lstrip().startswith("|") else 0
        hit = any(p.search(line) for p in patterns)
        if not hit or line.lstrip().startswith(("#", "[FIGURE", "[TABLE")):
            lines.append(line)
        elif table_row:
            if table_row > 2:  # noqa: PLR2004 - 表头和分隔行之后才是数据行
                removed.append(line.strip())
            else:
                lines.append(line)
        else:
            kept = []
            for sentence in _SENTENCE.findall(line):
                if sentence and any(p.search(sentence) for p in patterns):
                    removed.append(sentence.strip())
                else:
                    kept.append(sentence)
            lines.append("".join(kept))
    cleaned = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
    return cleaned, removed


def banned_phrases(work: Path) -> str:
    """口语词表里的阻断级词条，写作前告诉模型，减少事后退改。"""
    path = work / "assets/contracts/口语词表.json"
    if not path.is_file():
        return ""
    table = json.loads(path.read_text())
    words = [
        row["词"]
        for rows in table.values()
        if isinstance(rows, list)
        for row in rows
        if isinstance(row, dict) and row.get("级别") == "阻断" and row.get("词")
    ]
    return "、".join(dict.fromkeys(words))


def _structure_problems(spec: SectionSpec, body: str, writing: WritingConfig) -> list[str]:
    problems = []
    have = len(FIGURE_MARK.findall(body))
    if have < spec.figures:
        problems.append(
            f"需要插图：本小节至少插入 {spec.figures} 张示意图，现有 {have} 张。"
            "在适合图示的单元里先写一句引出句（……如下图所示。），"
            "下一行单独写 [FIGURE: 图题 | 画面描述]。"
        )
    found = _HEADING.findall(body.split("\n", 1)[-1])
    if not body.startswith("## " + spec.heading + "\n") or found != [
        ("###", t) for t in spec.titles
    ]:
        want = "、".join("### " + t for t in spec.titles) or "无"
        problems.append(f"开篇必须是给定二级标题；三级标题须依次为：{want}；不得有其他标题。")
    # 没有篇幅目标时才拦绝对下限；单元级的真实下限由颗粒度闸（认可稿标定）负责。
    floor = writing.min_chars_finance if spec.is_finance else writing.min_chars_narrative
    if not spec.target and prose_han(body) < floor:
        problems.append(f"正文太短：约 {prose_han(body)} 字，低于下限 {floor} 字。")
    if not spec.is_finance and not _TABLE_RULE.search(body):
        problems.append("缺少必需的决策表。")
    return problems


def _is_blocking(check: str, returncode: int, output: str) -> bool:
    if returncode >= _FATAL:
        return True
    # 口语闸的提示级命中（如「任何以」误中「何以」）不退改，只有阻断级才退改。
    is_hard_hit = bool(_BLOCKING_COUNT.search(output)) or "❌" in output
    return bool(returncode) and check == "check_colloquial.py" and is_hard_hit


def _harness_problems(work: Path, key: str, body: str) -> list[str]:
    folder = work / "logs/预检/草稿"
    folder.mkdir(exist_ok=True, parents=True)
    path = folder / f"{key}.md"
    path.write_text(body)
    problems = []
    for check, args in _HARNESS_CHECKS:
        result = harness.run_script(work, check, str(path), *args)
        output = result.stdout + result.stderr
        if not _is_blocking(check, result.returncode, output):
            continue
        message = output.replace(str(work) + "/", "")[-_LINT_CHARS:]
        if "文档部件自指密度" in message:
            lines = [
                f"第 {i} 行：{line}"
                for i, line in enumerate(body.splitlines(), 1)
                if _SELFREF_LINE.search(line)
            ]
            message += "\n逐句改写以下命中行，改用业务对象作主语：\n" + "\n".join(lines)
        problems.append(message)
    return problems


def check_section(work: Path, spec: SectionSpec, body: str, writing: WritingConfig) -> list[str]:
    """逐节检查，返回阻断问题（空列表表示通过）。

    Args:
        work: 工作区（含 Harness 脚本）。
        spec: 这一节的要求（标题、单元、插图数、篇幅目标）。
        body: 正文。
        writing: 写作参数（无篇幅目标时的绝对下限）。
    """
    return (
        _structure_problems(spec, body, writing)
        + _other_customer_problems(work, body)
        + _trace_problems(body)
        + _superseded_problems(work, body)
        + _harness_problems(work, spec.key, body)
    )
