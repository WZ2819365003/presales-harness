#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""锚点标尺：把任意成品 docx 与两份认可稿（及任意入库案例）并排量、只报告不阻断。

**为什么要有它**（`docs/harness完善规划_2026-09-07.md` 一.1/一.2、三·D1）：
两份认可稿实测出的 8 项指标（正文汉字 / 段:图:表 / 视觉密度 / 图表邻接主模式占比 /
图后紧跟标题数 / 图图相邻数 / 段长中位 / 零图节占比）此前只写在规划文档里，
没有任何一条命令能把它们从案例库现算出来，也没有任何脚本让新产出的 docx 跟这两把
尺子对一眼。"锚点数值不写死、从案例库 `结构.json` 现算"是本脚本的第一约束。

**两套既有能力各取所长，不重写、不新起一套 XML 解析**：
  · `measure_docx.py`（A1 留给本包的孤儿）——已会算正文汉字/段长中位/内嵌图/表格数，
    本脚本 import 它，只用来对目标 docx 的规模数字做一次交叉校验，印在报告末尾。
    它**不**保留文档阅读顺序（各类计数各自用正则扫全文），算不出邻接模式与
    分节零图占比，这是它"缺"的部分，交叉校验区已注明。
  · `docx_case_ingest.parse_docx()`——案例入库时用来生成 `结构.json` 的同一个解析器，
    对任意 docx 跑一遍会得到与 `结构.json` 完全同构（且已验证逐字段一致）的
    `{blocks, statistics}`，天然保留文档顺序与分节归属。本脚本用它做**唯一**的
    主数据源：目标现跑一遍，锚点直接读已入库的 `结构.json`（两者是同一函数的
    输出，互相可比）。

**8 项指标的计算口径**（对 `blocks` 里的每个条目按类别归一为 P(正文段)/I(图)/
T(表)/H(标题) 后，在文档原始顺序上滚一遍）：
  1. 正文汉字 —— 汉字数 ≥15 的正文段（P 类）长度之和，与 `measure_docx` 同口径。
  2. 段:图:表 —— 同上过滤后的 P 段数 : I 数 : T 数。
  3. 视觉密度 —— (I+T) / (正文汉字/1000)。
  4. 图表邻接主模式占比 —— 每个 I/T 块前后紧邻的块都是 P（"三明治"）的比例，
     覆盖投标 harness `_route_density_baseline` same-idea 的"叙事节奏"信号。
  5. 图后紧跟标题占比 —— I 块的下一块直接是 H 的比例（图后没有收束段）。
  6. 图图相邻占比 —— I 块的下一块也是 I 的比例。
  7. 段长中位 —— 同 ①过滤集合的汉字数中位。
  8. 零图节占比 —— `statistics.section_density`（按二级节分桶，`docx_case_ingest`
     既有的 `_density_key` 逻辑）里 figures=0 的桶占比；剔除"未分章"（标题前的
     封面/摘要残段，不是真正的"节"）。

**判定**：达标线 = 0.7×锚点（`_route_density_baseline` 同一系数）。"零图节占比" /
"图图相邻占比" / "图后紧跟标题占比" 是"越低越好"的反向项，达标线改为
`≤ 锚点 / 0.7`。**恒 exit 0**——这是验收报告，不是闸，不写进 `闸清单.json`。

用法:
    python3 lib/scripts/measure_against_anchor.py <docx>
    python3 lib/scripts/measure_against_anchor.py --project <项目目录>
    python3 lib/scripts/measure_against_anchor.py <docx> --anchor <案例ID>
    python3 lib/scripts/measure_against_anchor.py <docx> --json
