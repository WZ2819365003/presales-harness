#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""项目配置的**单一真源**：必填字段、合法值、骨架模板。

为什么要有它（问题清单 1.5）：建项目全靠手工 `mkdir -p` 八个目录 + 照着旧项目抄
`项目配置.json`，漏字段只能等出件时闸报错才知道——`check_case_reference` 报
「参照案例未登记」、`check_fact_safety` 报「缺证据字段『来源文件』」，
都是**出件时**才暴露，而不是建项目时。

本文件只回答两个问题，**不新增判据**：
  ① 每个字段缺了会让**哪个既有脚本**报错或静默降级（`Field.依据` 逐条写明出处）；
  ② 合法值取自**既有真源**，不在此处重抄——
     `框架类型` 的档位读 `assets/contracts/颗粒度基准.json` 的 `颗粒度.FLOORS` 键，
     事实登记的类别与证据字段读 `check_fact_safety.CATEGORIES/EVIDENCE`，
     目录别名读 `_paths` 的 `_DIR_ALIASES`。
     照抄一份就是第二个真源，两份数字必然漂移——这是本仓库反复修过的同一类病。

消费者：`new_project.py`（按骨架建档）、`harness_doctor.py`（开工预检）。
"""
from __future__ import annotations

import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _paths import HARNESS_ROOT, _DIR_ALIASES  # noqa: E402

# check_fact_safety 是「事实登记该长什么样」的唯一真源，此处只引用不复制。
from check_fact_safety import CATEGORIES as 事实类别, EVIDENCE as 事实证据字段  # noqa: E402
# 标题归一（剥编号与空白）也已有实现，不另写一份。
from check_granularity import _norm as norm_title  # noqa: E402

基准表 = HARNESS_ROOT / "assets" / "contracts" / "颗粒度基准.json"


# ── 检查结果 ────────────────────────────────────────────────────────────────
@dataclass(frozen=True)
class Check:
    """一条预检结论。level ∈ {ERROR, WARN, INFO}；code 稳定、可被测试断言。"""
    level: str
    code: str
    message: str


def E(code: str, msg: str) -> Check:
    return Check("ERROR", code, msg)


def W(code: str, msg: str) -> Check:
    return Check("WARN", code, msg)


def I(code: str, msg: str) -> Check:      # noqa: E743
    return Check("INFO", code, msg)


# ── 项目目录 ────────────────────────────────────────────────────────────────
# 八个目录。名字与既有项目一致；旧命名（config/inputs/tools）由 _paths 的
# 兼容层负责，此处只引用它，不再写第二份别名表。
DIRS: tuple[str, ...] = ("输入", "预处理", "配置", "草稿", "素材库", "中间件", "输出", "备份")

CONFIG_FILES: tuple[str, ...] = ("项目配置.json", "分量表.json", "术语表.json", "数据来源.json")


def resolve_dir(root: Path, kind: str) -> Path | None:
    """按逻辑名在指定项目根下找子目录，兼容旧命名。找不到返回 None。

    `_paths.project_dir` 只认 `.current_project` 指定的活动项目，
    doctor 要能 `--project <路径>` 绕开它，故此处按同一张别名表自行解析。
    """
    for n in _DIR_ALIASES.get(kind, (kind,)):
        p = root / n
        if p.is_dir():
            return p
    return None


# ── 合法值真源 ──────────────────────────────────────────────────────────────
def 框架档位() -> list[str]:
    """合法的框架档：颗粒度基准.json 的 `颗粒度.FLOORS` 键（决策型/实施型/简报型）。

    这是 `check_granularity._report_type` 实际匹配的集合——它按 `k in 框架类型`
    做子串匹配，所以 `框架类型` 必须**包含**其中某一个键。
    """
    d = json.loads(基准表.read_text(encoding="utf-8"))
    return list(d["颗粒度"]["FLOORS"].keys())


# `--type` 简写 → 写进配置的完整措辞。取自既有两个项目的实际写法
# （某港区「决策型报告」、算电「实施型方案」），简报型沿用同一构词。
类型全称 = {"决策型": "决策型报告", "实施型": "实施型方案", "简报型": "简报型汇报"}

# 测算章缺省启用与否，依据 assets/contracts/报告框架与颗粒度.md 一节的类型表：
# 决策型「必须有，且是全书重心」；实施型「可无——某市终稿无成本收益章」。
测算章缺省 = {"决策型": True, "实施型": False, "简报型": False}

# 决策型的标准骨架来自 skills/方案总纲/SKILL.md「这份报告要产出什么」一节。
# 实施型按系统分层、简报型按汇报要点组织，**没有通用骨架**（见 报告框架与颗粒度.md
# 一节：实施型每个功能层独立成章），故不给缺省，强制 --chapters 显式给出。
缺省章节 = {
    "决策型": ["摘要", "行业背景与痛点分析", "核心技术分析", "项目现状与需求分析",
               "解决方案设计", "成本与收益测算", "建议与展望"],
}


# ── 字段表 ──────────────────────────────────────────────────────────────────
@dataclass(frozen=True)
class Field:
    名: str
    级别: str      # 必填(缺→ERROR) / 建议(缺→WARN) / 可选(不查)
    类型: str      # str / list / dict / obj
    依据: str      # 缺了会让谁报错或静默降级——出处写到文件行
    口径: str      # 写进骨架 _说明 的取值口径


FIELDS: tuple[Field, ...] = (
    Field("框架类型", "必填", "str",
          "check_granularity._report_type（check_granularity.py:355-369）读它选叶子下限；"
          "缺了**静默**回落「决策型」，实施型项目会被按 2段/350字 判薄，闸报的是假警",
          "取 决策型报告 / 实施型方案 / 简报型汇报 之一（须含 颗粒度基准.json 的 FLOORS 档名）。"
          "判据：客户看完是要签字批钱（决策型）、照着干活（实施型）、还是一屏读完（简报型）"),
    Field("报告类型", "必填", "str",
          "check_case_reference.py:59 `kind = cfg.get('报告类型') or cfg.get('行业')` 做案例匹配；"
          "缺了同类案例一个都匹配不上，案例参照闸**静默放行**",
          "案例资源库 index.json 里 case_type 的措辞，如「初步规划方案」「算电协同实施方案」"),
    Field("案例标签", "必填", "list",
          "check_case_reference.py:60 `tags = cfg.get('案例标签', [])` 是匹配的第二条腿；"
          "缺了只能靠 报告类型 精确相等来匹配，案例参照闸半盲",
          "题材关键词，与案例库 tags 同词表，如 [\"虚拟电厂\",\"综合能源\"]"),
    Field("参照案例", "必填", "list",
          "check_case_reference.py:65 起：未登记且库中有同类案例即报（出件时才暴露，问题清单 1.5 原话）。"
          "条目缺 case_id 会被**静默跳过**（cid 为 None 时不校验红线）",
          "[{case_id, 参照:[章节结构/颗粒度选型/写作画像/表格列式/图表范式], 说明}]。"
          "确实不参照也要登记理由——写「不参照」是合法结果，写不出来才是问题"),
    Field("章节", "必填", "dict",
          "generate_docx.js:930 缺「章节」段直接 exit 2；docx_to_md.py:393 `cfg['章节']` 抛 KeyError",
          "{\"01\": {章号, 中文编号, 标题, draft, out}, …}，键按章序零填充"),
    Field("测算章", "必填", "obj",
          "阶段编排器（规划 A3）按 `测算章.启用` 判 P3a 是否 SKIPPED；"
          "非布尔值会让「跳过」与「未做」分不开",
          "{启用: true|false, 理由: \"…\"}。决策型按契约必有测算章；实施型可无（某市终稿即无）"),
    Field("章标题格式", "必填", "str",
          "generate_docx.js:144 缺省是「（{中文编号}）{标题}」，与两个既有项目实际用的"
          "「{中文编号}、{标题}」不同——漏填不报错，只是**默默换了版式**",
          "章标题模板，可用 {章号} {节编号} {中文编号} {标题}"),
    Field("单文件输出名", "必填", "str",
          "generate_docx.js:915/945 缺省是「解决方案报告.docx」；release.py 按这个名字做覆盖守卫"
          "与产物台账，名字漂了会**在 输出/ 里多出一份同源文件**",
          "交付件文件名，须以 .docx 收尾，不得含路径分隔符或 .."),
    Field("草稿目录", "建议", "str",
          "generate_docx.js:896 `CFG.草稿目录 || \"草稿\"` 缺省正确，缺了不会炸；"
          "但写错会去空目录找草稿，故仍要求显式声明",
          "固定填「草稿」，除非本项目确有第二套草稿目录"),
    Field("输出目录", "建议", "str",
          "release.py 用 project_dir(\"输出\") 发布，缺省正确；含 .. 时 generate_docx.js:907 exit 2",
          "固定填「输出」"),
    Field("备份保留策略", "建议", "obj",
          "check_layout._policy（check_layout.py:41-60）：缺了按「保留 1 个」跑，缺省与用户口径一致；"
          "该文件注释记着教训——硬编码的保留下限曾与用户「只留最新一版」正好相反，故策略要显式写在项目里",
          "{自动快照保留个数, 体积上限MB}，可选 最低回滚数"),
    Field("客户名称", "建议", "str",
          "无脚本消费者。但它是事实防火墙的锚（谁是客户决定哪些事实要登记），"
          "算电项目实测留着「（待补）」一路带进了交付件",
          "客户单位全称；定稿前必须替换掉泛称与占位符"),
    Field("报告标题", "建议", "str",
          "无脚本消费者；单文件输出名与封面标题的人工真源",
          "交付件正式标题"),
    Field("框架依据", "建议", "str",
          "无脚本消费者。类型选错则「后面写多细都是错的」（报告框架与颗粒度.md 开篇），"
          "写不出依据通常就是没判过",
          "为什么判成这个框架类型：读者是谁、要回答什么、锚点案例是哪个"),
    Field("篇幅口径", "可选", "obj",
          "check_page_budget.py（工作包 C7 已实现）读 目标页数 换算配图占版与可用正文字数；"
          "缺该键时闸不判、静默 exit 0（页数是模糊偏好，不强制填）",
          "{目标页数, 目标汉字, 目标图数, 目标表数, 说明}"),
    Field("配图要求", "可选", "obj",
          "check_report_style._fig_min（check_report_style.py:375-390）：缺了按 0 处理，"
          "即关闭「整节无配图」提示。纯文字报告本就该关",
          "{整节字数门槛: 800}，0 = 关闭该提示"),
    Field("外部参考件", "可选", "list",
          "当前无消费者（规划 C5 将让 check_case_reference 认它）",
          "未入案例库的参考件登记，红线与案例库同：其客户名称/规模/数字不得进正文"),
)

必填字段 = tuple(f.名 for f in FIELDS if f.级别 == "必填")
建议字段 = tuple(f.名 for f in FIELDS if f.级别 == "建议")
字段表 = {f.名: f for f in FIELDS}

# 章节条目内的必填键
章节键: dict[str, str] = {
    "章号": "generate_docx.js:966 用它做图表编号前缀（图⟨章号⟩-N）；缺了退回用章节键并 warn",
    "中文编号": "generate_docx.js:146 模板 {中文编号}；缺了标题静默丢编号",
    "标题": "generate_docx.js:148 模板 {标题}；缺了渲染成 undefined",
    "draft": "generate_docx.js:938 找不到草稿即 exit 2；docx_to_md.py:418 `chap['draft']` 抛 KeyError",
    "out": "generate_docx.js:997 分章模式的输出名",
}


# ── 校验 ────────────────────────────────────────────────────────────────────
def _is_str(v) -> bool:
    return isinstance(v, str) and v.strip() != ""


def validate_项目配置(cfg: dict) -> list[Check]:
    """只判「缺了会炸/会静默降级」与合法值，不判好不好。"""
    out: list[Check] = []
    if not isinstance(cfg, dict):
        return [E("project_config_not_object", "项目配置.json 顶层不是对象")]

    for f in FIELDS:
        if f.级别 == "可选":
            continue
        # 列表字段「声明了但为空」是合法的开工状态（还没选案例、还没定标签），
        # 空与缺的区别由各自的专项判据给级别，不在这里一刀切报缺失。
        v = cfg.get(f.名)
        缺 = (f.名 not in cfg or v is None
              or (isinstance(v, str) and not v.strip())
              or (isinstance(v, dict) and not v))
        if 缺:
            mk = E if f.级别 == "必填" else W
            out.append(mk(f"{'missing_field' if f.级别 == '必填' else 'advised_field'}:{f.名}",
                          f"项目配置缺{f.级别}字段「{f.名}」——{f.依据}"))

    if isinstance(cfg.get("案例标签"), list) and not cfg["案例标签"]:
        out.append(I("case_tags_empty",
                     "「案例标签」为空：案例匹配只剩 报告类型 精确相等一条腿，"
                     "选案例前补上题材关键词"))

    # 框架类型：须含 FLOORS 某个档名
    t = cfg.get("框架类型")
    if _is_str(t):
        档 = 框架档位()
        if not any(k in t for k in 档):
            out.append(E("invalid_value:框架类型",
                         f"「框架类型」= {t!r} 不含任何合法档名（{'/'.join(档)}）——"
                         "check_granularity 会静默回落「决策型」下限"))
    elif "框架类型" in cfg:
        out.append(E("invalid_value:框架类型", "「框架类型」须为非空字符串"))

    # 案例标签 / 参照案例 / 外部参考件：列表形态
    for key in ("案例标签", "参照案例", "外部参考件"):
        if key in cfg and not isinstance(cfg[key], list):
            out.append(E(f"invalid_value:{key}", f"「{key}」须为列表，当前是 {type(cfg[key]).__name__}"))

    refs = cfg.get("参照案例")
    if isinstance(refs, list):
        if not refs:
            if not _is_str(cfg.get("参照案例说明")):
                out.append(W("case_reference_unexplained",
                             "「参照案例」为空且无「参照案例说明」——不参照是合法结果，"
                             "但要写明理由；出件时 check_case_reference 会按案例库同类数复核"))
            else:
                out.append(I("case_reference_empty",
                             "「参照案例」尚未登记（已有说明）；P1 类型路由阶段按"
                             " assets/案例资源库/index.json 选定后补登记"))
        for i, e in enumerate(refs):
            if not isinstance(e, dict):
                out.append(E(f"invalid_value:参照案例[{i}]", "参照案例条目须为对象"))
                continue
            if not _is_str(e.get("case_id")):
                out.append(E(f"case_reference_no_id:{i}",
                             "参照案例条目缺 case_id——check_case_reference 会静默跳过它的红线校验"))
            if not _is_str(e.get("说明")):
                out.append(E(f"case_reference_no_reason:{e.get('case_id', i)}",
                             "参照案例条目缺「说明」：参照了什么、为什么，以及事实防火墙口径"))

    # 测算章
    calc = cfg.get("测算章")
    if calc is not None:
        if not isinstance(calc, dict):
            out.append(E("invalid_value:测算章", "「测算章」须为对象 {启用, 理由}"))
        elif not isinstance(calc.get("启用"), bool):
            out.append(E("invalid_value:测算章.启用",
                         f"「测算章.启用」须为布尔，当前 {calc.get('启用')!r}——"
                         "非布尔会让阶段编排器分不清「跳过」与「未做」"))

    # 备份保留策略
    bak = cfg.get("备份保留策略")
    if bak is not None and not isinstance(bak, dict):
        out.append(E("invalid_value:备份保留策略", "「备份保留策略」须为对象"))
    elif isinstance(bak, dict):
        for k in ("自动快照保留个数", "体积上限MB"):
            if k in bak and not isinstance(bak[k], int):
                out.append(E(f"invalid_value:备份保留策略.{k}", f"「{k}」须为整数"))

    # 路径类字段的 containment（generate_docx 对这两条直接 exit 2）
    name = cfg.get("单文件输出名")
    if _is_str(name):
        if "/" in name or "\\" in name or ".." in name:
            out.append(E("invalid_value:单文件输出名",
                         f"「单文件输出名」含路径分隔符或 ..：{name}（generate_docx.js:917 会 exit 2）"))
        elif not name.endswith(".docx"):
            out.append(W("suspect_value:单文件输出名", f"「单文件输出名」不以 .docx 收尾：{name}"))
    for key in ("草稿目录", "输出目录"):
        v = cfg.get(key)
        if _is_str(v) and ".." in v:
            out.append(E(f"invalid_value:{key}", f"「{key}」含 ..：{v}（generate_docx.js:907 会 exit 2）"))

    # 脚手架留下的占位值：不是错，但正文写起来之前必须清掉（算电项目实测
    # 「客户名称=（待补）」一路带进了交付件）。
    占位 = [k for k, v in cfg.items()
            if isinstance(v, str) and "（待补" in v and not k.startswith("_")]
    if 占位:
        out.append(I("placeholder_fields",
                     f"仍是脚手架占位的字段（P0 交底 / P1 类型路由阶段补齐）：{'、'.join(占位)}"))

    out += _validate_章节(cfg.get("章节"))
    return out


def _validate_章节(ch) -> list[Check]:
    out: list[Check] = []
    if ch is None:
        return out
    if not isinstance(ch, dict) or not ch:
        return [E("invalid_value:章节", "「章节」须为非空对象——generate_docx.js:930 缺它直接 exit 2")]

    seen: dict[int, str] = {}
    for key, c in ch.items():
        if not isinstance(c, dict):
            out.append(E(f"invalid_value:章节[{key}]", f"章节[{key}] 须为对象"))
            continue
        for k, why in 章节键.items():
            if k not in c or c[k] in (None, "", [], {}):
                out.append(E(f"missing_field:章节[{key}].{k}", f"章节[{key}] 缺「{k}」——{why}"))
        n = c.get("章号")
        if n is not None and not isinstance(n, int):
            out.append(E(f"invalid_value:章节[{key}].章号", f"章节[{key}].章号 须为整数，当前 {n!r}"))
        elif isinstance(n, int):
            if n in seen:
                out.append(E(f"duplicate_chapter_no:{n}",
                             f"章号 {n} 在 章节[{seen[n]}] 与 章节[{key}] 重复——"
                             "图表编号按章号派生，重号会撞出两组「图{n}-1」".replace("{n}", str(n))))
            seen[n] = key
        for k, suf in (("draft", ".md"), ("out", ".docx")):
            v = c.get(k)
            if _is_str(v):
                if "/" in v or "\\" in v or ".." in v:
                    out.append(E(f"invalid_value:章节[{key}].{k}", f"章节[{key}].{k} 含路径分隔符或 ..：{v}"))
                elif not v.endswith(suf):
                    out.append(W(f"suspect_value:章节[{key}].{k}", f"章节[{key}].{k} 不以 {suf} 收尾：{v}"))
    if seen:
        nums = sorted(seen)
        if nums != list(range(1, len(nums) + 1)):
            out.append(W("chapter_no_not_contiguous",
                         f"章号不是从 1 起的连号：{nums}——check_numbering 按连号判编号连续性"))
    return out


def validate_分量表(d, 章标题: list[str], 草稿标题: list[str] | None) -> list[Check]:
    """重点/从简条目须能对上章节标题或草稿里的小节标题。

    判据与 check_granularity._tiers（check_granularity.py:301-353）同源：
    同一标题跨档重复、从简档缺 来源意见ID 都是那边的执行错误级（返 2），
    在这里提前报出来，免得写完两万字出件时才知道分档整个没生效。
    """
    out: list[Check] = []
    if not isinstance(d, dict):
        return [E("weight_table_not_object", "分量表.json 顶层不是对象")]

    台账 = HARNESS_ROOT / "assets" / "contracts" / "意见台账.json"
    known: set[str] = set()
    if 台账.exists():
        try:
            known = {x["id"] for x in json.loads(台账.read_text(encoding="utf-8"))["意见"]}
        except Exception as e:                              # noqa: BLE001
            out.append(E("ledger_unreadable", f"意见台账.json 不可读：{e}"))

    档: dict[str, str] = {}
    可匹配 = {norm_title(t) for t in 章标题} | {norm_title(t) for t in (草稿标题 or [])}
    孤条: list[str] = []
    for tier in ("重点", "常规", "从简"):
        items = d.get(tier) or []
        if not isinstance(items, list):
            out.append(E(f"invalid_value:分量表.{tier}", f"分量表「{tier}」须为列表"))
            continue
        for entry in items:
            if isinstance(entry, dict):
                title, src = str(entry.get("标题", "")), entry.get("来源意见ID")
            else:
                title, src = str(entry), None
            k = norm_title(title)
            if k in 档 and 档[k] != tier:
                out.append(E(f"weight_tier_conflict:{title}",
                             f"分量表「{title}」同时列入 {档[k]} 与 {tier}——"
                             "check_granularity 会返 2（加载顺序决定谁生效，等于看运气）"))
            档[k] = tier
            if tier == "从简":
                if not src:
                    out.append(E(f"weight_tier_no_source:{title}",
                                 f"分量表 从简档「{title}」缺 来源意见ID——"
                                 "降档只能来自用户明确表态；check_granularity 会返 2"))
                elif known and src not in known:
                    out.append(E(f"weight_tier_bad_source:{title}",
                                 f"分量表 从简档「{title}」的 来源意见ID「{src}」不在意见台账中"))
            if 草稿标题 is not None and k and k not in 可匹配:
                孤条.append(f"{tier}档「{title}」")
    if 孤条:
        out.append(W("weight_entry_unmatched",
                     "分量表条目在章节标题与草稿小节标题里都找不到，分档对它们不生效："
                     + "；".join(孤条)))
    return out


def validate_数据来源(d, 有草稿: bool) -> list[Check]:
    """事实登记的形态判据全部来自 check_fact_safety.load_registry / build_matchers（不要在这里复制一份）。

    那边任一条目类别不合法或缺证据字段就抛 GateError → 返 2，出件当场中止；
    问题清单 1.5 记的正是「缺证据字段『来源文件』」这类出件时才暴露的错。
    """
    out: list[Check] = []
    if not isinstance(d, dict):
        return [E("fact_source_not_object", "数据来源.json 顶层不是对象")]

    if "事实型章节" not in d:
        out.append(W("fact_chapters_undeclared",
                     "数据来源.json 未声明「事实型章节」——check_fact_safety 无法区分"
                     "「编错了读者无从察觉」的章节与设计值章节，未登记项一律降为普通提示"))
    else:
        fc = d["事实型章节"]
        if not isinstance(fc, list):
            out.append(E("invalid_value:事实型章节", "「事实型章节」须为列表（草稿文件名）"))
        elif not fc:
            lvl = W if 有草稿 else I
            out.append(lvl("fact_chapters_empty",
                           "「事实型章节」为空：陈述外部世界状态的章节（现状、政策依据）"
                           "应在此列出对应草稿文件名"))

    reg = d.get("登记")
    if reg is None:
        out.append(W("fact_registry_missing", "数据来源.json 缺「登记」数组"))
    elif not isinstance(reg, list):
        out.append(E("invalid_value:登记", "「登记」须为列表"))
    else:
        for item in reg:
            if not isinstance(item, dict):
                out.append(E("invalid_value:登记项", "登记项须为对象"))
                continue
            fid = item.get("id", "?")
            cat = item.get("类别")
            if cat not in 事实类别:
                out.append(E(f"fact_bad_category:{fid}",
                             f"登记项 {fid} 的类别「{cat}」不在 {事实类别}——check_fact_safety 会返 2"))
                continue
            need = 事实证据字段[cat]
            if not (item.get("证据") or {}).get(need):
                out.append(E(f"fact_no_evidence:{fid}",
                             f"登记项 {fid}（{cat}）缺证据字段「{need}」——"
                             "没有证据的登记等于把编造合法化；check_fact_safety 会返 2"))
            if not _is_str(item.get("规范文本")):
                out.append(E(f"fact_no_text:{fid}", f"登记项 {fid} 缺「规范文本」"))
    return out


def validate_术语表(d) -> list[Check]:
    """check_report_style._terms（check_report_style.py:185-199）只读 `统一术语` 与 `例外`。

    实测：某港区项目的 术语表.json 写成了 {规范词: [别名…]} 的扁平表，
    `d.get("统一术语", {})` 取到空字典 → **阻断级的术语一致性检查静默不跑，闸照样报绿**。
    """
    out: list[Check] = []
    if not isinstance(d, dict):
        return [E("glossary_not_object", "术语表.json 顶层不是对象")]
    if "统一术语" not in d:
        out.append(W("glossary_shape_unreadable",
                     "术语表.json 无「统一术语」键——check_report_style 只读 "
                     "{统一术语: {禁用写法: 规范写法}, 例外: [固定搭配]}，"
                     "其它形状会让阻断级的术语一致性检查静默不跑"))
        return out
    uni = d["统一术语"]
    if not isinstance(uni, dict):
        out.append(E("invalid_value:统一术语", "「统一术语」须为 {禁用写法: 规范写法} 对象"))
    else:
        for k, v in uni.items():
            if not isinstance(v, str):
                out.append(E(f"invalid_value:统一术语.{k}",
                             f"「统一术语.{k}」的值须为字符串（规范写法），当前是 "
                             f"{type(v).__name__}——左禁用右规范，不是 {{规范词: [别名]}}"))
    ex = d.get("例外", [])
    if not isinstance(ex, list):
        out.append(E("invalid_value:例外", "「例外」须为列表"))
    return out


# ── 骨架 ────────────────────────────────────────────────────────────────────
_CN = "零一二三四五六七八九"


def cn_num(n: int) -> str:
    """章序号 → 中文编号（1→一，11→十一，21→二十一）。"""
    if n < 10:
        return _CN[n]
    if n < 20:
        return "十" + (_CN[n - 10] if n > 10 else "")
    return _CN[n // 10] + "十" + (_CN[n % 10] if n % 10 else "")


def 章节骨架(titles: list[str]) -> dict:
    out: dict[str, dict] = {}
    for i, t in enumerate(titles, 1):
        t = t.strip()
        out[f"{i:02d}"] = {
            "章号": i,
            "中文编号": cn_num(i),
            "标题": t,
            "draft": f"{i:02d}_{t}.md",
            "out": f"{i:02d}_{t}.docx",
        }
    return out


def 项目配置骨架(*, 项目名: str, 类型: str, 章节标题: list[str],
                 报告类型: str | None = None, 测算章启用: bool | None = None) -> dict:
    """按字段表生成骨架。必填与建议字段各带一条 `_说明` 取值口径。"""
    简称 = next((k for k in 类型全称 if k in 类型), "决策型")
    return {
        "_说明": {f.名: f.口径 for f in FIELDS if f.级别 in ("必填", "建议")},
        "_取值口径": "本文件字段的必填性与合法值由 lib/scripts/project_schema.py 定义，"
                     "由 lib/scripts/harness_doctor.py 预检。改字段先改 schema。",
        "客户名称": "（待补：客户单位全称）",
        "报告标题": 项目名,
        "报告类型": 报告类型 or 类型全称.get(简称, 类型),
        "案例标签": [],
        "框架类型": 类型全称.get(简称, 类型),
        "框架依据": "（待补：读者是谁、要回答什么、锚点案例是哪个——"
                    "见 assets/contracts/报告框架与颗粒度.md）",
        "参照案例": [],
        "参照案例说明": "尚未选案例：P1 类型路由阶段读 assets/案例资源库/index.json，"
                        "按 case_type 与 tags 选定后登记；确不参照亦须在此写明理由。",
        "草稿目录": "草稿",
        "输出目录": "输出",
        "测算章": {
            "启用": 测算章缺省.get(简称, False) if 测算章启用 is None else 测算章启用,
            "理由": "（待补：决策型按契约必有测算章；实施型可无，某市终稿即无）",
        },
        "章标题格式": "{中文编号}、{标题}",
        "保留标题编号": False,
        "单文件输出名": f"{项目名}.docx",
        "章节": 章节骨架(章节标题),
        "配图要求": {
            "整节字数门槛": 800,
            "说明": "二级节正文超此字数而一张图都没有即提示；0 = 关闭（纯文字报告）。",
        },
        "备份保留策略": {"自动快照保留个数": 1, "体积上限MB": 50},
    }


def 分量表骨架() -> dict:
    return {
        "说明": "各小节的分量档，**大纲阶段填**。从简档免下限、判上限；"
                "重点档按 HEALTH 目标写；未列出的为常规档。",
        "红线": "从简档只能来自用户明确表态，不得由撰写者自行猜测；"
                "每条须带 来源意见ID，且该 ID 必须在 assets/contracts/意见台账.json 里。",
        "重点": [],
        "从简": [],
    }


def 术语表骨架() -> dict:
    return {
        "说明": "全文统一术语。统一术语=左禁用右规范；例外=含禁用词但属行业通称、"
                "不得改写的固定搭配。由 check_report_style.py 强制。",
        "统一术语": {},
        "例外": [],
    }


def 数据来源骨架() -> dict:
    return {
        "说明": "正文里外部事实的来源登记。check_fact_safety.py 只判「登记了没有」，"
                "分类与证据由人在登记时给出。登记项三种写法：①只写 规范文本（逐字匹配）；"
                "②加 匹配.模式（正则，命中即算登记，能匹配空串的模式会被拒）；"
                "③加 匹配.别名（归一后包含判，左右不许挨着数字）。公开事实优先放进 "
                "assets/事实库/*.json 再用「引用」整库并入，项目里只留客户输入与示意值。",
        "引用": [],
        "红线": "外部事实必须有出处；示意值必须有标注句式。没有证据的登记等于把编造合法化。",
        "类别与必备证据字段": dict(事实证据字段),
        "事实型章节": [],
        "事实型章节说明": "（待补：哪些章陈述外部世界的状态，编错了读者无从察觉）",
        "登记": [],
    }


if __name__ == "__main__":
    print(f"必填字段（{len(必填字段)}）：{'、'.join(必填字段)}")
    print(f"建议字段（{len(建议字段)}）：{'、'.join(建议字段)}")
    print(f"合法框架档：{'/'.join(框架档位())}")
    print(f"八目录：{'、'.join(DIRS)}")
