#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""写后结构判据（B4）回归——12 条各配一正一反。

**为什么一条判据必须配一个"必须放行"的反例**：只写命中例，判据写得越狠测试越绿，
而误报是在真稿上才暴露的。本文件的反例大多不是想出来的，是在两份认可稿上实测到的
近形写法——「实施方式」不是排期节、清单型大表不是"用表替代叙述"、
论证式 ①②③ 列举不是"正文清单化"。改判据先改这里。

命中键与 `check_report_style.hits.append(...)` 的字符串逐字一致，
并与 `闸清单.json` 里 RS-018～028 的 `命中键` 对齐——
两份手写字符串一定漂移，这条由 test_pending_manifest_keys_match_emitted 锁死。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "lib" / "scripts"))
import check_report_style as R  # noqa: E402

MANIFEST = ROOT / "assets/contracts/闸清单.json"
# B4 的 11 条已于 2026-09-07 并入 闸清单.json（pending 文件随合并删除）；
# 下面的"pending"函数改读正表里这 11 行，测试的判据不变。
B4_IDS = {f"RS-{n:03d}" for n in range(18, 29)}


def _cats(tmp_path, text: str, *, fig_min: int = 0, stage=None) -> set[str]:
    p = tmp_path / "t.md"
    p.write_text(text, encoding="utf-8")
    return {c for c, _, _ in R.analyze(p, {}, [], fig_min, stage)}


LONG = "本段用于把汉字数堆过实质段的门槛，内容本身不承载业务含义，只作判据回归之用。"  # 38 字


# ── ① 段落开头雷同 ─────────────────────────────────────────────────────────
def test_repeated_para_opening_hit(tmp_path):
    """本轮实证的原形：连续四段「针对X…」。前 3 字取法抓不到（第 3 字就分叉），故取前 2 字。"""
    paras = "\n\n".join(f"针对{w}的现状，{LONG}" for w in ("数据", "算力", "网络", "运维"))
    assert "段落开头雷同" in _cats(tmp_path, f"## 现状分析\n\n{paras}\n")


def test_repeated_para_opening_template_pattern_hit(tmp_path):
    """「在××方面，」字面前缀各不相同，但雷同的是句式——指纹须先归一。"""
    paras = "\n\n".join(f"在{w}方面，{LONG}" for w in ("数据治理", "算力调度", "网络接入"))
    assert "段落开头雷同" in _cats(tmp_path, f"## 现状分析\n\n{paras}\n")


def test_varied_para_opening_passes(tmp_path):
    heads = ["园区负荷的构成决定了调节空间，", "从调度侧看，", "更棘手的是价格波动，", "综合来看，"]
    paras = "\n\n".join(h + LONG for h in heads)
    assert "段落开头雷同" not in _cats(tmp_path, f"## 现状分析\n\n{paras}\n")


def test_formula_definition_opening_is_exempt(tmp_path):
    """「式中…为…」是公式定义的规范起头，不算雷同（投标同款豁免）。"""
    paras = "\n\n".join(f"式中，符号{w}为该分量的取值，{LONG}" for w in ("甲", "乙", "丙"))
    assert "段落开头雷同" not in _cats(tmp_path, f"## 符号说明\n\n{paras}\n")


# ── ② 正文清单化（＝报告体契约 §〇 点名的 prose_enumeration）───────────────
def test_prose_enumeration_hit(tmp_path):
    text = ("## 平台功能\n\n平台支持负荷预测、电价预测、策略优化、报表输出、告警推送"
            "与工单流转，覆盖园区运行的主要环节。\n")
    assert "正文清单化" in _cats(tmp_path, text)


def test_argumentative_enumeration_passes(tmp_path):
    """带 ①②③ 的是论据不是对象清单；口径/范围声明本身就是结论。两条豁免各测一次。"""
    arg = ("## 取舍依据\n\n方案取舍的依据包括①建设成本、②实施工期、③运维风险、④可扩展性，"
           "四者按项目阶段加权。\n")
    scope = ("## 统计口径\n\n本章的统计口径涵盖园区自有负荷、租户负荷、充电设施负荷与储能充放电量，"
             "不含市政公共照明。\n")
    assert "正文清单化" not in _cats(tmp_path, arg)
    assert "正文清单化" not in _cats(tmp_path, scope)


