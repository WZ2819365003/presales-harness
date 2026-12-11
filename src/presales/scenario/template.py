"""四章“园区用电移峰售前决策方案”模板：章节、测算模型、建项目。"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from copy import deepcopy
from pathlib import Path
from typing import Any

from presales.domain.scenario import MODEL_DEFAULTS
from presales.domain.text import HAN
from presales.runtime import harness
from presales.scenario import calc_model
from presales.storage.files import write_json

ANCHOR = "某综合能源综合能源管理平台"
CHAPTERS = (
    (
        "现状与建设需求",
        (
            (
                "资源现状与证据缺口",
                "0015",
                2,
                "按对象梳理资源、计量与管理现状和权责划分，指出现有资料的缺口和优先核对事项。",
            ),
            (
                "建设需求与验收口径",
                "0017",
                3,
                "从业务缺口推出建设需求、分阶段目标和可验收的成果。",
            ),
        ),
    ),
    (
        "总体方案与实施安排",
        (
            (
                "平台分层与业务闭环",
                "0020",
                6,
                "说明系统分层、各层承担的业务和数据流向，以及异常时的降级方式。",
            ),
            (
                "实施阶段与进入条件",
                "0027",
                10,
                "给出实施阶段的先后原因、每阶段的进入条件、完成标志、责任方和成果。",
            ),
        ),
    ),
    (
        "成本与收益测算",
        (
            (
                "测算依据与主要参数",
                "0029",
                11,
                "说明各项收益的来源、计算方法、证实所需的数据和不计入的收益；只写文字分析，不写表格。",
            ),
            (
                "投资回收分析",
                "0034",
                11,
                "分析投资、运营费用和收益爬坡怎样影响现金流与回收，以及结论成立的前提。现金流里投资在建设期一次支出、不计折旧，每年净现金流是年收益减运营费用；只写文字分析，不写表格。",
            ),
        ),
    ),
    (
        "投资建议与实施风险",
        (
            (
                "投资决策与推进条件",
                "0039",
                12,
                "给出实施建议及其依据、需要重新评估的情形和下一步确认事项。",
            ),
            (
                "风险归属与处置安排",
                "0040",
                10,
                "列出技术、运营和收益方面的主要风险，落到责任方和处置动作。",
            ),
        ),
    ),
)
MODEL = {
    "预设引用": "脱敏园区试算",
    "测算期": MODEL_DEFAULTS["测算期"],
    "折现率": MODEL_DEFAULTS["折现率"] / 100,
    "期次": [
        {"id": "试点", "投资发生年": 1, "capex占比": 1, "收益起始年": 1, "收益爬坡": [0.5, 0.85, 1]}
    ],
    "参数": [
        {
            "参数ID": name,
            "取值": val,
            "单位": unit,
            "标签": name,
            "来源层": "L3",
            "取值依据": "脱敏试算示意值，实际以尽调与初步设计核定为准",
        }
        for name, val, unit in [
            ("年迁移电量", 600000, "kWh/年"),
            ("综合价差", 0.6, "元/kWh"),
            ("系统建设投资", 960000, "元"),
            ("固定年运营费", 80000, "元/年"),
            ("系统折旧年限", 10, "年"),
        ]
    ],
    "收益品种": [
        {
            "id": "shift",
            "名称": "时段迁移电费节约",
            "分层": "项目收益",
            "expr": "年迁移电量 * 综合价差",
            "资源基底ID": "园区用电",
            "收益事件ID": "时段迁移",
        }
    ],
    "成本项": [
        {
            "id": "investment",
            "名称": "建设投资年化",
            "分层": "年化成本",
            "expr": "系统建设投资 / 系统折旧年限",
            "资本性": True,
            "capex总额": "系统建设投资",
            "折旧年限参数": "系统折旧年限",
            "归属期次": "试点",
        },
        {
            "id": "opex",
            "名称": "固定运营费用",
            "分层": "年化成本",
            "expr": "固定年运营费",
            "资本性": False,
        },
    ],
}


_QUOTED_SPEECH = re.compile(r"[“\"「][^”\"」]{1,40}[”\"」]")
"""大纲文件里引用的客户原话（如“值不值得干”）：出件口语闸会扫预处理文件，原话换成中性说法；
写作代理拿的是内存里的写作意图，不受影响。"""


def scrub(text: str) -> str:
    """把认可稿里的真实客户与地名换成匿名代称。"""
    for value, alias in {
        ANCHOR: "决策型原认可稿",
        "某综合能源": "匿名认可案例甲",
        "某省认可稿": "匿名认可案例甲",
        "某省": "区域甲",
        "某铝业": "匿名认可案例乙",
        "某市": "案例乙",
        "某港区": "区域丙",
        "大东": "案例丁",
        "联东": "设施甲",
        "山西": "区域丁",
        "中山二期": "历史案例戊",
        "临港物流园区": "案例丙",
        "南昌": "区域戊",
    }.items():
        text = text.replace(value, alias)
    return text


def case_profile(work: Path, reference: str) -> dict[str, Any]:
    """取认可稿切片的结构画像：字数、段、图、表与段落节奏（不含原文）。"""
    if not (work / "assets/案例资源库" / ANCHOR).is_dir():  # 开源版不带认可稿，只靠契约
        return {}
    output = harness.run_gate(
        work, "fetch_reference.py", "--case", ANCHOR, "--unit", reference
    ).stdout
    tag = re.search(r"字数:(\d+)\s*\|\s*段:(\d+)\s*\|\s*图:(\d+)\s*\|\s*表:(\d+)", output)
    if not tag:
        raise ValueError(f"认可稿切片 {reference} 的结构不可解析")
    counts = [int(i) for i in tag.groups()]
    rhythm = []
    for para in re.split(r"\n\s*\n", output):
        para = para.strip()
        if not para or para.startswith(("#", "=====", "<!--", "🔥", "- ")):
            continue
        if "[IMAGE" in para:
            rhythm.append("图")
        elif "[TABLE:" in para or para.startswith("|"):
            if not rhythm or rhythm[-1] != "表":
                rhythm.append("表")
        elif len(HAN.findall(para)) >= 15:
            rhythm.append("正文段")
    return dict(
        zip(("汉字", "段", "图", "表"), counts, strict=True),
        节奏="→".join(rhythm[:24]),
        切片=reference,
    )


def prepare(
    work: Path,
    job: Mapping[str, Any],
    engine: Path,
    chapters: Sequence[Any] = CHAPTERS,
    calc: Mapping[str, Any] | None = None,
) -> tuple[dict, dict]:
    """按大纲新建项目（不给就是四章模板）：写入章节、大纲、测算模型与数值台账，跑完 p0 至 p3a。

    项目配置里多记一项“图位”（图位 → 放在哪一节）。大纲里没有测算章时不建测算模型，
    测算章.启用=false（引擎的 p3a 跳过），锁定载荷返回空。

    calc 给了（AI 选了测算项并取了参数）就按它建模型，项目配置多记一项“测算”（披露档、
    计入/未计入、参数出处、测算图）；没给（录制回放、老运行）沿用原移峰模型。

    Returns:
        (项目配置, 锁定载荷的默认口径)
    """
    from presales.scenario import outline as outlines  # 大纲模块引用本模块的 CHAPTERS

    finance = outlines.finance_number(chapters)
    work.mkdir(parents=True, exist_ok=True, mode=0o700)
    harness.prepare_workspace(work, engine, {**job, "chapter": chapters[0][0]})
    project = work / "project"
    conf = project / "配置"
    old = json.loads((conf / "项目配置.json").read_text())
    planned = None
    if finance and calc is not None:
        planned = calc_model.build(work, str(job.get("tier_planned") or "中版"), calc)
    old["章节"] = {}
    old["测算章"] = (
        {"启用": True, "理由": "检验收益测算锁定与现金流回填。"}
        if finance
        else {"启用": False, "理由": "大纲未安排测算章：项目没有可量化的收益。"}
    )
    old["图位"] = outlines.figure_owners(chapters)
    if planned is None:
        # 改大纲后不再测算（或回到老口径）：清掉上一版留下的测算记录和摘要，免得面板和写作读到旧数
        old.pop("测算", None)
        (work / "logs/calc-summary.md").unlink(missing_ok=True)
    else:
        record = planned[1]
        old["测算"] = record
        old["图位"] = {
            k: v
            for k, v in old["图位"].items()
            if k not in calc_model.CAPTIONS or k in record["图"]
        }
        (work / "logs").mkdir(exist_ok=True)
        (work / "logs/calc-summary.md").write_text(calc_model.summary(record) + "\n")
    old["参照案例"] = [
        {
            "case_id": ANCHOR,
            "参照": ["原文组织方式", "表格列式", "写作画像"],
            "说明": "只取已认可切片的段落、图表统计及叙事顺序；客户、规模、价格等全部改为虚构。",
        }
    ]
    old["参照案例说明"] = "同等任务范围对照匿名认可稿，事实只取脱敏交底。"
    old["框架依据"] = "面向客户的售前决策方案。按现状、技术路径、投资与建议展开。"
    names = "一二三四五六七八九"
    outline = []
    owned = set(old["图位"].values())
    for i, (chapter, sections) in enumerate(chapters, 1):
        key = f"{i:02}"
        old["章节"][key] = {
            "章号": i,
            "中文编号": names[i - 1],
            "标题": chapter,
            "draft": f"{key}_{chapter}.md",
            "out": f"{key}_{chapter}.docx",
            "测算章": str(i) == finance,
        }
        outline.append(f"## {names[i - 1]}、{chapter}")
        for ix, (title, _, kind, scope) in enumerate(sections, 1):
            declared = "1 图 1 表" if f"{i}{ix}" in owned else "0 图 1 表"
            outline.extend(
                [
                    f"### {i}.{ix} {title}",
                    _QUOTED_SPEECH.sub("客户关切", scope),
                    f"块型：{kind}" + (" 测算块" if kind == 11 else ""),
                    "分量档：常规",
                    f"图表：{declared}",
                    "",
                ]
            )
    write_json(conf / "项目配置.json", old)
    assets = work / "assets"
    if assets.is_symlink():
        source = assets.resolve()
        assets.unlink()
        assets.mkdir()
        for child in source.iterdir():
            if child.name != "presets":
                (assets / child.name).symlink_to(child)
        presets = assets / "presets"
        presets.mkdir()
        for child in (source / "presets").iterdir():
            if child.name != "测算预设":
                (presets / child.name).symlink_to(child)
        models = presets / "测算预设"
        models.mkdir()
        for child in (source / "presets/测算预设").iterdir():
            (models / child.name).symlink_to(child)
        write_json(
            models / "脱敏园区试算.json",
            {"预设名": "脱敏园区试算", "说明": "项目自有示意参数，不继承历史案例取值。"},
        )
        write_json(
            models / f"{calc_model.calc_catalog.EMPTY_PRESET}.json",
            {"预设名": calc_model.calc_catalog.EMPTY_PRESET, "说明": "条目全在项目模型里。"},
        )
    if planned is not None:
        write_json(conf / "测算模型.json", planned[0])
        write_json(conf / "数值台账.json", {"校验项": []})
    elif finance:
        _write_model(conf, job, [c["draft"] for c in old["章节"].values()])
    (project / "预处理/大纲.md").write_text("\n".join(outline) + "\n")
    (conf / "大纲已确认").touch()
    (work / "logs").mkdir(exist_ok=True)
    steps = [
        ("harness_run.py", ("run", "p0")),
        ("harness_run.py", ("run", "p1")),
        ("figure_plan.py", ()),
        ("harness_run.py", ("run", "p2")),
        ("build_cost_model.py", ("validate",)),
        ("build_cost_model.py", ("compute",)),
        ("harness_run.py", ("run", "p3a")),
    ]
    if planned is not None and not planned[0]["参数"]:
        # 测算项全没取到参数：模型是空的，校验必报“缺参数”；照样算出空载荷，正文按缺口写
        steps = [x for x in steps if x != ("build_cost_model.py", ("validate",))]
    for name, args in steps if finance else [x for x in steps if x[0] != "build_cost_model.py"]:
        result = harness.run_gate(work, name, *args)
        # 新口径有待补参数时 validate 退出码是 1（提示），照常往下算
        allowed = (0, 1) if planned is not None else (0,)
        if name == "build_cost_model.py" and result.returncode not in allowed:
            raise RuntimeError(result.stdout + result.stderr)
        (
            work / "logs" / (name.removesuffix(".py") + "-" + ("-".join(args) or "run") + ".txt")
        ).write_text(result.stdout + result.stderr)
    if not finance:
        return old, {}
    return old, json.loads((conf / "锁定载荷.json").read_text())["默认"]


def _write_model(conf: Path, job: Mapping[str, Any], drafts: Sequence[str]) -> None:
    """写测算模型、示意值登记、测算基准与数值台账（只在有测算章时）。"""
    model = deepcopy(MODEL)
    inputs = job.get("financial", {})
    if "折现率" in inputs:
        model["折现率"] = inputs["折现率"] / 100
    if "测算期" in inputs:
        model["测算期"] = inputs["测算期"]
    for row in model["参数"]:
        if row["参数ID"] in inputs:
            row["取值"] = inputs[row["参数ID"]]
    write_json(conf / "测算模型.json", model)
    facts = json.loads((conf / "数据来源.json").read_text())
    facts["登记"] = [
        {
            "id": "SYN01",
            "规范文本": "示意值",
            "类别": "示意值",
            "证据": {"标注句式": "以下数值为示意值，实际以尽调与初步设计核定为准"},
            "作用域": list(drafts),
            "失效时间": None,
            "豁免理由": None,
        }
    ]
    write_json(conf / "数据来源.json", facts)
    if "financial" not in job:
        write_json(
            conf / "测算基准.json",
            {"默认": {"收益": 36, "投资": 96, "回收": 4.26, "npv": 77.697094}},
        )
    financial = {r["参数ID"]: r["取值"] for r in model["参数"]}
    e = financial["年迁移电量"]
    spread = financial["综合价差"]
    opex = financial["固定年运营费"]
    revenue = e * spread / 10000
    write_json(
        conf / "数值台账.json",
        {
            "校验项": [
                {
                    "名称": "稳定年电费节约",
                    "表达式": "energy * spread / 10000",
                    "容差": 0.001,
                    "样本": [{"入": {"energy": e, "spread": spread}, "值": revenue}],
                },
                {
                    "名称": "稳定年净现金流",
                    "表达式": "(energy * spread - opex) / 10000",
                    "容差": 0.001,
                    "样本": [
                        {
                            "入": {"energy": e, "spread": spread, "opex": opex},
                            "值": revenue - opex / 10000,
                        }
                    ],
                },
            ]
        },
    )


def cost_fragments(work: Path) -> dict[str, str]:
    """测算引擎渲染的三段片段（参数、派生、现金流表）。"""
    return {
        x: harness.run_gate(work, "build_cost_model.py", "render", x).stdout.strip()
        for x in ("2", "7", "8")
    }
