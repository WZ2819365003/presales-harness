#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""颗粒度闸——按叶子小节分型核厚度。

为什么需要它：本 Harness 原有七道闸全是形式闸（口语、编号、目录、同步、指纹），
没有一道问"够不够厚"。实测——算电协同一稿七道闸全绿，叶子小节却只有认可稿的一半：
二级叶子 317 字（某省认可稿 598），三级叶子 165 字（某市认可稿 326）。
闸只查有没有、不查好不好，等于没查。

与投标 Harness 的 check_effective_thickness.py 的两处关键差异：
  ① **二级节计入**。投标那版 `depth >= 3` 才进统计，二级节直接不可见。
     售前的 `报告框架与颗粒度.md` 明确论证性内容切到二级为止，
     照搬会让整章二级节报"叶子 0 个"然后假绿（算电协同 1/2/8/9 章即如此）。
  ② **清单型单列一档**。某市有大量"正文两句 + 一张 20 行特征表"的小节，
     内容在表里，不是薄。按统一字数下限量某市会误判 59%，
     把认可稿判成不合格的闸没人会信，很快就被绕过去。

阈值取自两份认可稿实测（见 assets/contracts/块级要素契约.md 第一节），
不借用投标标书口径——技术标每叶子更密，照搬会把售前写成标书腔。

2026-09-07 三处升级（问题清单 4.3：内容在表里的节按正文量必逼注水）：
  ① 字数下限改按**有效内容量**＝正文汉字 ＋ 表格文字量 × 折算系数；段数下限不动。
  ② 二级叶子含 ≥BIG_TABLE_ROWS 行表**且正文至少一段**时按清单型判，输出标明。
  ③ 出「图文节奏」情报行（连续 N 个实质段之间无图表）。默认不参与退出码——
     阈值未在本 Harness 的认可稿上标定，见 DRY_STREAK_EXITS。

