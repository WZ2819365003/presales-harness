"""评分代理：只读已发布的 Word、原始交底、图像 OCR、独立复算与分页证据，按量尺给 100 分制评分。

每个维度的引文必须逐字出自编号证据；篇幅或图数明显不足时，代码按量尺截断分数上限。
评分调用走与写作相同的 OpenCode 运行时，会进上下文账本并被录制，可零成本重评。
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from presales.config import AppConfig
from presales.domain import cashflow, messages, scoring
from presales.domain.evidence import CUSTOMER_TEXT
from presales.llm.models import MODELS
from presales.report import diagnose
from presales.runtime import opencode, sessions
from presales.storage.files import write_json
from presales.storage.lessons_store import LessonsStore

RUBRIC = Path(__file__).with_name("scorer_rubric.md")
OCR_SCRIPT = Path(__file__).with_name("ocr.swift")
WORD_NS = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
MAX_ATTEMPTS = 3
SCORE_SESSION = "score"
PASS_TOTAL = 85
SPARSE_PAGE_LINES = 7
_OCR_TIMEOUT = 90
_SOFFICE = "/Applications/LibreOffice.app/Contents/MacOS/soffice"


PUBLISHED_STATUSES = ("ready", "delivered")
"""已发布的运行状态：旧 App 是 ready，队列版（P3 起）是 delivered。"""


def is_published(job: dict[str, Any]) -> bool:
    """运行是否已发布 Word、可以评分（2026-12-01 实跑发现只认 ready，队列版运行评不了分）。"""
    return job.get("status") in PUBLISHED_STATUSES and job.get("workflow") == "materials"


class ScoreInputError(RuntimeError):
    """Word 或运行记录不完整，不能评分。"""


@dataclass(frozen=True)
class WordContent:
    """从 Word 里读出的内容。"""

    blocks: list[str]
    images: list[bytes]
    cash_rows: list[list[str]]


def _text_of(node: ET.Element) -> str:
    return "".join(ch.text or "" for ch in node.findall(".//w:t", WORD_NS)).strip()


def read_word(word: Path) -> WordContent:
    """按阅读顺序读出段落与表格行，取出全部图片与现金流表。

    Raises:
        ScoreInputError: 压缩结构损坏或没有现金流表。
    """
    with ZipFile(word) as archive:
        if archive.testzip():
            raise ScoreInputError("Word 压缩结构校验失败。")
        tree = ET.fromstring(archive.read("word/document.xml"))  # noqa: S314 - 本机生成的 Word
        images = [
            archive.read(n)
            for n in archive.namelist()
            if n.startswith("word/media/") and not n.endswith("/")
        ]
    blocks: list[str] = []
    cash: list[list[str]] | None = None
    body = tree.find("w:body", WORD_NS)
    for node in body if body is not None else []:
        if node.tag.endswith("}tbl"):
            rows = [
                [_text_of(c) for c in r.findall("w:tc", WORD_NS)]
                for r in node.findall("w:tr", WORD_NS)
            ]
            if rows and any("累计净现金流" in c for c in rows[0]):
                cash = rows[1:]
            blocks.extend(" | ".join(r) for r in rows)
        elif text := _text_of(node):
            blocks.append(text)
    # 现金流表可以没有（简版、成本不齐、无测算章）；要不要它由评分按测算记录判断
    return WordContent(blocks, images, cash or [])


def layout_evidence(word: Path) -> list[str]:
    """分页证据：稀疏页、图前引出句与图跨页。PDF 只是临时件，读完即删；交付物始终是 Word。"""
    office = shutil.which("soffice") or _SOFFICE
    if not Path(office).is_file() or not shutil.which("pdftotext"):
        return ["分页证据：本机没有配置 Word 分页渲染，图像可从 OCR 和文件内容检查。"]
    with tempfile.TemporaryDirectory(prefix="presales-score-") as folder:
        subprocess.run(
            [office, f"-env:UserInstallation={Path(folder).as_uri()}", "--headless",
             "--convert-to", "pdf", "--outdir", folder, str(word)],
            check=True, capture_output=True, text=True, timeout=90,
        )  # fmt: skip
        pdf = Path(folder) / (word.stem + ".pdf")
        pdftotext = shutil.which("pdftotext") or "pdftotext"
        text = subprocess.run(
            [pdftotext, "-layout", str(pdf), "-"],
            check=True,
            capture_output=True,
            text=True,
            timeout=20,
        ).stdout
    pages = [
        [ln.strip() for ln in page.splitlines() if ln.strip()]
        for page in text.split("\f")
        if page.strip()
    ]
    evidence = [f"分页证据：LibreOffice 渲染 {len(pages)} 页。"]
    for i, page in enumerate(pages, 1):
        if len(page) <= SPARSE_PAGE_LINES and not any(re.match(r"^图\s*\d", line) for line in page):
            evidence.append(f"分页证据：第 {i} 页内容稀疏，仅 {len(page)} 行非空文本，含页码。")
        last = page[-2] if len(page) > 1 else page[-1]
        if i < len(pages) and re.search("如下图所示[。.]?", last):
            evidence.append(f"分页证据：第 {i} 页图前引出句与后一页的图跨页。")
    return evidence


def ocr_lines(assets: Sequence[str]) -> list[str]:
    """用 macOS 自带的文字识别读出图上的文字，只作检索证据。"""
    swift = shutil.which("swift")
    if swift is None:
        return ["图像 OCR 不可用：本机没有 swift。"]
    result = subprocess.run(
        [swift, str(OCR_SCRIPT), *assets],
        capture_output=True,
        text=True,
        timeout=_OCR_TIMEOUT,
        check=False,
    )
    if result.returncode:
        return ["图像 OCR 不可用：" + result.stderr[-180:].replace("\n", " ")]
    return ["图像 OCR " + line.replace("\t", " | ") for line in result.stdout.splitlines()]


def _check_figures(
    work: Path, figures: Mapping[str, Mapping[str, Any]], images: Sequence[bytes]
) -> set[str]:
    hashes = {hashlib.sha256(blob).hexdigest() for blob in images}
    for item in figures.values():
        if hashlib.sha256((work / item["source"]).read_bytes()).hexdigest() not in hashes:
            raise ScoreInputError("Word 配图与登记文件不同。")
    return hashes


@dataclass(frozen=True)
class Evidence:
    """编号证据、诊断数据、报告里要列的核验事实。"""

    numbered: dict[str, str]
    diagnosis: dict[str, Any]
    facts: list[str]


def customer_reference(root: Path, job: Mapping[str, Any]) -> str:
    """评分核对事实用的 E001：附件输入的运行用整理前的客户原文，其余用交底。

    整理后的交底可能已漏掉原文里的数字和条件；拿它当标准，漏掉的内容评分看不见。
    """
    original = root / "input" / CUSTOMER_TEXT
    if original.is_file():
        return "客户原始材料（附件原文，整理前） " + original.read_text()
    return "客户原交底 " + job["brief"]


def collect_evidence(root: Path, job: Mapping[str, Any], config: AppConfig) -> Evidence:
    """汇总全部评分证据并编号（E001、E002……）。

    Raises:
        ScoreInputError: Word 或运行记录不完整。
        cashflow.CashflowMismatchError: 现金流与独立复算不一致。
    """
    work = root / "workspace"
    output = work / "project/输出" / job["filename"]
    lock = work / "project/配置/锁定载荷.json"
    content = read_word(output)
    project_conf = json.loads((work / "project/配置/项目配置.json").read_text())
    plan = project_conf.get("测算")
    has_finance = (project_conf.get("测算章") or {}).get("启用", True)
    if not has_finance:
        recheck = "独立复算：本方案没有测算章，不核现金流。"
    elif lock.is_file() and plan is not None and not content.cash_rows:
        if plan.get("完整") and plan.get("披露") != "简版":  # 该列不列，看测算记录，不看 Word
            raise ScoreInputError(f"{plan['披露']}测算完整，应列逐年现金流表，Word 里没有。")
        recheck = f"独立复算：{plan['披露']}测算章不列逐年现金流，不核现金流。"
    elif lock.is_file() and plan is not None:
        locked = json.loads(lock.read_text())["默认"]
        checked, npv = cashflow.verify_locked(content.cash_rows, locked)
        recheck = f"复核：Word 的 {checked} 个现金流单元格与锁定结果一致，净现值为 {npv:.2f} 万元。"
    elif lock.is_file():
        if not content.cash_rows:  # 老口径（四章模板）一定有现金流表
            raise ScoreInputError("Word 缺少现金流表。")
        locked = json.loads(lock.read_text())["默认"]
        checked, npv = cashflow.verify(content.cash_rows, locked, job.get("financial"))
        recheck = f"独立复算：Word 的 {checked} 个现金流单元格一致，净现值为 {npv:.2f} 万元。"
    else:
        recheck = "独立复算：本方案没有测算章，不核现金流。"
    figures = json.loads((work / "logs/figures.json").read_text())
    hashes = _check_figures(work, figures, content.images)
    doubao = sum(bool(i.get("request_id")) and not i.get("placeholder") for i in figures.values())
    facts = [
        f"结构核验：Word 实际包含 {len(hashes)} 张不同图像，其中豆包示意图 {doubao} 张。",
        recheck,
        *[
            "图位 " + key + " " + row["caption"] + "，文件 " + row["filename"]
            for key, row in sorted(figures.items())
        ],
    ]
    diagnosis = diagnose.collect(root, config.diagnose.shingle_chars)
    facts.extend(diagnose.evidence_lines(diagnosis))
    ocr = ocr_lines([str(work / i["source"]) for i in figures.values()])
    entries = [
        customer_reference(root, job),
        *facts,
        *ocr,
        *content.blocks,
        *layout_evidence(output),
    ]
    numbered = {f"E{i:03}": line for i, line in enumerate(entries, 1)}
    return Evidence(numbered, diagnosis, facts)


@dataclass(frozen=True)
class ScoreRuntime:
    """评分模型从哪里调：OpenCode 可执行文件、模型路由、用哪家模型。"""

    binary: Path
    route: opencode.ModelRoute
    provider: str


def ask_scorer(
    directory: Path, evidence: Evidence, config: AppConfig, runtime: ScoreRuntime
) -> tuple[dict[str, Any], int, str]:
    """请评分模型出分，格式不合格时把问题反馈回去重试，至多三次。

    Returns:
        (评分结果, 总分, 会话编号)

    Raises:
        scoring.ScoreFormatError: 三次都不合格。
    """
    rubric = RUBRIC.read_text()
    agents = {"scorer": opencode.AgentSpec("独立售前成稿评分", rubric)}
    config_path = opencode.write_config(directory, runtime.route, runtime.provider, agents)
    env = opencode.server_env(directory, config_path, runtime.route)
    prompt = "按评分说明输出 JSON。以下为连续编号的真实验收证据。\n\n" + "\n".join(
        f"{k} | {v}" for k, v in evidence.numbered.items()
    )
    feedback = ""
    with opencode.OpencodeServer(runtime.binary, directory, env) as server:
        pool = sessions.ChapterSessions(
            server, directory, sessions.Ledger(directory), 1, config.context
        )
        for attempt in range(1, MAX_ATTEMPTS + 1):
            reply, receipt = pool.ask(
                SCORE_SESSION,
                f"评分-{attempt}",
                {messages.HEAD: feedback or prompt},
                agent="scorer",
            )
            (directory / f"响应-{attempt}.txt").write_text(reply)
            try:
                answer = scoring.loads_lenient(reply)
                total = scoring.validate_answer(answer, evidence.numbered)
            except (ValueError, TypeError, KeyError) as error:
                feedback = (
                    f"上次评分格式验收失败：{error}。请根据本会话开头的证据重新输出完整 JSON，"
                    "并核对引文为编号行的连续原文。"
                )
                continue
            return answer, total, receipt["session"]
    raise scoring.ScoreFormatError(feedback)


def apply_caps(
    answer: dict[str, Any], total: int, ratio: Mapping[str, float], config: AppConfig
) -> int:
    """按量尺截断篇幅或图数明显不足时的维度上限，返回截断后的总分。"""
    for code, cap in scoring.scale_caps(ratio, config.scoring).items():
        row = answer["scores"][code]
        if row["points"] > cap:
            row["reason"] += f"（体量上限：评分员给 {row['points']} 分，按量尺截为 {cap} 分）"
            total -= row["points"] - cap
            row["points"] = cap
    return total


def render_report(
    answer: Mapping[str, Any], total: int, state: str, evidence: Evidence, model_label: str
) -> str:
    """评分报告 Markdown。"""
    lines = [
        "# 售前方案评分",
        "",
        f"**{total}/100 · {state}**　评分模型：{model_label}",
        "",
        answer["summary"],
        "",
        "| 维度 | 得分 | 扣分或给分依据 |",
        "|---|---:|---|",
    ]
    for code, (label, weight) in scoring.WEIGHTS.items():
        row = answer["scores"][code]
        reason = row["reason"].replace("|", "｜")
        lines.append(f"| {label} | {row['points']}/{weight} | {reason}（{row['evidence']}） |")
    lines += ["", "## 优先改进", ""]
    lines += [f"- **{i['problem']}**（{i['evidence']}）{i['fix']}" for i in answer["issues"]]
    scale_facts = [s for s in evidence.facts if s.startswith("体量比例")]
    lines += ["", "## 核验与证据", "", *["- " + s for s in evidence.facts[:2] + scale_facts], ""]
    lines.append(
        "逐条评分引文见同目录的评分 JSON 和证据 JSON。运行过程的稿次与退改见 `诊断/运行诊断.md`。"
    )
    return "\n".join(lines) + "\n"


def score(root: Path, config: AppConfig, runtime: ScoreRuntime, lessons: LessonsStore) -> Path:
    """给一轮已发布的运行评分，写出 评分/售前评分.md 与 评分/评分.json，返回报告路径。

    Raises:
        ScoreInputError: 运行还没发布，或 Word、记录不完整。
    """
    job = json.loads((root / "status.json").read_text())
    if not is_published(job):
        raise ScoreInputError("多章报告发布后才能评分。")
    directory = root / "评分"
    directory.mkdir(exist_ok=True)
    evidence = collect_evidence(root, job, config)
    write_json(directory / "证据.json", evidence.numbered)
    (directory / "评分量尺.md").write_text(RUBRIC.read_text())
    answer, total, session = ask_scorer(directory, evidence, config, runtime)
    total = apply_caps(answer, total, evidence.diagnosis["scale_ratio"], config)
    is_critical = any(x["severity"] == "critical" for x in answer["issues"])
    lessons.propose_from_score(answer, root.name)
    state = (
        "人工复审后可对外" if total >= PASS_TOTAL and not is_critical else "内部评审，按扣分整改"
    )
    output = root / "workspace/project/输出" / job["filename"]
    model = MODELS[runtime.provider]
    write_json(
        directory / "评分.json",
        {
            **answer,
            "total": total,
            "state": state,
            "score_session": session,
            "model": model.model_id,
            "word_sha256": hashlib.sha256(output.read_bytes()).hexdigest(),
        },
    )
    diagnose.write(root, config.diagnose.shingle_chars)
    report = directory / "售前评分.md"
    report.write_text(render_report(answer, total, state, evidence, model.label))
    return report
