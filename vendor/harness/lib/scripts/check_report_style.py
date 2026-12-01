#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""报告体闸——查"像不像一份报告"，而不是"写没写够"。

来源：2026-08-18 用户对算电协同稿提出 27 条修改意见，归类后最集中的不是深度问题，
而是**体例问题**——写出来的东西信息量够，但读起来像内部技术笔记而非交付给客户的报告。
四类高频问题各自可机械检出，故建本闸。逐条对应用户原话：

  ① 交叉引用带章号　「不要写什么第三章这种，按照报告的行文来写」（修改24）
     追溯来源时写"第三章的某指标"，读者要回翻才知道指什么；报告体应写"前述某指标"。
     公式号、表号本身全局唯一，"第四章式（4-3）"里的章号纯属冗余。
     向前指路（详见第六章）是报告惯例，不在拦截之列。
  ② 图表后无解读段　「表格后面要按照表格中的内容补充一个描述自然段」（修改25）
     　　　　　　　　「要在后面增加这个图的描述，+2-3个自然段」（修改8）
     图表裸放、紧接下一个标题，等于把读图的活儿全留给读者。
  ③ 标题接标题　　　「加一个引子自然段，讲一下为什么要…」（修改19、20b、23b）
     二级标题下直接跟三级标题，没有一句话交代这一节要解决什么。
  ④ 术语不一致　　　「这个园区改为数据中心」（修改16、18）
     同一对象在全文里有两个称呼，读者会以为是两个东西。术语表由项目配置声明。

2026-09-07（B4）补第二族——**写后结构**，来源是问题清单 N7「写后结构规则差集大」：
投标 `check_draft_scope` 有 31 条规则，本闸当时只发 17 个命中键，差集里这 11 条
在售前同样会犯，且本轮全部实证过——「针对X」×4 段无人拦、报告体契约 §〇 点名的
契约点名的 prose_enumeration 全仓根本没有实现（A1 查出的幽灵，本闸的「正文清单化」即其落地；此处刻意不加反引号——加了就等于又立一个幽灵）、两阶段纪律无闸、块型 10 的
「阶段须标时间」无闸。判据借自投标同名规则，输入层按售前形态重写到 `mdblocks` 之上。

  段落开头雷同 / 正文清单化 / 第一阶段含图标记 / 同一素材多次引用 / 图描述过短 /
  标题跳级 / 表替代叙述 / 实施阶段无时间 / 脚手架残留 / 长段无分层 / 段落重复