退出码: 恒 0（文件/案例解析失败等执行错误返 2，与判定结果无关）
"""
from __future__ import annotations

import argparse
import json
import re
import statistics as st
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import measure_docx  # noqa: E402 —— A1 留给本包的既有件，只 import 不重写
from kb_vendor import ooxml_doc as DCI  # noqa: E402 —— 唯一的顺序保留解析器：知识库 vendored 副本，与案例入库同源（K4）
from _paths import HARNESS_ROOT, _DIR_ALIASES  # noqa: E402

CASE_ROOT = HARNESS_ROOT / "assets" / "案例资源库"
INDEX = CASE_ROOT / "index.json"

# 两份认可稿——第一节.1 点名的固定参照列。只固定"是哪两个案例"，
# 不固定它们的数值：数值每次现读 结构.json 现算。
ANCHOR_JIANGXI = "某综合能源综合能源管理平台"   # 决策型
ANCHOR_BAOTOU = "某铝业分区电价预测"        # 实施型
FIXED_ANCHORS = [
    (ANCHOR_JIANGXI, "决策型"),
    (ANCHOR_BAOTOU, "实施型"),
]
# 框架类型 → 默认锚点 case_id 的静态部分；简报型没有固定 case_id，
# 按 index.json 里 case_type 含"简报"动态找（该案例尚未入库时降级为"无判定"）。
FRAMEWORK_DEFAULT = {"决策型": ANCHOR_JIANGXI, "实施型": ANCHOR_BAOTOU}

HAN = re.compile(r"[一-鿿]")

# 8 项指标里"越低越好"的反向项：达标线改成 ≤ 锚点 / 0.7。
REVERSE_METRICS = {"零图节占比", "图图相邻占比", "图后紧跟标题占比"}
PASS_RATIO = 0.7


# ── 目录解析（脚本可能对着任意项目目录跑，不依赖 DATA_ROOT）──────────────────
def _resolve_subdir(root: Path, kind: str) -> Path:
    for name in _DIR_ALIASES.get(kind, (kind,)):
        p = root / name
        if p.is_dir():
            return p
    return root / _DIR_ALIASES.get(kind, (kind,))[0]


def _find_project_docx(root: Path) -> Path:
    out_dir = _resolve_subdir(root, "输出")
    if not out_dir.is_dir():
        raise FileNotFoundError(f"{root} 下没有 输出/ 目录，还没出过件")
    cands = [p for p in out_dir.glob("*.docx") if not p.name.startswith("~$")]
    if not cands:
        raise FileNotFoundError(f"{out_dir} 下没有 .docx，还没出过件")
    cfg_dir = _resolve_subdir(root, "配置")
    cfg_file = cfg_dir / "项目配置.json"
    preferred = None
    if cfg_file.exists():
        try:
            name = json.loads(cfg_file.read_text(encoding="utf-8")).get("单文件输出名")
            if name:
                hit = out_dir / name
                if hit in cands:
                    preferred = hit
        except Exception:                                     # noqa: BLE001
            pass
    return preferred or max(cands, key=lambda p: p.stat().st_mtime)


def _project_framework_type(root: Path) -> str:
    cfg_dir = _resolve_subdir(root, "配置")
    cfg_file = cfg_dir / "项目配置.json"
    if not cfg_file.exists():
        return ""
    try:
        return json.loads(cfg_file.read_text(encoding="utf-8")).get("框架类型", "") or ""
    except Exception:                                          # noqa: BLE001
        return ""


# ── 案例库 ───────────────────────────────────────────────────────────────
def _load_index() -> dict:
    return json.loads(INDEX.read_text(encoding="utf-8"))


def _case_document(case_id: str) -> dict:
    """读 `<案例>/结构.json`——与 `docx_case_ingest.parse_docx()` 同构的 {blocks, statistics}。"""
    f = CASE_ROOT / case_id / "结构.json"
    if not f.exists():
        raise FileNotFoundError(f"案例库无此案例或未入库 结构.json：{case_id}")
    return json.loads(f.read_text(encoding="utf-8"))


def _briefing_case_id() -> str | None:
    """简报型的默认锚点——不固定 case_id，按 index.json 现查 case_type 含"简报"的案例。"""
    for c in _load_index().get("cases", []):
        if "简报" in (c.get("case_type") or ""):
            return c["case_id"]
    return None


# ── 8 项指标 ────────────────────────────────────────────────────────────
def _category(block: dict) -> str | None:
    if block.get("type") == "table":
        return "T"
    if block.get("type") == "heading":
        return "H"
    if block.get("image_relationship_ids"):
        return "I"
    if block.get("type") == "paragraph" and block.get("text"):
        return "P"
    return None


def compute_metrics(document: dict) -> dict:
    """从 {blocks, statistics}（parse_docx 输出或同构的 结构.json）现算 8 项指标。"""
    blocks = document.get("blocks", [])
    cats = [c for c in (_category(b) for b in blocks) if c]

    # ① 正文汉字 / ② 段:图:表 / ⑦ 段长中位 —— 与 measure_docx 同口径：
    # 只数正文段（P 类），汉字 ≥15 才计入，题注/过渡段不计。
    para_lens = sorted(
        len(HAN.findall(b["text"]))
        for b in blocks
        if _category(b) == "P" and len(HAN.findall(b["text"])) >= 15
    )
    body_han = sum(para_lens)
    n_para, n_fig, n_tbl = len(para_lens), cats.count("I"), cats.count("T")
    median_len = st.median(para_lens) if para_lens else 0
    density = (n_fig + n_tbl) / (body_han / 1000) if body_han else 0.0

    # ④⑤⑥ 邻接模式 —— 在完整类别序列上滚一遍，各 I/T 块看前后紧邻块的类别。
    n = len(cats)
    sandwich = fig_then_heading = fig_fig = 0
    total_visual = 0
    for i, c in enumerate(cats):
        prev = cats[i - 1] if i > 0 else None
        nxt = cats[i + 1] if i < n - 1 else None
        if c in ("I", "T"):
            total_visual += 1
            if prev == "P" and nxt == "P":
                sandwich += 1
        if c == "I" and nxt == "H":
            fig_then_heading += 1
        if c == "I" and nxt == "I":
            fig_fig += 1
    adjacency_ratio = sandwich / total_visual if total_visual else 0.0
    fig_heading_ratio = fig_then_heading / n_fig if n_fig else 0.0
    fig_fig_ratio = fig_fig / n_fig if n_fig else 0.0

    # ⑧ 零图节占比 —— section_density 按二级节分桶（docx_case_ingest._density_key
    # 已有的桶名），剔除"未分章"（标题前的封面/摘要残段，不是真正的节）。
    sd = (document.get("statistics") or {}).get("section_density") or {}
    sd = {k: v for k, v in sd.items() if k != "未分章"}
    total_sections = len(sd)
    zero_fig_sections = sum(1 for v in sd.values() if (v.get("figures", 0) or 0) == 0)
    zero_fig_ratio = zero_fig_sections / total_sections if total_sections else 0.0

    return {
        "正文汉字": body_han,
        "段": n_para, "图": n_fig, "表": n_tbl,
        "视觉密度": density,
        "图表邻接主模式占比": adjacency_ratio,
        "图后紧跟标题占比": fig_heading_ratio, "图后紧跟标题数": fig_then_heading,
        "图图相邻占比": fig_fig_ratio, "图图相邻数": fig_fig,
        "段长中位": median_len,
        "零图节占比": zero_fig_ratio, "零图节数": zero_fig_sections, "节总数": total_sections,
    }


# ── 判定 ────────────────────────────────────────────────────────────────
ITEMS = [
    ("正文汉字", "正文汉字", "{:,.0f}"),
    ("段:图:表", None, None),               # 组合展示，判定见下方特殊处理
    ("视觉密度", "视觉密度", "{:.2f}"),
    ("图表邻接主模式占比", "图表邻接主模式占比", "{:.1%}"),
    ("图后紧跟标题占比", "图后紧跟标题占比", "{:.1%}"),
    ("图图相邻占比", "图图相邻占比", "{:.1%}"),
    ("段长中位", "段长中位", "{:.0f}"),
    ("零图节占比", "零图节占比", "{:.1%}"),
]


def _verdict(name: str, target: float, anchor: float) -> tuple[bool, str]:
    if anchor == 0:
        # 反向项的锚点为 0：目标同为 0 才算达标；正向项锚点为 0 时门槛天然为 0，恒达标。
        if name in REVERSE_METRICS:
            ok = target <= 0
            return ok, "锚点为 0，需同为 0"
        return True, "锚点为 0，门槛为 0"
    if name in REVERSE_METRICS:
        threshold = anchor / PASS_RATIO
        ok = target <= threshold
        return ok, f"≤{threshold:.3f}"
    threshold = anchor * PASS_RATIO
    ok = target >= threshold
    return ok, f"≥{threshold:.3g}"


def judge(target: dict, anchor: dict) -> dict:
    """target 对 anchor 逐项判定，返回 {指标: {ok, note, ratio}}。"""
    out: dict[str, dict] = {}
    for name in ("正文汉字", "视觉密度", "图表邻接主模式占比",
                 "图后紧跟标题占比", "图图相邻占比", "段长中位", "零图节占比"):
        ok, note = _verdict(name, target[name], anchor[name])
        if anchor[name]:
            ratio = target[name] / anchor[name]
        else:
            ratio = 1.0 if target[name] == 0 else float("inf")
        out[name] = {"ok": ok, "note": note, "ratio": ratio}
    # "段:图:表"是组合项：段/图/表三个子量各自套正向 0.7×，三者皆过才算达标。
    sub_ok = []
    for k in ("段", "图", "表"):
        ok, _ = _verdict(k, target[k], anchor[k])
        sub_ok.append(ok)
    out["段:图:表"] = {"ok": all(sub_ok), "note": "段/图/表三项均需 ≥0.7×", "ratio": None}
    return out


# ── 展示 ────────────────────────────────────────────────────────────────
def _fmt(name: str, metrics: dict) -> str:
    if name == "段:图:表":
        return f"{metrics['段']}:{metrics['图']}:{metrics['表']}"
    fmt = {n: f for n, _, f in ITEMS}[name]
    return fmt.format(metrics[name])


def print_report(target_path: Path, target_metrics: dict,
                  anchors: list[tuple[str, str, dict]],
                  primary: tuple[str, str, dict] | None,
                  primary_reason: str,
                  measure_docx_ref: dict | None) -> None:
    print("\n" + "═" * 78)
    print(f"  锚点标尺 · {target_path.name}")
    print("═" * 78)

    header = ["指标", "实测"] + [f"{label}({tag})" for label, tag, _ in anchors]
    if primary:
        header.append("判定")
    widths = [max(len(h), 12) for h in header]
    widths[0] = 18

    def _row(cells: list[str]) -> str:
        return "  ".join(c.ljust(w) for c, w in zip(cells, widths))

    print(_row(header))
    print("─" * 78)

    verdicts = judge(target_metrics, primary[2]) if primary else {}
    for name, _, _ in ITEMS:
        row = [name, _fmt(name, target_metrics)]
        for _, _, m in anchors:
            row.append(_fmt(name, m))
        if primary:
            v = verdicts[name]
            mark = "✅达标" if v["ok"] else "⚠️偏离"
            row.append(f"{mark}({v['note']})" if not v["ok"] else mark)
        print(_row(row))

    print("─" * 78)
    if primary:
        label, tag, _ = primary
        n_ok = sum(1 for v in verdicts.values() if v["ok"])
        print(f"判定锚点：{label}（{tag}）—— {primary_reason}")
        print(f"达标 {n_ok}/{len(verdicts)}")
    else:
        print("未指定 --project 或 --anchor，仅并排对照，不出判定。")
        print("可加 --anchor <案例ID> 指定案例库中任意入库案例作判定锚点，")
        print(f"当前可选：{'、'.join(c['case_id'] for c in _load_index().get('cases', []))}")

    if measure_docx_ref:
        print("─" * 78)
        print("交叉校验（measure_docx.py，仅核对规模数字，非本表数据源；")
        print("它不保留文档阅读顺序，算不出邻接模式与分节零图占比）：")
        print(f"  正文汉字 {measure_docx_ref['正文汉字']:,}　"
              f"段长中位 {measure_docx_ref['段长中位']:.0f}　"
              f"内嵌图 {measure_docx_ref['内嵌图']}　表格 {measure_docx_ref['表格总数']}")
        drift = abs(measure_docx_ref["正文汉字"] - target_metrics["正文汉字"])
        if target_metrics["正文汉字"] and drift / target_metrics["正文汉字"] > 0.05:
            print(f"  ⚠️  与本表正文汉字偏差 {drift:,}（>5%），多半是两套标题识别口径不同"
                  "（parse_docx 的编号式标题识别 vs measure_docx 的样式 ID 识别）。")

    print("═" * 78)
    print("只做验收报告，不阻断（本脚本恒 exit 0）")
    print("═" * 78 + "\n")


def build_json_report(target_path, target_metrics, anchors, primary, primary_reason) -> dict:
    verdicts = judge(target_metrics, primary[2]) if primary else None
    return {
        "文件": str(target_path),
        "实测": target_metrics,
        "锚点": {label: m for label, _, m in anchors},
        "判定锚点": primary[0] if primary else None,
        "判定锚点理由": primary_reason,
        "判定": verdicts,
    }


# ── 主流程 ──────────────────────────────────────────────────────────────
def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="锚点标尺——只报告，不阻断")
    ap.add_argument("docx", nargs="?", help="要量测的 docx；缺省须给 --project")
    ap.add_argument("--project", default=None, help="项目目录；取其 输出/*.docx")
    ap.add_argument("--anchor", default=None,
                    help="额外并排的第三个锚点，取 案例资源库/index.json 的 case_id")
    ap.add_argument("--json", action="store_true", help="以 JSON 输出")
    a = ap.parse_args(argv)

    # --project 独立于 docx 定位：既可能只用来找 输出/*.docx（不给 docx 时），
    # 也可能只用来提供 框架类型 上下文（docx 显式给了、但仍想让锚点自动选）。
    project_root: Path | None = Path(a.project).resolve() if a.project else None
    try:
        if a.docx:
            target_path = Path(a.docx).resolve()
            if not target_path.exists():
                print(f"❌ 文件不存在: {target_path}")
                return 2
        elif project_root is not None:
            target_path = _find_project_docx(project_root)
        else:
            print(__doc__.strip())
            return 2
    except FileNotFoundError as e:
        print(f"❌ {e}")
        return 2

    try:
        document = DCI.parse_docx(target_path)
    except Exception as e:                                       # noqa: BLE001
        print(f"❌ 解析失败：{type(e).__name__}: {e}")
        return 2
    target_metrics = compute_metrics(document)

    try:
        measure_docx_ref = measure_docx.measure(target_path)["规模"]
        measure_docx_ref = {
            "正文汉字": measure_docx_ref["正文汉字"],
            "段长中位": measure_docx_ref["段落汉字_中位"],
            "内嵌图": measure_docx_ref["内嵌图"],
            "表格总数": measure_docx_ref["表格总数"],
        }
    except Exception:                                              # noqa: BLE001
        measure_docx_ref = None

    # 三列固定+可选锚点
    anchors: list[tuple[str, str, dict]] = []
    for case_id, tag in FIXED_ANCHORS:
        try:
            anchors.append((case_id, tag, compute_metrics(_case_document(case_id))))
        except FileNotFoundError as e:
            print(f"⚠️  {e}")
    if a.anchor and a.anchor not in (ANCHOR_JIANGXI, ANCHOR_BAOTOU):
        try:
            anchors.append((a.anchor, "指定", compute_metrics(_case_document(a.anchor))))
        except FileNotFoundError as e:
            print(f"❌ {e}")
            return 2

    # 判定锚点：--anchor 显式覆盖 > 项目 框架类型 自动选 > 无（只对照不判定）
    primary: tuple[str, str, dict] | None = None
    primary_reason = ""
    if a.anchor:
        hit = next((x for x in anchors if x[0] == a.anchor), None)
        if hit is None:
            try:
                hit = (a.anchor, "指定", compute_metrics(_case_document(a.anchor)))
                anchors.append(hit)
            except FileNotFoundError as e:
                print(f"❌ {e}")
                return 2
        primary = hit
        primary_reason = "--anchor 显式指定"
    elif project_root is not None:
        ftype = _project_framework_type(project_root)
        matched = next((k for k in FRAMEWORK_DEFAULT if k in ftype), None)
        if matched:
            case_id = FRAMEWORK_DEFAULT[matched]
            primary = next(x for x in anchors if x[0] == case_id)
            primary_reason = f"项目配置.框架类型={ftype!r} → {matched}"
        elif "简报型" in ftype:
            bid = _briefing_case_id()
            if bid:
                primary = (bid, "简报型", compute_metrics(_case_document(bid)))
                anchors.append(primary)
                primary_reason = f"项目配置.框架类型={ftype!r} → 简报型"
            else:
                primary_reason = "简报型锚点尚未入库（见 index.json），暂不出判定"
        else:
            primary_reason = f"项目配置.框架类型={ftype!r} 未匹配任何已入库锚点，暂不出判定"

    if a.json:
        print(json.dumps(
            build_json_report(target_path, target_metrics, anchors, primary, primary_reason),
            ensure_ascii=False, indent=1))
    else:
        print_report(target_path, target_metrics, anchors, primary, primary_reason, measure_docx_ref)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:                                          # noqa: BLE001
        print(f"❌ measure_against_anchor 执行错误：{type(e).__name__}: {e}")
        sys.exit(2)