# ── ③ 第一阶段含图标记（两阶段不可倒）─────────────────────────────────────
IMG = "[IMAGE: 企业商务风格示意图，横向三段式布局，左中右分别标注采集、计算与决策 | 总体流程]"


def test_visual_marker_in_text_stage_is_blocking(tmp_path):
    cats = _cats(tmp_path, f"## 总体流程\n\n{LONG}\n\n{IMG}\n", stage=False)
    assert "第一阶段含图标记" in cats
    assert R._level("第一阶段含图标记") == "阻断"


def test_visual_marker_allowed_in_figure_stage_and_undeclared(tmp_path):
    """配图期当然可以有图；未声明两阶段的项目（存量四个项目即如此）也不判。"""
    text = f"## 总体流程\n\n{LONG}\n\n{IMG}\n"
    assert "第一阶段含图标记" not in _cats(tmp_path, text, stage=True)
    assert "第一阶段含图标记" not in _cats(tmp_path, text, stage=None)


# ── ④ 同一素材多次引用 ─────────────────────────────────────────────────────
def test_duplicate_image_asset_is_blocking(tmp_path):
    a = "[IMAGE_ASSET: 素材库/AI生图/fig1.png | 图1 平台首页]"
    text = f"## 一节\n\n{LONG}\n\n{a}\n\n{LONG}\n\n{a}\n"
    cats = _cats(tmp_path, text)
    assert "同一素材多次引用" in cats
    assert R._level("同一素材多次引用") == "阻断"


def test_distinct_image_assets_pass(tmp_path):
    text = ("## 一节\n\n" + LONG + "\n\n[IMAGE_ASSET: 素材库/AI生图/fig1.png | 图1 平台首页]\n\n"
            + LONG + "\n\n[IMAGE_ASSET: 素材库/AI生图/fig2.png | 图2 告警看板]\n")
    assert "同一素材多次引用" not in _cats(tmp_path, text)


# ── ⑤ 图描述过短（仅配图期判）─────────────────────────────────────────────
def test_thin_image_prompt_hit(tmp_path):
    text = f"## 总体流程\n\n{LONG}\n\n[IMAGE: 一张流程图 | 总体流程]\n"
    assert "图描述过短" in _cats(tmp_path, text, stage=True)


def test_full_image_prompt_passes_and_text_stage_not_judged(tmp_path):
    desc = ("企业商务风格流程示意图，浅灰白背景，自左向右五个圆角矩形卡片串联，"
            "依次标注采集、清洗、对齐、建模与决策，卡片之间以中蓝粗箭头连接，"
            "底部一条横向说明条标注数据流向，全中文标注，十六比九横版")
    assert "图描述过短" not in _cats(tmp_path, f"## 流程\n\n{LONG}\n\n[IMAGE: {desc} | 总体流程]\n",
                                    stage=True)
    # 正文期本就不该有图，描述厚度交配图期判——两条判据不叠加报。
    assert "图描述过短" not in _cats(tmp_path, f"## 流程\n\n{LONG}\n\n[IMAGE: 一张流程图 | 图]\n",
                                    stage=False)


# ── ⑥ 标题跳级 ─────────────────────────────────────────────────────────────
def test_heading_level_skip_is_blocking(tmp_path):
    cats = _cats(tmp_path, f"## 父节\n\n{LONG}\n\n#### 孙节\n\n{LONG}\n")
    assert "标题跳级" in cats
    assert R._level("标题跳级") == "阻断"


def test_first_heading_deeper_than_h2_hit(tmp_path):
    assert "标题跳级" in _cats(tmp_path, f"### 直接从三级起\n\n{LONG}\n")


def test_normal_and_shallowing_heading_ladder_passes(tmp_path):
    """逐级变深合法；从四级收束回二级也合法（变浅不是跳级）。"""
    text = (f"## 父节\n\n{LONG}\n\n### 子节\n\n{LONG}\n\n#### 孙节\n\n{LONG}\n\n"
            f"## 另一父节\n\n{LONG}\n")
    assert "标题跳级" not in _cats(tmp_path, text)


# ── ⑦ 表替代叙述 ───────────────────────────────────────────────────────────
SMALL_TABLE = ("| 字段 | 含义 |\n|---|---|\n"
               "| 电价 | 分区节点的结算电价，按十五分钟粒度发布，用于策略寻优 |\n"
               "| 负荷 | 全厂用电功率，取自关口计量装置的实时采样通道 |\n"
               "| 出力 | 自备电厂机组的有功出力，含旋转备用容量信息 |\n")