用法:
    python3 lib/scripts/check_report_style.py [草稿/*.md ...]
    python3 lib/scripts/check_report_style.py --strict     # 出件前硬检查点
退出码: 0 通过 / 1 仅提示级命中 / 2 有阻断级命中或执行错误（--strict 把提示也算阻断）
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mdblocks  # noqa: E402
import project_config as PC  # noqa: E402 —— 母本/extends 合并视图
from _paths import HARNESS_ROOT, project_dir  # noqa: E402


class GateError(Exception):
    """闸的输入损坏。按闸协议属执行错误级，返 2。"""


# ── 阈值单一真源（同 check_granularity，见 assets/contracts/颗粒度基准.json）────
def _base() -> dict:
    import json
    f = HARNESS_ROOT / "assets" / "contracts" / "颗粒度基准.json"
    if not f.exists():
        raise GateError(f"阈值真源缺失：{f}")
    try:
        return json.loads(f.read_text(encoding="utf-8"))
    except Exception as e:                       # noqa: BLE001
        raise GateError(f"颗粒度基准.json 解析失败：{e}") from e


def _thr(*path):
    node = _base()
    for k in path:
        node = node[k]
    return node["值"] if isinstance(node, dict) and "值" in node else node



# 模块级常量在 import 期求值，异常会绕开 __main__ 的 try/except，Python 直接返 1——
# 于是"阈值真源损坏"被读成"提示"。改为记下错误、由 main() 开头判定返 2。
_THR_ERROR: str | None = None

try:
    LEAD_MIN_ZH = _thr("报告体", "引子段最少汉字")
    LEADIN_MAX_ZH = _thr("报告体", "短引出句上限")
    LOOKBACK = _thr("报告体", "总述回看段数")      # 110 汉字 ≈ 正文 3 行
    TITLE_MAX_ZH = _thr("报告体", "标题最长汉字")       # 认可稿存在 11~12 字标题
    MIN_PARA_ZH = _thr("颗粒度", "MIN_PARA_ZH")
    # 批二·写后结构判据（B4）。同一份真源，不在代码里另写数字。
    REPEAT_PREFIX_ZH = _thr("报告体", "段落开头雷同_前缀汉字数")
    REPEAT_RUN_MIN = _thr("报告体", "段落开头雷同_最少连续段")
    REPEAT_RATIO = _thr("报告体", "段落开头雷同_全节占比")
    REPEAT_SEC_MIN = _thr("报告体", "段落开头雷同_全节最少段数")
    ENUM_ITEMS_MIN = _thr("报告体", "清单化_并列项最少数")
    ENUM_ITEM_MAX_ZH = _thr("报告体", "清单化_并列项最长汉字")
    IMG_DESC_MIN_ZH = _thr("报告体", "图描述最少汉字")
    TABLE_PARA_MAX = _thr("报告体", "表替代叙述_正文段上限")
    LONG_PARA_ZH = _thr("报告体", "长段汉字上限")
    DUP_SIM = _thr("报告体", "段落重复_相似度阈值")
    SCHED_MIN_ZH = _thr("报告体", "实施节最少汉字")
    # 清单型大表的行数线：复用颗粒度闸的同一个键，不为"表替代叙述"另造一个数。
    BIG_TABLE_ROWS = _thr("颗粒度", "BIG_TABLE_ROWS")
except GateError as _e:
    LEAD_MIN_ZH = TITLE_MAX_ZH = MIN_PARA_ZH = LEADIN_MAX_ZH = LOOKBACK = 0
    REPEAT_PREFIX_ZH = REPEAT_RUN_MIN = REPEAT_SEC_MIN = ENUM_ITEMS_MIN = 0
    ENUM_ITEM_MAX_ZH = IMG_DESC_MIN_ZH = TABLE_PARA_MAX = LONG_PARA_ZH = SCHED_MIN_ZH = 0
    BIG_TABLE_ROWS = 0
    REPEAT_RATIO = DUP_SIM = 1.0     # 占位取上界：真源坏时宁可判不出，也不要满屏误报
    _THR_ERROR = str(_e)


# 向后引用（追溯来源）才拦；"详见第六章""见第八章"这类向前指路是报告惯例，放行。
BACKREF = re.compile(
    r"第[一二三四五六七八九十]+章(?:的)?\s*(?:式（|表\s*\d|图\s*\d|所述|已说明|指标|方法|模型|原则|划分)"
)
FORWARD_OK = re.compile(r"(?:详见|参见|见)\s*第[一二三四五六七八九十]+章")
# 公式号与节号同属"要读者回翻才知道指什么"的写法，用户 2026-08-18 追加要求：
# 「不要出现章节号和公式号，给公式取名称」。公式在围栏里写名称，正文按名称引用。
# 2026-08-19 用户改口径：公式恢复编号（「供电保障边界如下式（4-1）」——
# 名称在引出句、编号在标号位，两者都要）。故只拦节号，不再拦式号。
NUMREF = re.compile(r"§\s*\d+(?:\.\d+)+")
HEADING = re.compile(r"^(#{1,6})\s+(.*)")
# 铁律六·标题是对象名。用户第三、四两轮共 6 次要求改标题，改法完全一致：
# 把过程性/关系性短语换成名词性对象名（「三个分量的计算」→「电算信号计算」、
# 「时延分解与十五分钟指标达成」→「时延分解机制」、「多节点相关的专项验证」→「系统验证」）。
# 铁律六·标题是对象名。用户第三、四两轮共 6 次要求改标题，改法完全一致：
# 把过程性/关系性短语换成名词性对象名。
# 每条规则都配了实测过的正反例（lib/tests/test_report_style.py），改规则先改测试。
BAD_TITLE = [
    # 「三个分量的计算」——以"计算"为中心词，没说算的是什么。
    # 量词是必须的：写成 `个?` 会连「三相负荷的计算」一起拦。
    (re.compile(r"^[一二三四五六七八九十\d]+(?:个|项|类|种|条).{0,6}的(?:计算|方式|方法)$"),
     "以数量词+的+计算/方式收尾，未点明对象"),
    # 「时延分解与十五分钟指标达成」——「与」把手段和结论并列，标题变成一句话。
    # 右侧必须是指标类名词，否则会误伤「研发中心与生产基地落地」这类并列对象。
    (re.compile(r"与.{0,8}(?:指标|目标|要求)(?:达成|落地)$"), "用「与」连接手段与结果"),
    (re.compile(r"(?:方式|提法|情况|问题|方面)$"), "以虚化中心词收尾"),
    (re.compile(r"相关的|方面的|关于"), "含口语定语"),
    # 只拦「N分钟指标达成」这类把结论塞进标题的写法；
    # 「十五分钟负荷预测」「24小时供电保障」里的时长是对象的固有属性，放行。
    (re.compile(r"\d+.{0,3}(?:指标|要求)达成|[一二三四五六七八九十\d]+(?:分钟|小时)指标"),
     "标题内含指标达成结论"),
]
# 铁律五·总分。总述段要落到纸面的第一件事是「有几个」，故以数量词为机械锚点。
# 「级」故意不收：「二级与三级任务」「三级负荷」满篇都是，收了会让判据形同虚设。
# 「如下」「以下」也不收——它们是指路词不是总述，「以下按顺序展开」照样能骗过判据。
COUNT_WORD = re.compile(r"[两二三四五六七八九十]\s*(?:个|类|项|条|方面|部分|组|步|层|种|重|者)|分别")
ENUM_MARK = re.compile(r"^(?:一是|二是|三是|四是|五是|其一|其二|其三|其四|"
                       r"（[1-9]）|\([1-9]\)|[1-9][.、])")
# 纯引出句：短，且以指路词收尾。回看总述段时要跳过它——
# 契约允许「图表放在总述段之后、分述段之前」，不跳就会把引出句当成总述段而误报。
# 公式引出句：「〈名称〉如下式（4-1）所示」。名称在句中交代所指、编号在标号位便于远处回指，
# 二者缺一——只有编号则读者须回翻，只有名称则无法在别处简短引用。
FORMULA_REF = re.compile(r"如下式（\s*\d+[-—]\d+\s*）所示")


def _formula_meta(info: str) -> tuple[str, str]:
    """```formula 4-1 | 供电保障边界 → ("4-1", "供电保障边界")。

    名称必须显式写在围栏里。曾想从符号表首项猜——不行：式（5-2）的首项是
    `P_load(n,t)|…总用电功率`，而公式名称是「供电边界约束」，且说明里常带
    「当前时刻」「下限」等修饰，无法唯一归一。
    """
    raw = re.sub(r"^formula\s*", "", info.strip(), flags=re.I)
    if "|" in raw:
        a_, b_ = raw.split("|", 1)
        return a_.strip(), b_.strip()
    return raw.strip(), ""


LEAD_IN = re.compile(r"(?:如下表|如下图|如下|以下|具体如下|下表|下图)[^。]{0,6}[。：:]?$")
VISUAL = re.compile(r"^\[(IMAGE_ASSET|IMAGE|TABLE)[:\]]")

# ── 批二（B4）写后结构判据的模式表 ────────────────────────────────────────
# 来源：问题清单 N7「写后结构规则差集大」。投标 `check_draft_scope` 有 31 条，
# 本闸此前 17 条，缺的这一批在售前同样会犯——本轮实证「针对X」×4 段无人拦。
# 判据借自投标同名规则，输入层按售前形态重写（mdblocks 块流，不是按行扫描）。

ANY_IMAGE = re.compile(r"^\[IMAGE(?:_ASSET)?\s*[:：]", re.I)
IMAGE_DESC = re.compile(r"^\[IMAGE\s*[:：]\s*(.*)$", re.I)
IMAGE_ASSET = re.compile(r"^\[IMAGE_ASSET\s*[:：]\s*([^|\]]+)", re.I)

# 段落开头雷同。「在××上/方面，」这类模板句式的前两字相同、但真正雷同的是句式而非字面，
# 故先归一成同一个指纹再计数——只按字面前缀数，「在数据方面」与「在算力方面」会被算成两种。
OPEN_PATTERN = re.compile(r"^在[^，,。]{1,8}(?:上|方面|中)[，,]")
# 公式定义句「式中…为…」是规范约定的固定起头，不计入雷同（投标同款豁免）。
FORMULA_DEF = re.compile(r"^(?:式中|其中|上式|式内)")

# 正文清单化（＝报告体契约 §〇 点名的那条闸）。三重收窄，都是为压误报：
# ① 谓语动词须在第一个顿号之前——动词引出清单才算罗列，清单在前的总结句不算；
# ② 带 ①②③ 的论证式列举不算——每项是一条论据，不是一个对象；
# ③ 口径/范围声明不算——「涵盖X不含Y」本身是结论。
ENUM_VERB = re.compile(r"(支持|提供|实现|具备|涵盖|包括|包含|覆盖|完成|集成|接入|部署)")
ENUM_CIRCLED = re.compile(r"[①②③④⑤⑥⑦⑧⑨]")
ENUM_SCOPE = re.compile(r"(口径|范围|依据|边界|不含|仅限)")

# 实施进度：块型 10 的硬要求「每个阶段标注时间排期」。
# 两级判定，是实测逼出来的：只按标题含「实施/进度/阶段/计划」判，某市认可稿的
# 7 个「实施方式」小节会全部误报——那是"怎么做"不是"什么时候做"。故：
#   ① 标题直接是排期节（进度/排期/工期/里程碑/实施计划…）→ 直接判；
#   ② 标题只含实施/阶段/计划这类弱词 → 还要正文里真有阶段划分（第N阶段/一期…）才判。
SCHED_TITLE = re.compile(r"进度|排期|工期|里程碑|实施计划|建设计划|阶段划分|实施阶段|"
                         r"分期建设|建设周期")
SCHED_TITLE_WEAK = re.compile(r"实施|阶段|计划")
PHASE_DEF = re.compile(r"第[一二三四五六七八九十\d]+阶段|分\s*[一二三四五六七八九十\d]+\s*个?阶段"
                       r"|阶段划分|里程碑|一期工程|二期工程|试运行期")
TIME_EXPR = re.compile(
    r"第\s*[一二三四五六七八九十百\d]+\s*(?:个月|个季度|季度|月|周|年)"
    r"|[一二三四五六七八九十百\d]+\s*[—\-~至－]\s*[一二三四五六七八九十百\d]+\s*(?:个月|月|周|年)"
    r"|[一二三四五六七八九十百\d]+\s*(?:个月|个季度|个星期|日历天|工作日)"
    r"|\d{4}\s*年|[一二三四五六七八九十百\d]+\s*年\s*[一二三四五六七八九十百\d]*\s*月"
    r"|历时|工期|起止时间|自合同(?:生效|签订)")

# 脚手架残留：大纲模板与备料表的占位符漏进正文。字面量，不做形态推断。
SCAFFOLD_MARKS = ("{{", "（待写", "(待写", "TODO", "需求落点：", "分量档：",
                   "写作方只引用", "重跑后替换", "重跑锁定", "示意，重跑",
                   "（描述：", "(描述：")


def _open_key(text: str) -> str:
    """段落的"起头指纹"：模板句式归一为句式名，其余取前 N 个**汉字**。

    先剥掉行首的非汉字（加粗星号、方括号、引号、编号）——实测三份真稿里
    「`**分项收益**：…`」这类加粗小标题段会被算成同一个起头「**」，
    那是排版标记不是句式，报出来无从改起（加粗密度另有口语闸管）。
    剥完不足 N 个汉字的段不参与判定，返回空串。
    """
    t = re.sub(r"^[^一-鿿]+", "", text)
    if OPEN_PATTERN.match(t):
        return "在…方面/上/中，"
    key = t[:REPEAT_PREFIX_ZH]
    return key if len(key) == REPEAT_PREFIX_ZH else ""


def _bigrams(text: str) -> set:
    return set(re.findall(r"[一-鿿]{2}", text))


def _jaccard(a: set, b: set) -> float:
    """汉字二元组 Jaccard。取自投标 check_effective_thickness 的同名判据。"""
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def _sections(blocks: list) -> list[tuple]:
    """[(标题块, 直辖块, 全域块)]。

    - **直辖块**：本标题之下、到下一个**任意**标题为止——"这一节自己写了什么"。
    - **全域块**：到下一个同级或更高级标题为止（含子节）——"这一节名下有什么"。
    两者不能混：表替代叙述要看直辖（子节的正文不能替父节挡枪），
    实施阶段的时间可以写在子节里，故看全域。
    """
    out = []
    for i, b in enumerate(blocks):
        if b.kind != "标题":
            continue
        direct = []
        for x in blocks[i + 1:]:
            if x.kind == "标题":
                break
            direct.append(x)
        out.append((b, direct, mdblocks.section_body(blocks, i)))
    return out


def _visual_stage() -> bool | None:
    """两阶段开关。None=本项目未采用两阶段 / False=第一阶段（正文期）/ True=第二阶段（配图期）。

    **为什么是三值而不是"有标志文件就是二期、没有就是一期"**：一次成稿是合法工作方式。
    存量五个项目里四个的草稿正文与图标记是一次写成的（无 `配置/visual_stage`），
    按两值判会把它们全判成"第一阶段却有图"——阻断级、上百处、且没有一处是真问题。
    闸协议第三节的升阻断准入五条里「误报率达标」这一条过不去，同 `_fig_min()`
    对配图密度的处置（认可稿通篇零图，故由项目配置开关）是同一个道理。

    采用两阶段的项目在 `配置/项目配置.json` 写 `"配图要求": {"两阶段": true}` 声明纪律；
    正文定稿、进入配图期时 `touch 配置/visual_stage`，出件后删除。
    已有 `配置/visual_stage` 的项目视为已声明（标志文件本身就是纪律的证据）。
    """
    cfgdir = project_dir("配置")
    if (cfgdir / "visual_stage").exists():
        return True
    cfg = cfgdir / "项目配置.json"
    if not cfg.exists():
        return None
    try:
        d = json.loads(cfg.read_text(encoding="utf-8")).get("配图要求") or {}
    except Exception:                            # noqa: BLE001
        return None                              # 配置损坏由 harness_doctor 报，本闸不重复
    return False if d.get("两阶段") else None



# 闸协议 · 检查项级别表（assets/contracts/闸清单.json 的权威副本，改这里要同步改那边）。
# 定级依据见 意见归类总账.md「五因子定级」：适用范围/用户明确性/机械可判性/误报成本/违规后果。
BLOCKING = {
    "交叉引用带章号",        # 用户明确禁令、机械可判、零歧义
    "正文出现节号",
    "术语不一致",            # 前提：术语表损坏改为执行错误（见 _terms）
    "非法图表语法",          # 生成器认不出 → 内容静默丢失，后果重于"不好看"
    "公式无引出句",          # 公式裸放，读者不知道它在算什么
    # ── 批二（B4）新增的四条阻断 ──
    # 都满足闸协议第三节的准入五条：判据机械、无语义歧义、误拦时改法唯一、可显式豁免。
    "第一阶段含图标记",      # 两阶段纪律，倒序做图＝正文没定稿就去生图，返工成本最大
    "同一素材多次引用",      # 一图两插，出件即事故（同一张截图配两个对象）
    "标题跳级",              # 渲染端按层级派生编号，跳级会让编号从 1.1 蹦到 1.1.1.1
    "脚手架残留",            # 大纲模板的占位符漏进正文＝把写作脚手架交给客户
    "图表连排",          # 2026-09-12 用户：图表禁止粘连
    "引出句与图表错配",
}
# 其余一律提示级。刻意不把「标题接标题·缺引子段」列为阻断——
# 现在的首段识别按 40 字门槛跳短句，一段 30 字的引子会被判成"完全没有"，
# 升阻断就是批量误阻断。等 mdblocks 落地（批二）再升。


def _level(cat: str) -> str:
    return "阻断" if cat in BLOCKING else "提示"


def _hook_items() -> set[str]:
    """闸清单里标了 `进hook` 的检查项名。

    **钩子不写第二份判据**——它调本闸、按清单过滤，判据只有一份。
    两处各写一份的话，钩子和闸迟早各说各话；这几轮修的正是这类病。
    """
    import json
    f = HARNESS_ROOT / "assets" / "contracts" / "闸清单.json"
    if not f.exists():
        return set()
    try:
        rows = json.loads(f.read_text(encoding="utf-8"))["检查项"]
    except Exception as e:                       # noqa: BLE001
        raise GateError(f"闸清单.json 解析失败：{e}") from e
    # 用 `命中键` 精确匹配。旧实现拿"检查项ID 里的名字部分"去比，
    # 而清单名与闸内类别名是**两份手写字符串**——实测 4 个对不上、4 个闸根本不发，
    # 于是 `标题接标题·缺引子段` 声称进钩子却被静默过滤掉。
    # 与阈值真源同一个道理：两份手写的东西一定漂移，要么同源、要么由测试锁死。
    return {r["命中键"] for r in rows
            if r["程序"] == "check_report_style" and r.get("进hook")}


def cjk(s: str) -> int:
    return len(re.findall(r"[一-鿿]", s))


def _terms() -> tuple[dict, list]:
    """术语表：({禁用写法: 规范写法}, [例外固定搭配])。由 配置/术语表.json 声明，缺省不检查。

    例外是必需的：禁用词常常嵌在不该改的行业通称里——本项目把"园区"统一为"数据中心"，
    但"园区级智算中心"是行业通称，改了反而不对。没有例外机制，术语闸会逼着人把正确的词改错。
    """
    p = project_dir("配置") / "术语表.json"
    if not p.exists():
        return {}, []
    try:
        # 派生件继承（C2）：术语表写了 `extends` 时读合并视图（母本 ← 本项目增量）。
        # 只换这一行；统一术语与例外的判据不动。
        d = PC.load_merged("术语表")
    except Exception as e:                       # noqa: BLE001
        # 旧实现在这里静默 return {}, []——术语表写坏一个逗号，术语闸就整个不跑了，
        # 而闸照样报绿。"术语不一致"是阻断级检查，它的输入损坏必须是执行错误。
        raise GateError(f"术语表.json 解析失败：{e}") from e
    return d.get("统一术语", {}), d.get("例外", [])


def analyze(md: Path, terms: dict, exempt: list | None = None,
            fig_min: int = 0,
            visual_stage: bool | None = None) -> list[tuple[str, int, str]]:
    """返回 [(检查项, 行号, 摘要)]。级别由 _level() 按检查项名判。

    2026-08-20 改为在 `mdblocks` 之上工作。旧实现自己按行扫描、用"单行汉字 ≥40"
    决定什么算正文，于是 30 字的引子被当成不存在、找引子会找进子节、
    未闭合围栏被静默吞掉——判据的洞都在解析这一层。
    """
    blocks = mdblocks.parse(md)
    lines = md.read_text(encoding="utf-8").splitlines()
    hits: list[tuple[str, int, str]] = []

    # ① 交叉引用带章号 / 正文出现节号（按行扫，与块结构无关）
    for i, ln in enumerate(lines, 1):
        for m in NUMREF.finditer(ln):
            hits.append(("正文出现节号", i, m.group(0)))
        for m in BACKREF.finditer(ln):
            seg = ln[max(0, m.start() - 6):m.end()]
            if FORWARD_OK.search(seg):
                continue
            hits.append(("交叉引用带章号", i, m.group(0)))

    # ② 非法图片/表格语法——生成器认不出，写了等于内容静默丢失
    for b in blocks:
        if b.kind == "非法语法":
            hits.append(("非法图表语法", b.line, b.text[:36]))

    # ③ 正文硬换行：源码方言是「一行一个自然段」
    for b in mdblocks.hard_wrapped(blocks):
        hits.append(("正文硬换行", b.line, f"{b.text[:24]}…（{len(b.raw)} 行拼成一段）"))

    # ④ 引子段三项——厚度、相关性、有无，**三项独立判**。
    #    决策型简版测算叶子「投资方收益／客户收益」等分账标签（大东V2）：
    #    下接（1）（2）分项时，允许短引子——厚度门槛豁免，相关性仍查。

    #    旧实现把相关性放在厚度的 else 分支里，薄且跑题只报一条。
    for idx, b in enumerate(blocks):
        if b.kind != "标题" or b.depth < 2:
            continue
        lead = mdblocks.lead_block(blocks, idx)
        if lead is None:
            nxt = next((x for x in blocks[idx + 1:] if x.kind == "标题"), None)
            if nxt is not None and nxt.depth > b.depth:
                hits.append(("标题接标题·缺引子段", b.line, b.text[:28]))
            continue
        # 分账标签叶子：标题短、下接编号分项——精炼短引子合法（2026-11-03 大东V2）
        title_zh = re.sub(r"\s+", "", b.text)
        lean_split = (
            b.depth >= 3
            and re.fullmatch(r"(投资方|客户)(收益|账本|口径|侧)?", title_zh) is not None
        )
        if lead.zh < LEAD_MIN_ZH and not lean_split:
            hits.append(("引子段偏薄·不足三行", b.line,
                         f"{b.text[:20]}（{lead.zh}字，宜≥{LEAD_MIN_ZH}）"))
        # 相关性：标题的主对象要出现在引子里。厚度可以靠堆句子达标，
        # 「引入标题」不能——只有厚度一条判据时，形式满足而实质不满足能绕过去。
        core = re.sub(r"[的与和及]", "", b.text)
        grams = {core[k:k + 2] for k in range(len(core) - 1)} or {core}
        if core and not any(g in lead.text for g in grams):
            hits.append(("引子段未引入标题", b.line, f"{b.text[:20]}（首段未出现标题中的词）"))

    # ⑤ 并列分述缺总述段（铁律五）
    #    判据只能抓「完全没有总述」。用户反例——"平台已部署三个机房…"后接三项功能分述，
    #    数量对上、位置也对，但对象不同——闸判不出来，那是语义判断，交要素审。
    run: list = []
    recent: list = []          # 最近 3 个正文段，用于回看
    for b in blocks:
        if b.kind == "标题":
            run, recent = [], []
            continue
        if b.kind not in ("正文", "列表"):
            continue
        # 列表块的 `1.` / `- ` 前缀在解析时已被剥掉，判并列要看原始行。
        probe = b.raw[0].strip() if b.kind == "列表" and b.raw else b.text
        if ENUM_MARK.match(probe):
            run.append(b)
            if len(run) == 3:
                if not any(COUNT_WORD.search(x.text) for x in recent):
                    hits.append(("并列分述缺总述段", run[0].line,
                                 f"{run[0].text[:18]}…（{len(run)}项并列，前3段无总述）"))
            continue
        run = []
        if LEAD_IN.search(b.text) and b.zh < LEADIN_MAX_ZH:
            continue                                  # 纯引出句不顶替总述段
        recent = (recent + [b])[-LOOKBACK:]

    # ④·五 独子小节：一章只分出一个小节
    # 2026-09-20 汉中简版实测：一至四章各自只有一个二级节，Word 导航窗格里
    # 四个章标题下各吊着一个同义的节标题，读起来像四个空壳。
    # 「分节」的意义是把一章分成并列的几块；只分出一块，等于没分——
    # 要么再拆一节，要么把这个节标题删掉让章直接接正文。
    #
    # 判据按**文件**算，不按父子算：本 harness 的章标题由配置派生、不在草稿里，
    # 草稿从 `##` 起，所以「一章只有一个二级节」在文件内表现为
    # 「最浅层级的标题恰好一个」。按父子关系写的话在单文件里永远匹配不到
    # （第一版就是这么写的，一条都没命中）。
    # 提示级：占位章（只留标题待他人编写）与整章单主题的情形是合法的。
    heads = [b for b in blocks if b.kind == "标题"]
    if heads:
        top = min(h.depth for h in heads)
        tops = [h for h in heads if h.depth == top]
        if len(tops) == 1 and len(heads) == 1:
            hits.append(("独子小节", tops[0].line,
                         f"本章只有「{tops[0].text[:18]}」一个小节"
                         "——再拆一节，或删掉这个标题让章直接接正文"))

    # ⑤·五 公式引出句（用户 2026-08-20：公式上方要写「〈名称〉如下式（N-M）所示」）
    #     第四轮已定此口径，但没建闸，所以 13 个公式只有 6 个照做了。
    for k, b in enumerate(blocks):
        if b.kind != "公式":
            continue
        num, name = _formula_meta(b.text)
        prev = next((x for x in reversed(blocks[:k])
                     if x.kind in ("正文", "标题", "图表", "表格", "公式", "列表")), None)
        # 代入式（紧跟编号式的无编号围栏）不判引出句——`块级要素契约` 明文要求
        # 「公式之后紧跟代入式，另起一个无编号 ```formula 围栏」，而本闸要求每个公式块
        # 上方写「如下式（N-M）所示」，两条撞在一起时每条代入式都必然命中。
        # 2026-09-12 某县第六章四条代入式各中一次，是契约与判据打架，不是稿子的毛病。
        # 只放行"跟在编号式后面"的无编号围栏；孤立的无编号公式照旧报，不留静默口子。
        if not num:
            # 允许中间隔一句「代入计算，可得：」——认可稿（某综合能源第六章六条公式）
            # 就是这个节奏，闸的下限不许判认可稿不合格。只放行一句，再多就不是代入式了。
            back = [x for x in reversed(blocks[:k])
                    if x.kind in ("正文", "标题", "图表", "表格", "公式", "列表")][:2]
            if any(x.kind == "公式" and _formula_meta(x.text)[0] for x in back):
                continue
        if prev is None or prev.kind != "正文":
            hits.append(("公式无引出句", b.line,
                         f"式（{num}）上方是{prev.kind if prev else '章首'}，不是引出句"))
            continue
        if not FORMULA_REF.search(prev.text):
            hits.append(("公式引出句不合体例", b.line,
                         f"式（{num}）的引出句未写「如下式（{num}）所示」"))
        if prev.text.rstrip().endswith(("：", ":")):
            hits.append(("公式引出句以冒号收尾", b.line, f"式（{num}）：旧体例残留"))
        if name and name not in prev.text:
            hits.append(("公式引出句未出现名称", b.line,
                         f"式（{num}）的名称「{name}」未在引出句中出现"))

    # ⑥·前 引出句与其图表之间被另一图表隔断
    # 实测（2026-09-12 某县项目，用户逐条标了 9 处）：第二阶段补图时按"第 N 段之后"
    # 的机械位置插入，图被插进了「…如下表所示。」与该表之间，于是表没了引出句、
    # 图也没有引出句，还顺带造成图表连排。引出句点名了是图还是表，据此可机械判定。
    for k, b in enumerate(blocks):
        if b.kind != "正文":
            continue
        # 末句里只要点了名就算数——「…如下图、下表所示」这种一句接两件的写法，
        # 若按「下图所示」整串去匹配就只认出表、把合法的图-表对判成错配（认可稿实例）。
        tail = b.text.rstrip().split("。")[-2:]
        tail = "。".join(x for x in tail if x)
        want_tbl = bool(re.search(r"下表", tail)) and bool(re.search(r"所示|如下|见下", tail))
        want_fig = bool(re.search(r"下图", tail)) and bool(re.search(r"所示|如下|见下", tail))
        if not (want_tbl or want_fig):
            continue
        after = [x for x in blocks[k + 1:] if x.kind in ("图表", "表格")]
        nxt = after[0] if after else None
        if nxt is None:
            continue
        def _is_tbl(x):
            return x.text.upper().startswith("[TABLE") or x.kind == "表格"
        is_tbl = _is_tbl(nxt)
        if want_tbl and want_fig:
            # 「…如下图、下表所示」一句接出两件，按句中点名的先后核对，不按单件判。
            # 这种成对呈现是用户 2026-08-18 明确要求过的合法写法，⑥ 的连排判据也放行它；
            # 此处若照单件判，认可稿（算电协同 03 章）会被判阻断——闸的下限不许判认可稿不合格。
            tbl_first = b.text.find("下表") < b.text.find("下图")
            if is_tbl is not tbl_first:
                hits.append(("引出句与图表错配", nxt.line,
                             "引出句同时点名图与表，但紧随其后的那件与句中先后相反"))
            continue
        if want_tbl and not is_tbl:
            hits.append(("引出句与图表错配", nxt.line,
                         "引出句写「如下表所示」，紧随其后的却是图——"
                         "多半是补图时插进了引出句与表之间"))
        elif want_fig and is_tbl:
            hits.append(("引出句与图表错配", nxt.line,
                         "引出句写「如下图所示」，紧随其后的却是表"))

    # ⑥ 图表连排 / 图表前无引出句
    # 先把「[TABLE: 名] + 紧随其后的表体」合成一个单元——它们是一张表的两半，
    # 不合并的话每张表都会被自己的表体判成"连排"。图注标记同理。
    seq = []
    for b in blocks:
        if b.kind not in ("标题", "正文", "图表", "表格", "公式", "列表"):
            continue
        if (b.kind == "表格" and seq and seq[-1].kind == "图表"
                and seq[-1].text.upper().startswith("[TABLE")):
            continue
        seq.append(b)
    for k, b in enumerate(seq):
        if b.kind not in ("图表", "表格"):
            continue
        prev = seq[k - 1] if k else None
        nxt = seq[k + 1] if k + 1 < len(seq) else None
        if prev is not None and prev.kind in ("图表", "表格"):
            # 合法例外：一句引出句同时接出图与表（「…如下图、下表所示」），
            # 用户 2026-08-18 明确要求过这种成对呈现。
            before = seq[k - 2] if k >= 2 else None
            paired = before is not None and before.kind == "正文" and LEAD_IN.search(before.text)
            if not paired:
                hits.append(("图表连排", b.line, b.text[:28] or "（表格）"))
        if prev is None or prev.kind in ("标题",):
            hits.append(("图表前无引出句", b.line, b.text[:28] or "（表格）"))
        if nxt is not None and nxt.kind == "标题" and b.kind == "图表":
            pass          # 图后紧接标题是否要解读段属语义判断，交要素审

    # ⑦ 整节无配图（提示级，且由项目配置开关——认可稿通篇零图）
    # 阈值由项目配置开关：认可稿通篇零图，纯文字报告是合法形态。
    if fig_min:
        sec = None
        secs = []
        for b in blocks:
            if b.kind == "标题" and b.depth == 2:
                if sec:
                    secs.append(sec)
                sec = {"t": b.text, "ln": b.line, "fig": 0, "zh": 0}
            elif sec is not None:
                if b.kind == "图表" and b.text.upper().startswith("[IMAGE"):
                    sec["fig"] += 1
                elif b.kind in ("正文", "列表"):
                    sec["zh"] += b.zh
        if sec:
            secs.append(sec)
        for x in secs:
            if x["zh"] >= fig_min and x["fig"] == 0:
                hits.append(("整节无配图", x["ln"], f"{x['t'][:20]}（{x['zh']}字无图）"))

    # ⑧ 标题式样（铁律六）
    for b in blocks:
        if b.kind != "标题" or b.depth < 2:
            continue
        for pat, why in BAD_TITLE:
            if pat.search(b.text):
                hits.append(("标题式样", b.line, f"「{b.text}」{why}"))
                break
        else:
            if b.zh > TITLE_MAX_ZH:
                hits.append(("标题式样", b.line,
                             f"「{b.text}」过长（{b.zh}字，宜≤{TITLE_MAX_ZH}）"))

    # ⑨ 术语不一致（先抠掉例外固定搭配再判）
    # 例外是必需的：禁用词常嵌在不该改的行业通称里——本项目把"园区"统一为"数据中心"，
    # 但"园区级智算中心"是行业通称，改了反而不对。
    for i, ln in enumerate(lines, 1):
        probe = ln
        for ex in (exempt or []):
            probe = probe.replace(ex, "")
        for bad, good in terms.items():
            if bad in probe:
                hits.append(("术语不一致", i, f"「{bad}」应为「{good}」"))

    # ══ 批二（B4）·写后结构 ════════════════════════════════════════════════
    # 以下各条都在 `blocks` 上判，不再按行扫描——按行扫描的洞见 mdblocks 的模块注释。
    sections = _sections(blocks)

    # ⑩ 段落开头雷同（契约通用底线第 3 条：段落开头不雷同，尤禁连续多段同一句式起头）
    #    只数实质段（≥MIN_PARA_ZH）：短过渡句、引出句本就该短，起头相同不构成雷同。
    for head, direct, _all in sections:
        paras = [b for b in direct if b.kind == "正文" and b.zh >= MIN_PARA_ZH
                 and not FORMULA_DEF.match(b.text)]
        keys = [(k, b) for k, b in ((_open_key(b.text), b) for b in paras) if k]
        run_key, run = None, []
        done: set[str] = set()                   # 已按"连续"报过的起头，占比判据不再重报
        for k, b in keys + [(None, None)]:       # 尾哨兵，收掉最后一串
            if k and k == run_key:
                run.append(b)
                continue
            if run_key and len(run) >= REPEAT_RUN_MIN:
                hits.append(("段落开头雷同", run[0].line,
                             f"连续 {len(run)} 段以「{run_key}…」起头（{head.text[:14]}）"))
                done.add(run_key)
            run_key, run = k, ([b] if b is not None else [])
        if len(keys) >= REPEAT_SEC_MIN:
            tally: dict[str, int] = {}
            for k, _b in keys:
                tally[k] = tally.get(k, 0) + 1
            top, n = max(tally.items(), key=lambda kv: kv[1])
            if top not in done and n / len(keys) >= REPEAT_RATIO and n >= REPEAT_RUN_MIN:
                hits.append(("段落开头雷同", head.line,
                             f"{head.text[:14]}：{len(keys)} 段中 {n} 段以「{top}…」起头"))

    # ⑪ 正文清单化（＝报告体契约 §〇 原先点名的 prose_enumeration，契约已改指本命中键）
    #    契约第 2 条：同类项超过 3 个即进 [TABLE]，正文只留论证。
    #    §〇 同时写明：用户指定句式时报此项属**预期 WARN，不必消除**，故只作提示级。
    for b in blocks:
        if b.kind != "正文":
            continue
        for sent in re.split(r"[。！？]", b.text):
            parts = [x for x in re.split(r"[、；;]", sent) if x.strip()]
            if len(parts) < ENUM_ITEMS_MIN:
                continue
            if not ENUM_VERB.search(parts[0]) or ENUM_SCOPE.search(parts[0]):
                continue
            if len(ENUM_CIRCLED.findall(sent)) >= 2:
                continue
            # 无谓语展开：并列项都是短名词短语才算清单；带谓语的分句是论证，不拦。
            short = sum(1 for x in parts[1:] if cjk(x) <= ENUM_ITEM_MAX_ZH)
            if short < ENUM_ITEMS_MIN - 1:
                continue
            hits.append(("正文清单化", b.line,
                         f"{len(parts)} 项并列未入表：{sent.strip()[:24]}…"))

    # ⑫ 两阶段（`配置/visual_stage`）——正文期不插图，配图期才查图描述。
    #    倒序做图的代价最大：正文一改，图全部重做。visual_stage=None 时本项目
    #    未采用两阶段（见 _visual_stage 注释），这两条不判。
    if visual_stage is False:
        for b in blocks:
            if b.kind == "图表" and ANY_IMAGE.match(b.text):
                hits.append(("第一阶段含图标记", b.line,
                             f"正文期出现图标记：{b.text[:26]}…"))
    if visual_stage is True:
        for b in blocks:
            if b.kind != "图表":
                continue
            m = IMAGE_DESC.match(b.text)
            if not m:
                continue                          # [IMAGE_ASSET] 用的是真截路径，不判描述
            desc = m.group(1).rsplit("|", 1)[0].rstrip("]").strip()
            n = cjk(desc)
            if n < IMG_DESC_MIN_ZH:
                hits.append(("图描述过短", b.line,
                             f"描述仅 {n} 汉字（宜≥{IMG_DESC_MIN_ZH}）：{desc[:20]}…"))

    # ⑬ 同一素材多次引用——一图两插，出件即事故。与阶段无关：标记在就该唯一。
    seen: dict[str, list[int]] = {}
    for b in blocks:
        if b.kind != "图表":
            continue
        m = IMAGE_ASSET.match(b.text)
        if m:
            seen.setdefault(m.group(1).strip(), []).append(b.line)
    for asset, where in seen.items():
        if len(where) >= 2:
            hits.append(("同一素材多次引用", where[1],
                         f"{asset} 被引用 {len(where)} 次（行 {'、'.join(map(str, where))}）"))

    # ⑭ 标题跳级——渲染端按层级派生编号，跳一级编号就从 1.1 蹦到 1.1.1.1。
    #    一级标题（`#`）由 check_draft_sync 的 DS-002 管（章标题由配置派生），此处不重复报。
    prev_depth = 0
    for b in blocks:
        if b.kind != "标题":
            continue
        if prev_depth == 0:
            if b.depth > 2:
                hits.append(("标题跳级", b.line,
                             f"章内首个标题是 {'#' * b.depth}，应从 ## 起：{b.text[:20]}"))
        elif b.depth > prev_depth + 1:
            hits.append(("标题跳级", b.line,
                         f"{prev_depth} 级直接跳到 {b.depth} 级：{b.text[:20]}"))
        prev_depth = b.depth

    # ⑮ 表替代叙述——表格文字量反超正文、且正文只剩一段，等于用表把论证省掉了。
    #    「清单型叶子」（正文两句 + 大表）是块级要素契约认可的形态，故只作提示级。
    for head, direct, _all in sections:
        tables = [b for b in direct if b.kind == "表格"]
        tbl = sum(mdblocks.table_text_zh(b) for b in tables)
        if not tbl:
            continue
        # 清单型叶子（大表 + 引出句）是块级要素契约认可的形态，颗粒度闸也按此放行——
        # 两个闸对同一形态给相反结论，作者只能二选一地违反其中一个。故此处排除。
        rows = max((sum(1 for r in b.raw if r.strip().startswith("|")) - 2)
                   for b in tables)
        if rows >= BIG_TABLE_ROWS:
            continue
        prose = sum(b.zh for b in direct if b.kind in ("正文", "列表"))
        n_para = sum(1 for b in direct if b.kind == "正文" and b.zh >= MIN_PARA_ZH)
        if tbl > prose and n_para <= TABLE_PARA_MAX:
            hits.append(("表替代叙述", head.line,
                         f"{head.text[:16]}：表内 {tbl} 字 > 正文 {prose} 字，实质段 {n_para}"))

    # ⑯ 实施阶段无时间——块型 10 的硬要求，此前无闸。
    #    时间可以写在子节或排期表里，故看全域块；父节已报则子节不再报（同一处问题一条）。
    reported_until = -1
    for head, _direct, whole in sections:
        if head.line <= reported_until:
            continue
        text = "".join(b.text for b in whole if b.kind in ("正文", "列表"))
        text += "".join("".join(b.raw) for b in whole if b.kind == "表格")
        strong = bool(SCHED_TITLE.search(head.text))
        weak = bool(SCHED_TITLE_WEAK.search(head.text)) and bool(PHASE_DEF.search(text))
        if not (strong or weak):
            continue
        if cjk(text) < SCHED_MIN_ZH or TIME_EXPR.search(text):
            continue
        hits.append(("实施阶段无时间", head.line,
                     f"{head.text[:16]}：{cjk(text)} 字内无「第N个月/季度/年」等排期表述"))
        reported_until = whole[-1].line if whole else head.line

    # ⑰ 脚手架残留——大纲模板的占位符漏进正文，等于把写作脚手架交给客户看。
    for i, ln in enumerate(lines, 1):
        for mark in SCAFFOLD_MARKS:
            if mark in ln:
                hits.append(("脚手架残留", i, f"出现「{mark}」：{ln.strip()[:30]}"))
                break

    # ⑱ 长段无分层——单段过长且所在节没有下级标题，读者没有落脚点。
    for head, direct, whole in sections:
        if any(b.kind == "标题" for b in whole):
            continue                              # 有子节＝已分层
        for b in direct:
            if b.kind == "正文" and b.zh > LONG_PARA_ZH:
                hits.append(("长段无分层", b.line,
                             f"{head.text[:14]}：单段 {b.zh} 字（>{LONG_PARA_ZH}）且本节无下级标题"))

    # ⑲ 段落重复——同类论述重复灌水。汉字二元组 Jaccard，全文两两比。
    paras = [b for b in blocks if b.kind == "正文" and b.zh >= MIN_PARA_ZH]
    grams = [_bigrams(b.text) for b in paras]
    for a in range(len(paras)):
        for c in range(a + 1, len(paras)):
            sim = _jaccard(grams[a], grams[c])
            if sim >= DUP_SIM:
                hits.append(("段落重复", paras[c].line,
                             f"与第 {paras[a].line} 行段落相似度 {sim:.2f}："
                             f"{paras[c].text[:20]}…"))
    return hits


def _fig_min() -> int:
    """整节无配图的字数门槛，0 = 不检查。由项目配置 `配图要求.整节字数门槛` 声明。

    为什么要开关：两份认可稿（某市、某省）通篇零图，纯文字报告是合法形态。
    配图要求源自用户对方案类交付件的要求（四轮共 18 条「补个图」），
    不是所有报告类型的通用底线，因此不能写死在闸里。
    """
    cfg = project_dir("配置") / "项目配置.json"
    if not cfg.exists():
        return 0
    try:
        d = json.loads(cfg.read_text(encoding="utf-8")).get("配图要求") or {}
    except Exception:
        return 0
    return int(d.get("整节字数门槛") or 0)


def main() -> int:
    if _THR_ERROR:
        print(f"❌ 阈值真源不可用：{_THR_ERROR}")
        return 2

    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    strict = "--strict" in sys.argv
    files = [Path(a) for a in args] or sorted(project_dir("草稿").glob("*.md"))
    files = [f for f in files if f.exists()]
    if not files:
        print("⚠️  没有找到草稿 md")
        return 0

    terms, exempt = _terms()
    fig_min = _fig_min()
    stage = _visual_stage()
    print("\n📝 报告体闸（交叉引用 / 图表解读 / 引子段 / 术语 / 写后结构）")
    if terms:
        print(f"   术语表已加载：{len(terms)} 条统一术语、{len(exempt)} 条例外")
    print("   两阶段：" + {None: "本项目未声明（图标记类判据不判）",
                          False: "第一阶段·正文期（不得出现 [IMAGE）",
                          True: "第二阶段·配图期（查图描述厚度）"}[stage])
    print("─" * 62)

    # --hook：只跑清单里标了 进hook 的检查项。落盘那一刻单文件可判的才进钩子，
    # 需要跨文件聚合的（整节无配图、公式健全性）留在出件时。
    only = _hook_items() if "--hook" in sys.argv else None
    total = n_block = 0
    for md in files:
        hits = analyze(md, terms, exempt, fig_min, stage)
        if only is not None:
            hits = [h for h in hits if h[0] in only]      # 精确相等，不做前缀退让
        total += len(hits)
        n_block += sum(1 for cat, _, _ in hits if _level(cat) == "阻断")
        flag = "✅" if not hits else "⚠️"
        print(f"\n▪ {md.name}　{flag} {len(hits)} 处")
        by: dict[str, list] = {}
        for cat, ln, txt in hits:
            by.setdefault(cat, []).append((ln, txt))
        for cat, arr in by.items():
            print(f"   [{_level(cat)}·{cat}] {len(arr)} 处")
            for ln, txt in arr[:4]:
                print(f"      · 第{ln}行　{txt}")
            if len(arr) > 4:
                print(f"      · …另 {len(arr) - 4} 处")

    print("\n" + "─" * 62)
    if not total:
        print("✅ 报告体检查通过")
        return 0
    mark = "❌" if n_block else "⚠️ "
    print(f"{mark} 合计 {total} 处（阻断 {n_block}、提示 {total - n_block}）。"
          "改法见 assets/contracts/报告体契约.md 的六条铁律。")
    # 闸协议：阻断→2、仅提示→1、无→0。
    # --strict 只是开发者自查标志（把提示也当失败），流水线不得使用——
    # 旧的独立总验收脚本曾以 --strict 调本闸，导致提示级命中把出件也拦下来。
    if n_block:
        return 2
    return 2 if strict else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:                       # noqa: BLE001
        # 闸协议（assets/contracts/闸协议.md）：未捕获异常必须归一为 2。
        # Python 未捕获异常本身返 1，会被聚合器读成"提示"——配置损坏、文件读不动
        # 这类执行错误于是静默降级成 WARN，闸看着绿其实根本没跑完。
        print(f"❌ {Path(__file__).stem} 执行错误：{type(e).__name__}: {e}")
        sys.exit(2)