用法:
    python3 lib/scripts/check_granularity.py [草稿/*.md ...]     # 体检，恒 0
    python3 lib/scripts/check_granularity.py --strict            # 撰写后硬检查点，不达标非 0
退出码: 0 通过 / 1 仅提示级（从简档写胖） / 2 有薄小节或执行错误
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _paths import HARNESS_ROOT, project_dir  # noqa: E402


class GateError(Exception):
    """闸的输入损坏。按闸协议属执行错误级，返 2。"""

# ── 阈值单一真源 ────────────────────────────────────────────────────────────
# 全部数值阈值来自 assets/contracts/颗粒度基准.json，本文件不得再有硬编码。
# 起因：块级要素契约写 L2 ≥3段/450字，代码却按 2段/250字判——写作子代理拿一套标准、
# 机械闸拿另一套，两边都以为自己对。契约里的阈值表现由 build_threshold_table.py 生成。
def _base() -> dict:
    import json
    f = HARNESS_ROOT / "assets" / "contracts" / "颗粒度基准.json"
    if not f.exists():
        raise GateError(f"阈值真源缺失：{f}")
    try:
        return json.loads(f.read_text(encoding="utf-8"))
    except Exception as e:                       # noqa: BLE001
        raise GateError(f"颗粒度基准.json 解析失败：{e}") from e


def _thr(*path, default=None):
    """按路径取阈值；叶子若是 {值,来源,已标定} 结构则取「值」。"""
    node = _base()
    for k in path:
        if not isinstance(node, dict) or k not in node:
            if default is not None:
                return default
            raise GateError(f"阈值真源缺项：{'.'.join(path)}")
        node = node[k]
    return node["值"] if isinstance(node, dict) and "值" in node else node


def _uncalibrated(*path) -> bool:
    node = _base()
    for k in path:
        node = node.get(k, {}) if isinstance(node, dict) else {}
    return isinstance(node, dict) and node.get("已标定") is False


# ── 分型阈值 ──────────────────────────────────────────────────────────────────
# 全部由两份认可稿实测标定，取"下四分位附近"作硬下限、中位作健康目标——
# 下限必须低到不会把认可稿判成不合格，否则闸没有公信力，很快就被绕过去。
#   某省(决策型) L2无大表 15个：字中位 555 / 下四分位 489，段中位 4 / 下四分位 4
#   某市(实施型) L2无大表 26个：字中位 400
#   某市(实施型) L3无大表 30个：字中位 389 / 下四分位 209，段中位 3 / 下四分位 2
# 改这里之前先重跑标定（见文件末尾 --calibrate），别凭感觉调。
def _lv(d: dict) -> dict:
    """JSON 的层级键是字符串 "2"/"3"，代码按 int 用；值是 list，代码按 tuple 用。"""
    return {k: {int(lv): tuple(v) for lv, v in sub.items()} for k, sub in d.items()}


# 报告类型 → 叶子层级 → (最少实质段, 最少中文字)
# 取下四分位而非中位：下限只用来拦"明显没写完"，达标线由 HEALTH 指引，
# 压在中位会让认可稿里正常偏短的小节成片报红，闸就没人信了。

# 模块级常量在 import 期求值，异常会绕开 __main__ 的 try/except，Python 直接返 1——
# 于是"阈值真源损坏"被读成"提示"。改为记下错误、由 main() 开头判定返 2。
_THR_ERROR: str | None = None

try:
    FLOORS = _lv(_thr("颗粒度", "FLOORS"))
    HEALTH = _lv(_thr("颗粒度", "HEALTH"))
except GateError as _e:
    FLOORS = HEALTH = {}
    _THR_ERROR = str(_e)


# ── 分量分档（2026-08-19 建）────────────────────────────────────────────────
# 为什么要有：本闸原先只有下限，没有上限，也不分重点节与次要节。单向加压的结果是
# 次要小节被写到与核心小节一样厚，用户在四轮意见里因此 10 次要求压缩——
#   「你写这么多是越界的」「不是重点，简单叙述一下即可」「你时效方面写太多了，顶多留 2 段」
# 这些压缩要求是闸逼出来的，不是写作者自发写胖的。**闸在帮倒忙，这比闸缺席更糟**。
# 处置：大纲阶段给每个小节标档，`从简` 档免下限、改判上限。
# 档位由项目 `配置/分量表.json` 声明：{"从简": ["标题…"], "重点": ["标题…"]}，缺省 常规。
# 从简档五维独立上限——不做量纲合成（汉字数、表行、公式块、图表数量纲不同，
# 相加后与"400字"比较没有意义）。任一维超限即提示。
CEIL = (_thr("颗粒度", "从简档上限") if not _THR_ERROR
        else {k: 0 for k in ("实质段数", "正文汉字", "表格文字量", "公式块数",
                             "图表数", "最少实质段")})
CEIL = {k: (v["值"] if isinstance(v, dict) and "值" in v else v)
        for k, v in CEIL.items() if k != "标定状态"}

BIG_TABLE_ROWS = _thr("颗粒度", "BIG_TABLE_ROWS") if not _THR_ERROR else 5
MIN_PARA_ZH = _thr("颗粒度", "MIN_PARA_ZH") if not _THR_ERROR else 40

# ── 有效内容量（2026-09-07 建，问题清单 4.3）────────────────────────────────
# 起因：某港区「投资匡算」在大纲阶段标了重点档，写完才发现这一节的内容主体在投资表里，
# 正文按健康目标量必然逼出注水，只好回头降档并在分量表里记订正理由。
# 根子是判据量错了对象：**下限要问的是"这一节交代清楚了没有"，不是"正文敲了多少字"**——
# 表里的口径、参数、金额同样是交代。于是字数下限改按
#     有效内容量 ＝ 正文汉字 ＋ 表格文字量 × 折算系数
# 判。折算而不是全额计入，是因为表格单元格的信息密度高于正文（三五个字顶一句话），
# 全额计入等于承认"一张大表可以顶掉正文"，那正是要防的另一头。
# **段数下限一步不让**——表不能顶段：只有表没有段的节缺的是定位段与边界段，那是真薄。
TBL_COEF = _thr("颗粒度", "表格文字折算系数") if not _THR_ERROR else 0.5

# ── 图文节奏（水文信号，非判决）──────────────────────────────────────────
# 连续 N 个实质段之间不出现任何图表 → 节奏偏枯。判据借自投标 Harness 的
# check_effective_thickness，**阈值没跟着借**：实测两份认可稿的最长无图表段串是
# 8（某省）与 22（某市），锚点稿 8，初值 4 在真稿上普遍命中。
# 所以它默认只出情报行、不参与退出码——一个恒返 1 的提示等于没有提示。
# 标定之后把 颗粒度基准.json 的「节奏提示进退出码」置 true 即成提示级，代码不用改。
DRY_STREAK = _thr("颗粒度", "节奏无图表段数") if not _THR_ERROR else 4
DRY_STREAK_EXITS = bool(_thr("颗粒度", "节奏提示进退出码")) if not _THR_ERROR else False
# 小结/结语类叶子天然短——它的职责是收束不是展开（某市每个实施章末尾都有，
# 实测 196~208 字）。按论述型量必然报红，豁免。
EXEMPT_TITLE = re.compile(r"(小结|结语|本章小结|结论)\s*$")

KIND_LABEL = {
    "L2": "论证型二级",
    "L3": "论述型三级",
    "LIST": "清单型",
    "COST": "测算型",
}


def cjk(s: str) -> int:
    return len(re.findall(r"[一-鿿]", s))


# 标题里带 4.2.1 这类点分编号时，层级以编号段数为准，井号数不作数。
# 成品 docx 转出来的 md 常把 3.3 与 3.3.1 压成同一级井号——层级信息在编号里，
# 不派生就会把父节 3.3 当成叶子，报出"0段/0字"的假薄（某市实测踩到）。
_NUM_RE = re.compile(r"^(\d+(?:\.\d+)+)\s*")


def _depth_of(hashes: int, title: str) -> int:
    m = _NUM_RE.match(title)
    if m:
        return len(m.group(1).split("."))
    return hashes


def _is_cost_chapter(md: Path) -> bool:
    """测算章的叶子走 测算章骨架.json，不套论述型下限。"""
    return bool(re.search(r"测算|成本与收益|收益与成本", md.stem))


def analyze(md: Path, rtype: str = "决策型") -> dict:
    lines = md.read_text(encoding="utf-8").splitlines()
    is_cost = _is_cost_chapter(md)

    # 顺序记录每个 ##+ 小节：
    # [depth, 标题, 实质段数, 中文字数, 最大表行数, 文字行数, 表格文字量, 公式块数, 图表数,
    #  节内最长「无图表实质段串」]
    seq: list[list] = []
    tbl_rows = 0                      # 当前连续表格块的行数
    streak = 0                        # 当前连续的、其间没有任何图表的实质段数

    for raw in lines:
        s = raw.strip()

        m = re.match(r"^(#{1,6})\s+(.*)", s)
        if m:
            title = m.group(2).strip()
            depth = _depth_of(len(m.group(1)), title)
            if depth >= 2:
                seq.append([depth, title, 0, 0, 0, 0, 0, 0, 0, 0])
            tbl_rows = 0
            streak = 0                # 换节即断串——节奏是节内的事
            continue

        if s.startswith("|"):
            # markdown 表格行；分隔行 |---|---| 不计入行数
            if not re.match(r"^\|[\s:\-|]+\|?$", s):
                tbl_rows += 1
                if seq:
                    seq[-1][4] = max(seq[-1][4], tbl_rows)
                    # 表头是结构不是内容，不计入表格文字量（第 1 行即表头）。
                    if tbl_rows > 1:
                        seq[-1][6] += cjk(s)
            # 原生 markdown 表格也是版面上的图表对象，同样断串。只认 `[TABLE:` 标记的话，
            # 认可稿与回流稿（docx→md 出来的是裸表格、没有标记）会被整篇判成"枯段"，
            # 信号就只在源码方言里成立，量不了成品。
            streak = 0
            continue
        tbl_rows = 0

        if re.match(r"^```formula", s, re.I):
            if seq:
                seq[-1][7] += 1
            streak = 0
        elif re.match(r"^\[(IMAGE|IMAGE_ASSET|TABLE)\s*[:：]", s, re.I):
            if seq:
                seq[-1][8] += 1
            streak = 0

        if not s or s.startswith(("[", ">", "```", "#")):
            continue

        # 列表符号只剥不跳：成品 docx 转 md 常把整段正文渲染成 `- 段落…`，
        # 一律跳过会把大半正文判成不存在（某市实测：L3 叶子全报 0 字）。
        # 剥掉标记后仍达字数门槛的，就是实质段。
        s = re.sub(r"^(?:[-*+]\s*|（\d+）\s*|\(\d+\)\s*|\d+[.、]\s*)", "", s)

        c = cjk(s)
        if seq and c:
            seq[-1][5] += 1                   # 任何文字行都记一笔——引出句不足 40 字
        if c >= MIN_PARA_ZH and seq:          # 但只有够长的才算实质段
            seq[-1][2] += 1
            seq[-1][3] += c
            streak += 1
            seq[-1][9] = max(seq[-1][9], streak)

    # 叶子＝其后第一个标题不比它更深（自身无子标题）。父节只作结构、不判厚度。
    leaves = []
    for i, (depth, title, para, zh, rows, txt, tbl_zh, formulas,
            visuals, dry_streak) in enumerate(seq):
        if i + 1 < len(seq) and seq[i + 1][0] > depth:
            continue
        if EXEMPT_TITLE.search(title):
            continue                          # 小结/结语类天然短，见 EXEMPT_TITLE 注释
        # 空节不判：既无正文也无表，且后面紧跟标题——这是章题或未编号的结构性父节，
        # 不是漏写的叶子。某市的「特征工程实施方案」章题若当叶子判，会报 0段/0字 的假薄。
        # 空节不判：既无正文也无表，也没有任何文字行——这是章题或未编号的结构性父节，
        # 不是漏写的叶子。某市的「特征工程实施方案」章题若当叶子判，会报 0段/0字 的假薄。
        # 但 **txt>0 就不是空节**：有文字却不足实质段，那是真薄，旧判据在这里放行了。
        if para == 0 and zh == 0 and rows == 0 and txt == 0:
            continue
        downgraded = False
        if is_cost:
            kind = "COST"
        elif rows >= BIG_TABLE_ROWS and depth >= 3:
            kind = "LIST"
        elif depth == 2 and rows >= BIG_TABLE_ROWS and para >= 1:
            # 含大表自动按清单型判（2026-09-07，问题清单 4.3）。
            # 原判据写「清单型只认三级及以下，二级节是一个完整论点，表不能替代论证——
            # 否则一张大表就能把门槛降到 120」。这个担心是对的，但它拦错了人：
            # 某省「6.3 建设投资明细」「3.1 技术选型说明」都是**认可稿里的二级节**，
            # 内容主体确在表里，却被这条判据报成薄——闸把认可稿判成不合格就没人信了。
            # 处置不是取消担心，是给它一个准确的判据：**正文至少要有一段**。
            # 只有表、一段正文都没有的二级节不是"内容在表里"，是把论点整个省了，
            # 它仍走论证型下限；且降档后段数下限照旧（见下方 judging），表不能顶段。
            kind, downgraded = "LIST", True
        elif depth == 2:
            kind = "L2"
        else:
            kind = "L3"
        leaves.append({"depth": depth, "title": title, "para": para,
                       "zh": zh, "rows": rows, "txt": txt, "kind": kind,
                       "tbl_zh": tbl_zh, "formulas": formulas, "visuals": visuals,
                       "降档": downgraded, "无图表段串": dry_streak})

    floors = FLOORS.get(rtype, FLOORS["决策型"])
    tiers = _tiers()
    thin, fat = [], []
    for lf in leaves:
        k = lf["kind"]
        if k == "COST":
            continue                                  # 测算章走骨架契约
        tier = tiers.get(_norm(lf["title"]), "常规")
        lf["档"] = tier
        if tier == "从简":
            # 从简档判上限，但**不是无下限**——免下限不等于可以什么都不写。
            over = []
            if lf["para"] > CEIL["实质段数"]:
                over.append(f"{lf['para']}段>{CEIL['实质段数']}")
            if lf["zh"] > CEIL["正文汉字"]:
                over.append(f"{lf['zh']}字>{CEIL['正文汉字']}")
            if lf.get("tbl_zh", 0) > CEIL["表格文字量"]:
                over.append(f"表{lf['tbl_zh']}字>{CEIL['表格文字量']}")
            if lf.get("formulas", 0) > CEIL["公式块数"]:
                over.append(f"公式{lf['formulas']}>{CEIL['公式块数']}")
            if lf.get("visuals", 0) > CEIL["图表数"]:
                over.append(f"图表{lf['visuals']}>{CEIL['图表数']}")
            if over:
                lf["floor"] = "从简档超限：" + "、".join(over) + "（阈值未标定）"
                fat.append(lf)
            elif lf["para"] < CEIL["最少实质段"]:
                lf["floor"] = f"从简档也须有 ≥{CEIL['最少实质段']} 段实质正文"
                thin.append(lf)
            continue
        # 重点档按 HEALTH（健康目标）判，不是与常规档同走 FLOORS——
        # 契约声明了"重点档按 HEALTH"，代码却一直没实施，声明落空。
        table = HEALTH.get(rtype, HEALTH["决策型"]) if tier == "重点" else floors
        mp, mz = table[2] if lf["depth"] == 2 else table[3]
        # 有效内容量：表里的字也是交代过的内容，按系数折算后计入字数下限。
        eff = lf["zh"] + int(lf.get("tbl_zh", 0) * TBL_COEF)
        lf["eff"] = eff
        if k == "LIST":
            # 清单型的内容在表里，用字数卡它是卡错了对象——改卡表本身够不够，
            # 外加至少要有一句把表接出来的引出句——引出句往往不足 40 字、不计实质段，
            # 所以看的是"有没有任何文字行"(txt)，用字数判会把正常的清单节判成空。
            ok = lf["rows"] >= BIG_TABLE_ROWS and lf["txt"] > 0
            lf["floor"] = f"表≥{BIG_TABLE_ROWS}行+引出句"
            if lf["降档"]:
                # 二级节因含大表降档而来：字数下限免了，**段数下限一步不让**。
                # 免掉段数就等于承认"塞张大表可以顶替论点"，那是这条降档最该防的事。
                ok = ok and lf["para"] >= mp
                lf["floor"] = f"含大表按清单型判：表≥{BIG_TABLE_ROWS}行+≥{mp}段"
        else:
            ok = lf["para"] >= mp and eff >= mz
            lf["floor"] = f"≥{mp}段/{mz}字"
            if lf.get("tbl_zh"):
                lf["floor"] += (f"（有效{eff}字＝正文{lf['zh']}"
                                f"＋表{lf['tbl_zh']}×{TBL_COEF}）")
            lf["档说明"] = "重点档按健康目标" if tier == "重点" else "常规档按下限"
        if not ok:
            thin.append(lf)

    # 图文节奏按**全部小节**统计，不只叶子：父节的引子段连排同样是枯段，
    # 而引子段所在的父节按定义不是叶子，只看叶子会把它整类漏掉。
    dry = [{"标题": row[1], "连续段": row[9]} for row in seq if row[9] >= DRY_STREAK]

    return {"文件": md.name, "叶子": leaves, "薄": thin, "胖": fat,
            "测算章": is_cost, "类型": rtype, "节奏": dry}


def _norm(t: str) -> str:
    """标题归一：剥掉自动派生的小节编号与空白，使分量表按标题文字匹配即可。"""
    return re.sub(r"^[\d.、\s]+", "", t).strip()


def _norm(t: str) -> str:
    """标题归一：剥掉编号与空白，使分量表按标题文字匹配即可。

    要认三种编号形态——阿拉伯 `4.2.2`、中文 `四、`、括号 `（一）`。
    只剥阿拉伯的话，另外两种写法在分量表里永远匹配不上，而闸不会报错，
    档位就静悄悄地失效了。
    """
    t = re.sub(r"^[（(]?[一二三四五六七八九十百]+[)）、.]\s*", "", t.strip())
    t = re.sub(r"^[（(]?[\d.]+[)）、.]?\s*", "", t)
    return re.sub(r"\s+", "", t).strip()


def _tiers() -> dict[str, str]:
    """{标题: 档位}。由项目 `配置/分量表.json` 声明，缺省全为 常规。

    分量表在大纲阶段就该填好——写完再标档没有意义，那时胖瘦已成定局。

    三条校验，都会返 2（执行错误级）：
    - JSON 损坏 → 旧实现静默退回"全部常规"，分档机制整体失效而无人知道；
    - 同一标题跨档重复 → 加载顺序决定谁生效，等于看运气；
    - `从简` 条目缺 `来源意见ID` 或该 ID 不在意见台账里 → 无据降档。
      **外键必须真校验**，只验非空的话填个 "R9-99" 就能绕过去。
    """
    f = project_dir("配置") / "分量表.json"
    if not f.exists():
        return {}
    import json
    try:
        d = json.loads(f.read_text(encoding="utf-8"))
    except Exception as e:                       # noqa: BLE001
        raise GateError(f"分量表.json 解析失败：{e}") from e

    known_ids = set()
    ledger = HARNESS_ROOT / "assets" / "contracts" / "意见台账.json"
    if ledger.exists():
        try:
            known_ids = {x["id"] for x in json.loads(
                ledger.read_text(encoding="utf-8"))["意见"]}
        except Exception as e:                   # noqa: BLE001
            raise GateError(f"意见台账.json 解析失败：{e}") from e

    out: dict[str, str] = {}
    dup: list[str] = []
    for tier in ("重点", "常规", "从简"):
        for entry in d.get(tier, []) or []:
            if isinstance(entry, dict):
                title, src = str(entry.get("标题", "")), entry.get("来源意见ID")
            else:
                title, src = str(entry), None
            key = _norm(title)
            if key in out and out[key] != tier:
                dup.append(f"「{title}」同时列入 {out[key]} 与 {tier}")
            if tier == "从简":
                if not src:
                    raise GateError(
                        f"分量表 从简档「{title}」缺 来源意见ID——"
                        "降档只能来自用户明确表态，撰写者自行猜档比不设档更坏")
                if known_ids and src not in known_ids:
                    raise GateError(
                        f"分量表 从简档「{title}」的 来源意见ID「{src}」不在意见台账中")
            out[key] = tier
    if dup:
        raise GateError("分量表跨档重复：" + "；".join(dup))
    return out


def _report_type(explicit: str | None) -> str:
    """报告类型决定二级叶子的下限：决策型二级是终端承载，实施型二级多是引子。"""
    if explicit in FLOORS:
        return explicit
    try:
        import json
        cfg = json.loads((project_dir("配置") / "项目配置.json").read_text(encoding="utf-8"))
        t = cfg.get("框架类型", "")
        for k in FLOORS:
            if k in t:
                return k
    except Exception:
        pass
    return "决策型"


def main() -> int:
    if _THR_ERROR:
        print(f"❌ 阈值真源不可用：{_THR_ERROR}")
        return 2

    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    strict = "--strict" in sys.argv
    explicit = next((a.split("=", 1)[1] for a in sys.argv[1:] if a.startswith("--type=")), None)
    rtype = _report_type(explicit)

    files = [Path(a) for a in args]
    if not files:
        files = sorted(project_dir("草稿").glob("*.md"))
    files = [f for f in files if f.exists()]
    if not files:
        print("⚠️  没有找到草稿 md")
        return 0

    hp, hz = HEALTH[rtype][2]
    print(f"\n📐 颗粒度闸（{rtype} · 阈值源自两份认可稿实测）")
    print(f"   二级叶子下限 {FLOORS[rtype][2][0]}段/{FLOORS[rtype][2][1]}字（健康 {hp}段/{hz}字）　"
          f"三级叶子下限 {FLOORS[rtype][3][0]}段/{FLOORS[rtype][3][1]}字")
    print("─" * 62)

    total_thin = total_fat = total_dry = 0
    for md in files:
        r = analyze(md, rtype)
        leaves, thin, fat = r["叶子"], r["薄"], r.get("胖", [])
        dry = r.get("节奏", [])
        total_thin += len(thin)
        total_fat += len(fat)
        total_dry += len(dry)

        by_kind: dict[str, list] = {}
        for lf in leaves:
            by_kind.setdefault(lf["kind"], []).append(lf)
        parts = []
        for k, arr in by_kind.items():
            avg = sum(x["zh"] for x in arr) / len(arr)
            parts.append(f"{KIND_LABEL[k]}{len(arr)}个/均{avg:.0f}字")

        flag = "✅" if not (thin or fat) else "⚠️"
        print(f"\n▪ {r['文件']}")
        print(f"   {flag} 叶子 {len(leaves)} 个　{' · '.join(parts) if parts else '无'}")

        for lf in thin:
            print(f"      · {lf['para']}段/{lf['zh']}字　"
                  f"[{KIND_LABEL[lf['kind']]}·{lf.get('档说明', '下限')}{lf['floor']}]"
                  f"　{lf['title'][:24]}")

        for lf in fat:
            print(f"      · {lf['para']}段/{lf['zh']}字　[从简档，{lf['floor']}]"
                  f"　{lf['title'][:24]}")

        # 防自欺：给薄小节塞一张大表就会被判成清单型从而自动过关。
        # 纯清单节在认可稿里确实存在（某市特征清单），所以不硬拦，但要看得见——
        # 一个本该讲机制的小节若只剩一张表，要素审那关会按槽2缺失打回。
        bare = [lf for lf in leaves if lf["kind"] == "LIST" and lf["para"] == 0]
        if bare:
            print(f"      ℹ️ 清单型无机制段 {len(bare)} 个（表在、正文只有引出句）："
                  + "、".join(lf["title"][:14] for lf in bare[:4]))

        # 降档要看得见：不写出来的话，一个本该按论证型量的二级节悄悄改按清单型放行，
        # 谁也不知道它是怎么过的。
        dg = [lf for lf in leaves if lf.get("降档")]
        if dg:
            print(f"      ℹ️ 含大表按清单型判 {len(dg)} 个（内容主体在表里，"
                  f"字数下限免、段数下限照旧）："
                  + "、".join(lf["title"][:14] for lf in dg[:4]))

        # 图文节奏：情报行，默认不参与退出码（见 DRY_STREAK_EXITS 的注释）。
        if dry:
            top = sorted(dry, key=lambda x: -x["连续段"])[:4]
            tail = "，计入退出码" if DRY_STREAK_EXITS else "，只报不判（阈值未标定）"
            print(f"      ℹ️ 图文节奏：连续无图表实质段 ≥{DRY_STREAK} 的小节 "
                  f"{len(dry)} 个{tail}："
                  + "、".join(f"{x['标题'][:14]}({x['连续段']}段)" for x in top))

    print("\n" + "─" * 62)
    hint = total_fat + (total_dry if DRY_STREAK_EXITS else 0)
    if not (total_thin or hint):
        print("✅ 全部叶子小节达标")
        return 0

    if DRY_STREAK_EXITS and total_dry:
        print(f"⚠️  图文节奏偏枯 {total_dry} 节：连续 ≥{DRY_STREAK} 个实质段之间没有图表。"
              "按块级要素契约的健康形态改——段→（引出句＋图/表）→段→（引出句＋表/图）→收束段。")
    if total_fat:
        print(f"⚠️  从简档写胖 {total_fat} 个。这一档的职责是交代清楚就收，"
              "不是写足——删到只剩结论与依据。")
    # 闸协议：薄小节是阻断级（认可稿标定过的下限），从简写胖是提示级（上限未标定）。
    # --strict 只是开发者自查标志，流水线不得使用。
    if not total_thin:
        return 2 if strict else 1

    print(f"❌ 薄小节 {total_thin} 个。按块级要素契约第二节的槽位补：")
    print("     槽1 定位段（在链路里解决什么、输入从哪来、输出给谁）")
    print("     槽2 机制段（怎么做到——结构/算法/协议/参数，点到名给到数）")
    print("     槽3 清单进表　槽4 边界段（异常/失效/约束，最常被漏）　槽5 收束")
    print("   补的是槽位不是字数——为凑字数注水会被口语闸和对标审打回。")
    return 2


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:                       # noqa: BLE001
        # 闸协议（assets/contracts/闸协议.md）：未捕获异常必须归一为 2。
        # Python 未捕获异常本身返 1，会被聚合器读成"提示"——配置损坏、文件读不动
        # 这类执行错误于是静默降级成 WARN，闸看着绿其实根本没跑完。
        print(f"❌ {Path(__file__).stem} 执行错误：{type(e).__name__}: {e}")
        sys.exit(2)