def test_table_may_replace_narrative_hit(tmp_path):
    text = f"## 数据字段\n\n各字段定义如下表所示。\n\n[TABLE: 字段说明]\n\n{SMALL_TABLE}"
    assert "表替代叙述" in _cats(tmp_path, text)


def test_list_type_leaf_and_narrated_section_pass(tmp_path):
    """两个必须放行的近形：① 清单型大表（块级要素契约认可的形态，颗粒度闸也放行）；
    ② 表在、但正文照样把机制讲清楚了的小节。"""
    big = "| 字段 | 含义 |\n|---|---|\n" + "".join(
        f"| 字段{i} | 该字段的含义说明文字，用于把表撑到清单型的行数线以上 |\n" for i in range(6))
    assert "表替代叙述" not in _cats(
        tmp_path, f"## 特征清单\n\n各特征如下表所示。\n\n[TABLE: 特征清单]\n\n{big}")
    narrated = (f"## 数据字段\n\n字段设计的取舍在于粒度与可得性的平衡，{LONG}\n\n"
                f"字段的更新频率按来源分档，{LONG}\n\n[TABLE: 字段说明]\n\n{SMALL_TABLE}")
    assert "表替代叙述" not in _cats(tmp_path, narrated)


# ── ⑧ 实施阶段无时间 ───────────────────────────────────────────────────────
PHASES = ("第一阶段完成数据接入与平台部署，打通计量、调度与市场三类数据源，"
          "并完成现场点表核对与通信联调。\n\n"
          "第二阶段完成模型训练与策略上线，形成可用的日前与日内决策能力，"
          "同步建立模型评价与回溯机制。\n\n"
          "第三阶段完成全量设备接入与运营移交，进入常态化运行，"
          "并把运行指标纳入日常考核。\n")


def test_implementation_phase_lacks_time_hit(tmp_path):
    assert "实施阶段无时间" in _cats(tmp_path, f"## 实施进度\n\n本项目分三个阶段推进。\n\n{PHASES}")


def test_phases_with_schedule_pass_and_method_section_exempt(tmp_path):
    """① 标了排期就放行；② 「实施方式」讲的是怎么做不是什么时候做——
    某市认可稿有 7 个这样的小节，按标题含「实施」一刀切会全部误报。"""
    timed = PHASES.replace("第一阶段", "第一阶段（第 1—3 个月）")
    assert "实施阶段无时间" not in _cats(tmp_path, f"## 实施进度\n\n本项目分三个阶段推进。\n\n{timed}")
    method = (f"### 实施方式\n\n本模块的实施以现场勘察为起点，{LONG}\n\n"
              f"接入完成后进行联调，{LONG}\n")
    assert "实施阶段无时间" not in _cats(tmp_path, method)


# ── ⑨ 脚手架残留 ───────────────────────────────────────────────────────────
@pytest.mark.parametrize("mark", ["{{章节名}}", "（待写", "TODO", "需求落点：", "分量档："])
def test_meta_scaffold_in_body_is_blocking(tmp_path, mark):
    cats = _cats(tmp_path, f"## 一节\n\n{LONG}\n\n{mark} 这一段还没写完。\n")
    assert "脚手架残留" in cats
    assert R._level("脚手架残留") == "阻断"


def test_clean_body_has_no_scaffold(tmp_path):
    assert "脚手架残留" not in _cats(tmp_path, f"## 一节\n\n{LONG}\n\n{LONG}\n")


# ── ⑩ 长段无分层 ───────────────────────────────────────────────────────────
def _para(n_zh: int) -> str:
    seed = "园区侧的调节资源按响应速度分层组织并与市场周期对齐才能形成稳定收益机制"
    return (seed * (n_zh // len(seed) + 1))[:n_zh] + "。"


def test_long_para_without_layer_hit(tmp_path):
    assert "长段无分层" in _cats(tmp_path, f"## 调节资源\n\n{_para(420)}\n")


def test_long_para_with_subsections_and_short_para_pass(tmp_path):
    """有下级标题＝已分层；390 字在 400 线下——下限必须低到不判认可稿不合格
    （认可稿最长段 某市 365、某省 293）。"""
    layered = f"## 调节资源\n\n{_para(420)}\n\n### 储能\n\n{LONG}\n"
    assert "长段无分层" not in _cats(tmp_path, layered)
    assert "长段无分层" not in _cats(tmp_path, f"## 调节资源\n\n{_para(390)}\n")


# ── ⑪ 段落重复 ─────────────────────────────────────────────────────────────
def test_duplicated_para_hit(tmp_path):
    dup = ("非结构化采集的目标不是把所有文本存下来，而是把关键事件、时间与影响范围"
           "抽取为结构化字段，形成模型可直接使用的事件特征。")
    assert "段落重复" in _cats(tmp_path, f"## 采集\n\n{dup}\n\n### 抽取样例\n\n{dup}\n")


def test_distinct_paras_pass(tmp_path):
    a = "非结构化采集的目标是把关键事件抽取为结构化字段，形成模型可用的事件特征。"
    b = "储能系统的充放电策略按峰谷价差滚动优化，日内根据负荷预测偏差动态修正。"
    assert "段落重复" not in _cats(tmp_path, f"## 一节\n\n{a}\n\n{b}\n")


# ── ⑫ 图表连排（既有 RS-010，本包不改判据，只锁回归）───────────────────────
def test_adjacent_visuals_no_prose_hit(tmp_path):
    text = (f"## 一节\n\n{LONG}\n\n[IMAGE: 甲图的描述 | 图一]\n\n[IMAGE: 乙图的描述 | 图二]\n")
    assert "图表连排" in _cats(tmp_path, text)


def test_visuals_with_prose_between_pass(tmp_path):
    text = (f"## 一节\n\n{LONG}\n\n[IMAGE: 甲图的描述 | 图一]\n\n{LONG}\n\n"
            "[IMAGE: 乙图的描述 | 图二]\n")
    assert "图表连排" not in _cats(tmp_path, text)


# ── 清单接线：命中键 / 级别 / 钩子 / 阈值真源 ───────────────────────────────
def _manifest_rows() -> list[dict]:
    """正表 + `闸清单.pending/` 里尚未合并的批次。

    与 test_report_style.py::_manifest_rows 同口径：合并前的登记也算登记。
    本文件原先只读正表，而下面 `..._including_pending` 那条测试的名字已经许诺了要连
    pending 一起看——名不副实了一阵子，2026-09-12 升「图表连排」为阻断时才暴露：
    新级别登记在 pending，闸内 BLOCKING 已改，这条测试却照着正表的旧级别报红。
    """
    rows = json.loads(MANIFEST.read_text(encoding="utf-8"))["检查项"]
    for f in sorted((MANIFEST.parent / "闸清单.pending").glob("*.json")):
        d = json.loads(f.read_text(encoding="utf-8"))
        rows += d if isinstance(d, list) else d.get("检查项", [])
    return rows


def _pending_rows() -> list[dict]:
    return [r for r in _manifest_rows() if r["检查项ID"] in B4_IDS]


def test_pending_manifest_keys_match_emitted():
    """pending 里的 `命中键` 必须与闸实际 hits.append 的字符串逐字相同。

    照 test_report_style.py::test_manifest_keys_match_emitted_categories 的写法，
    但对着尚未合并的 B4.json——漂移的后果是该项声称进钩子却被 `--hook` 静默过滤掉。
    """
    import re
    src = (ROOT / "lib/scripts/check_report_style.py").read_text(encoding="utf-8")
    emitted = set(re.findall(r'hits\.append\(\(\s*"([^"]+)"', src))
    keys = {r["命中键"] for r in _pending_rows()}
    assert keys <= emitted, f"pending 里有闸不发的命中键：{sorted(keys - emitted)}"
    assert len(keys) == len(_pending_rows()) == 11, "B4 应登记 11 条新命中键"


def test_pending_does_not_redeclare_existing_items():
    """第 12 条是既有的「图表连排」（RS-010），判据未改故不重复登记——
    重复登记会在 闸清单.json 里造出两行同名命中键。"""
    old = {r["命中键"] for r in _manifest_rows()
           if r["程序"] == "check_report_style" and r["检查项ID"] not in B4_IDS}
    assert not (old & {r["命中键"] for r in _pending_rows()}), "B4 条目与既有条目有同名命中键"
    assert "图表连排" in old


def test_blocking_set_matches_manifest_including_pending():
    """闸内 BLOCKING 与「闸清单 + pending」的级别一致——两处各写一份同样会漂移。"""
    rows = [r for r in _manifest_rows() if r["程序"] == "check_report_style"]
    want = {r["命中键"] for r in rows
            if r["级别"] == "阻断" and not r["命中键"].startswith("（")}
    assert R.BLOCKING == want, (f"闸内 BLOCKING 与清单不符：\n"
                               f"  闸内多出 {sorted(R.BLOCKING - want)}\n"
                               f"  清单多出 {sorted(want - R.BLOCKING)}")


def test_all_new_items_are_hooked():
    """B4 的 11 条都在落盘那一刻单文件可判，故全部进钩子（闸协议三·五节）。"""
    assert all(r["进hook"] for r in _pending_rows())
    assert all(r["进dry_run"] and r["进release"] for r in _pending_rows())


def test_thresholds_come_from_single_source():
    """新判据的每个数值都必须来自 颗粒度基准.json，代码里不得再写一份。"""
    base = json.loads((ROOT / "assets/contracts/颗粒度基准.json").read_text(encoding="utf-8"))
    r = base["报告体"]
    pairs = {
        "段落开头雷同_前缀汉字数": R.REPEAT_PREFIX_ZH,
        "段落开头雷同_最少连续段": R.REPEAT_RUN_MIN,
        "段落开头雷同_全节占比": R.REPEAT_RATIO,
        "段落开头雷同_全节最少段数": R.REPEAT_SEC_MIN,
        "清单化_并列项最少数": R.ENUM_ITEMS_MIN,
        "清单化_并列项最长汉字": R.ENUM_ITEM_MAX_ZH,
        "图描述最少汉字": R.IMG_DESC_MIN_ZH,
        "表替代叙述_正文段上限": R.TABLE_PARA_MAX,
        "长段汉字上限": R.LONG_PARA_ZH,
        "段落重复_相似度阈值": R.DUP_SIM,
        "实施节最少汉字": R.SCHED_MIN_ZH,
    }
    for k, v in pairs.items():
        assert k in r, f"颗粒度基准.json 的报告体节缺键：{k}"
        assert r[k]["值"] == v, f"{k}：真源 {r[k]['值']} ≠ 闸内 {v}"
    assert R.BIG_TABLE_ROWS == base["颗粒度"]["BIG_TABLE_ROWS"]["值"], \
        "清单型行数线要复用颗粒度闸的同一个键，不得另造"


def test_image_desc_threshold_single_source():
    """「图描述过短」在 gen_image（IG-001，可选自查）与本闸（进流水线）各有一个入口，
    数字必须是同一个——两份手写的数字一定漂移，这是本仓修过多次的病。"""
    import gen_image
    assert gen_image.MIN_DESC_ZH == R.IMG_DESC_MIN_ZH, \
        "gen_image.MIN_DESC_ZH 与 报告体.图描述最少汉字 不一致：合并到 颗粒度基准.json 这一个真源"


# ── 认可稿回归：新判据在两份认可稿上不得有阻断级命中 ───────────────────────
CASES = sorted((ROOT / "assets/案例资源库").glob("*/原文.md"))
NEW_KEYS = {"段落开头雷同", "正文清单化", "第一阶段含图标记", "同一素材多次引用", "图描述过短",
            "标题跳级", "表替代叙述", "实施阶段无时间", "脚手架残留", "长段无分层", "段落重复"}


@pytest.mark.parametrize("case", CASES, ids=lambda p: p.parent.name)
def test_accepted_cases_have_no_new_blocking_hits(case):
    """闸是地板不是天花板：下限不得把认可稿判成不合格。

    实测（2026-09-07）：某市 18 处提示（清单化 11 / 表替代叙述 2 / 开头雷同 3 / 段落重复 2）、
    某省 1 处提示（开头雷同）、某港区简版 0 处；三份**阻断级均为 0**。
    某市那 2 处段落重复是认可稿自己的真缺陷（第 318 与 322 行整段重复）。
    """
    hits = [(k, ln) for k, ln, _ in R.analyze(case, {}, [], 0, None) if k in NEW_KEYS]
    blocking = [h for h in hits if R._level(h[0]) == "阻断"]
    assert not blocking, f"{case.parent.name} 上新判据有阻断级命中：{blocking}"
