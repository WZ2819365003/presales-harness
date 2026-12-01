#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""设问框架 / 口语动词 / 口语关联 三个新分类的回归（工作包 C11）。

问题清单 2.2 记的是同一类失效**第三次**发作：口语闸判词不判句式。
词表 2026-08-20 加过 `正则: true` 的 QS-01～QS-05，但那五条覆盖的是
**五种已知句式**，覆盖不了「设问框架」这一**类**——
「所要回答的，是 X」与「回答的是 X」结构相同，前者不在表里就放行。
本批把设问框架做成结构判据（QF-01～QS-05 的 QF 前缀），
并把口语动词（CV-）与口语关联（CC-）两类从 25 处实测反例归纳出来。

三条硬判据，缺一条这批判据就不算立住：

1. **反例要抓得住**——`fixtures/口语反例_2026-09-07.md` 25 段，按规则 ID 断言。
2. **认可稿零误报**——两份认可稿在新分类上必须 0 命中。这是硬线：有命中就收窄判据，
   不许去改认可稿里的句子（认可稿是标尺，不是待改稿）。
3. **每条判据配一个必须放行的近形词**——问题清单 2.4 的教训：
   「成本节约」被 `本节` 收进去，两处误报就把一份合规稿推过提示线。
   中文没有词边界，字面判据全都有这个风险，只能逐条配反例。

本测试不读 `.current_project`，也不依赖任何项目目录。
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "lib" / "scripts"
FIXTURES = Path(__file__).resolve().parent / "fixtures"
FIXTURE = FIXTURES / "口语反例_2026-09-07.md"
WORDLIST = ROOT / "assets" / "contracts" / "口语词表.json"
PENDING = ROOT / "assets" / "contracts" / "闸清单.json"   # 2026-09-07 合并后指向清单本体
CASES = ROOT / "assets" / "案例资源库"

sys.path.insert(0, str(SCRIPTS))
import check_colloquial as C  # noqa: E402

NEW_CATEGORIES = ("设问框架", "口语动词", "口语关联")
MARKER = re.compile(r"^<!--\s*(\d+)\s*·\s*(\S+)\s*-->$")


def _rules() -> list[dict]:
    return C.load_wordlist(WORDLIST)


def _new_rules() -> list[dict]:
    return [r for r in _rules() if r["分类"] in NEW_CATEGORIES]


def _scan_text(tmp_path: Path, text: str, name: str = "t.md"):
    p = tmp_path / name
    p.write_text(text if text.endswith("\n") else text + "\n", encoding="utf-8")
    return C.scan(p, _rules())


def _expected() -> list[tuple[int, str, int]]:
    """从 fixture 的段前注释读 (段号, 应命中的规则 ID, 段落所在行号)。"""
    out = []
    for i, ln in enumerate(FIXTURE.read_text(encoding="utf-8").split("\n")):
        m = MARKER.match(ln.strip())
        if m:
            out.append((int(m.group(1)), m.group(2), i + 2))  # 注释下一行即该段
    return out


# ── 一、判据本身的形状 ──────────────────────────────────────────────────────
def test_three_new_categories_exist():
    d = json.loads(WORDLIST.read_text(encoding="utf-8"))
    for cat in NEW_CATEGORIES:
        assert isinstance(d.get(cat), list) and d[cat], f"词表缺分类「{cat}」"


def test_each_new_category_meets_minimum_size():
    """口语动词 / 口语关联 各 ≥10 条——工作包给的下限，少于此就是又在逐个手加。"""
    by_cat = {c: [r for r in _new_rules() if r["分类"] == c] for c in NEW_CATEGORIES}
    assert len(by_cat["设问框架"]) >= 4, "设问框架应覆盖模式族而非单点"
    assert len(by_cat["口语动词"]) >= 10, f"口语动词只有 {len(by_cat['口语动词'])} 条"
    assert len(by_cat["口语关联"]) >= 10, f"口语关联只有 {len(by_cat['口语关联'])} 条"


def test_new_rules_have_stable_ids_and_prefix():
    prefix = {"设问框架": "QF-", "口语动词": "CV-", "口语关联": "CC-"}
    for r in _new_rules():
        rid = r.get("ID", "")
        assert rid.startswith(prefix[r["分类"]]), f"{r['分类']} 的条目 ID 不合前缀约定：{rid}"
        assert r.get("改为"), f"{rid} 没写「改为」——闸报了不给替换等于只骂人不指路"
        assert r.get("级别") in ("提示", "阻断"), f"{rid} 级别缺失"


def test_new_rules_are_all_advisory():
    """本批全定提示级：结构判据的歧义面比字面词条大，阻断会逼人绕闸。"""
    assert all(r["级别"] == "提示" for r in _new_rules())


def test_new_rules_carry_a_false_positive_note():
    """问题清单 2.4 的要求：每条判据至少配一个必须放行的近形词，写在备注里。"""
    missing = [r["ID"] for r in _new_rules() if "放行例" not in (r.get("备注") or "")]
    assert not missing, f"以下条目没写放行例：{missing}"


def test_regex_entries_compile_and_carry_no_prefix():
    """词表存**裸正则**，不带 `re:` 前缀（两套机制并存会把前缀当成正则正文）。"""
    for r in _new_rules():
        if r.get("正则"):
            assert not r["词"].startswith("re:"), f"{r['ID']} 带了 re: 前缀"
            re.compile(r["词"])


def test_ids_unique_across_whole_wordlist():
    ids = [r["ID"] for r in _rules() if r.get("ID")]
    dup = {i for i in ids if ids.count(i) > 1}
    assert not dup, f"重复的规则 ID：{dup}"


def test_hit_carries_rule_id(tmp_path):
    """按 ID 断言才可复现：正则条目显示的是命中原文，原文随句子而变。"""
    hits = _scan_text(tmp_path, "园区用能画像所要刻画的，是各类负荷在日内的分布形态。")
    assert any(h.rule_id == "QF-01" for h in hits), [h.__dict__ for h in hits]


# ── 二、反例要抓得住 ────────────────────────────────────────────────────────
def test_fixture_exists_and_paragraphs_are_full_sentences():
    assert FIXTURE.exists(), "缺少反例 fixture"
    lines = FIXTURE.read_text(encoding="utf-8").split("\n")
    exp = _expected()
    assert len(exp) == 25, f"fixture 有 {len(exp)} 段，问题清单 2.2 记的是 25 处"
    for no, rid, ln in exp:
        para = lines[ln - 1]
        zh = len(re.findall(r"[一-鿿]", para))
        assert zh >= 40, f"第 {no} 段只有 {zh} 个汉字，不成完整句"


def test_fixture_hit_ratio_meets_acceptance_line():
    """验收判据：25 处反例 ≥20 处命中。"""
    hits = C.scan(FIXTURE, _rules())
    by_line: dict[int, set[str]] = {}
    for h in hits:
        by_line.setdefault(h.line_no, set()).add(h.rule_id)
    hit = [no for no, rid, ln in _expected() if rid in by_line.get(ln, set())]
    assert len(hit) >= 20, f"25 段只命中 {len(hit)} 段，低于验收线 20"


def test_fixture_hits_are_asserted_by_rule_id():
    """逐段按 ID 断言——计数会随词表增补而变，ID 不会。

    第 25 段（「二者合起来才构成」）标为预期漏：`合起来` 在 0806 稿里有一处
    同形的真命中（「四套方法合起来构成本方案的技术主线」），加这条会让一份
    已通过的稿子变红。改那份稿子不在本包范围内，故本轮留空，记在回报里交验收判。
    """
    hits = C.scan(FIXTURE, _rules())
    by_line: dict[int, set[str]] = {}
    for h in hits:
        by_line.setdefault(h.line_no, set()).add(h.rule_id)
    missed = [(no, rid) for no, rid, ln in _expected()
              if not rid.startswith("预期漏") and rid not in by_line.get(ln, set())]
    assert not missed, f"以下段落未被其应命中的规则收住：{missed}"


def test_question_frame_family_not_single_points(tmp_path):
    """设问框架必须是模式族：换一个动词、换一处停顿仍要收得住。"""
    for i, s in enumerate(("政策与市场环境所要回答的，是园区参与市场的价格机制。",
                           "园区用能画像所要刻画的，是三类负荷的日内分布。",
                           "总体建设方案所要说明的，是四个子系统之间的接口关系。",
                           "能源侧的制约因素，指的是容量、承重与距离那几件事。",
                           "投资与收益这两件事必须同时成立。")):
        ids = {h.rule_id for h in _scan_text(tmp_path, s, f"qf{i}.md")}
        assert ids & {"QF-01", "QF-02", "QF-03", "QF-04", "QF-05"}, f"未收住：{s}"


# ── 三、认可稿零误报（硬线） ────────────────────────────────────────────────
def test_accepted_cases_have_zero_new_category_hits():
    """两份认可稿在新分类上必须零命中。

    有命中就收窄判据——不许改认可稿里的句子。认可稿是标尺本身：
    把标尺改成合乎闸的样子，闸就再也证明不了任何事。
    """
    files = sorted(CASES.glob("*/原文.md"))
    assert len(files) >= 2, "认可稿语料缺失，这条硬线就失去了锚点"
    bad = []
    for f in files:
        for h in C.scan(f, _rules()):
            if h.category in NEW_CATEGORIES:
                bad.append(f"{f.parent.name}:{h.line_no} [{h.rule_id}] {h.excerpt}")
    assert not bad, "新分类在认可稿上误报（须收窄判据，不得改认可稿）：\n  " + "\n  ".join(bad)


def test_accepted_case_question_framing_still_passes(tmp_path):
    """认可稿的「问题界定」句型是报告体契约铁律四推荐的写法，不能被新判据收走。"""
    s = ("优化调度所回答的问题是：在已知未来价格与各资源可调能力的前提下，"
         "如何确定每个时段每类资源的出力。")
    ids = {h.rule_id for h in _scan_text(tmp_path, s)}
    assert not (ids & {"QF-01", "QF-02", "QF-03", "QF-04", "QF-05"}), \
        f"新判据收走了认可稿句型：{ids}"


# ── 四、放行例：每条判据的近形词 ────────────────────────────────────────────
ALLOWLIST = [
    # 工作包点名的三条：报告体契约 2.5 的推荐句式，撞上就是判据比问题宽一层
    "其目的在于把峰谷价差转化为可结算的收益。",
    "原因在于园区侧的计量点数量不足，无法支撑分项计量。",
    "依据在于广东电力现货市场的结算规则与偏差考核办法。",
    # 逐条判据的近形词
    "要判断园区是否具备参与市场的条件，须先厘清其电负荷的工艺归属。",   # QF-05
    "调度中心同时确认了两件事，也把失联这件事判准。",                   # QF-04
    "该批物资优先看护，抢先看的样片不计入验收。",                       # CV-01
    "下调能力则可在倒送超限时充当兜底，作为兜底机制长期保留。",         # CV-02
    "轴承与轴颈采用压入式配合，压入法施工前须核对过盈量。",             # CV-03
    "峰段机组独占满负荷运行时段，其余机组按曲线调节。",                 # CV-05
    "齿轮咬合间隙与咬合桩支护深度均按规范取值。",                       # CV-06
    "某一分区已越界而其余分区尚有裕度时，荷电越界不会立刻故障。",       # CV-07
    "不动产登记资料与按兵不动的备用机组均不在本期范围。",               # CV-08
    "设备吃力不均时，吃水深度随之变化。",                               # CV-09
    "外汇敞口按盯住汇率制折算，不另设套保。",                           # CV-11
    "统一调整就绪时间后，各站的检修窗口即可归并。",                     # CC-01
    "离散度越大信息量越大、权重越高，离散度越大者权重越高。",           # CC-02
    "不只调度侧要改，计量侧也不动原有接线。",                           # CC-03
    "成就算法优势的是数据积累，而非造就算力的堆叠。",                   # CC-05
    "中止已排任务是因为中止本身有代价，而已排任务的资源已锁定。",       # CC-06
    "违反正常工况的操作按反正弦函数标定的阈值告警。",                   # CC-11
    "系统不管理该类资源，其台账仍由资产部门维护。",                     # CC-12
    "该偏差一来源于计量误差，二受采样周期影响。",                       # CC-13
]


def test_allowlist_all_pass(tmp_path):
    """放行例全部不得被新分类收走——误报要修不要绕（红线十二）。"""
    bad = []
    for i, s in enumerate(ALLOWLIST):
        for h in _scan_text(tmp_path, s, f"ok{i}.md"):
            if h.category in NEW_CATEGORIES:
                bad.append(f"[{h.rule_id}] 「{h.word}」 ← {s}")
    assert not bad, "新分类误伤了合法书面语：\n  " + "\n  ".join(bad)


# ── 五、闸清单登记 ──────────────────────────────────────────────────────────
_CL_IDS = ("CL-006", "CL-007", "CL-008")


def _cl_rows():
    """合并后本包三条已在 闸清单.json 里，按 ID 取，不再假定整份文件都是本包的。"""
    rows = json.loads(PENDING.read_text(encoding="utf-8"))["检查项"]
    return [r for r in rows if r.get("检查项ID") in _CL_IDS]


def test_pending_manifest_registers_three_categories():
    """新分类要进闸清单才算建成——机制建了没入口等于没建。

    本批写进 `闸清单.json`（不直接改 闸清单.json：多个工作包并行，
    同一份清单同时被改会互相覆盖），由验收方合并。
    """
    assert PENDING.exists(), "缺少 闸清单.json"
    rows = _cl_rows()
    assert len(rows) == 3, f"闸清单应含本包三条，实得 {len(rows)}"
    need = {"程序", "检查项ID", "命中键", "级别", "进dry_run", "进release", "进hook", "状态"}
    keys = set()
    for r in rows:
        assert need <= set(r), f"{r.get('检查项ID')} 缺字段 {need - set(r)}"
        assert r["程序"] == "check_colloquial"
        assert r["级别"] in ("提示", "阻断")
        assert r["状态"] in ("planned", "active")
        assert r["进hook"] is True
        keys.add(r["命中键"])
    assert keys == set(NEW_CATEGORIES), f"命中键与分类名不一致：{keys}"


def test_pending_hit_keys_match_category_names_verbatim():
    """命中键必须与闸 Hit 里发的分类名逐字相同——闸清单是判据的唯一真源。"""
    rows = _cl_rows()
    emitted = {h.category for h in C.scan(FIXTURE, _rules())}
    for r in rows:
        assert r["命中键"] in emitted, \
            f"清单登记的命中键「{r['命中键']}」在实际命中里找不到（分类名漂了）"


def test_pending_ids_do_not_collide_with_active_manifest():
    """合并后改判唯一性：本包三条各出现恰好一次，且全表 ID 无重复。"""
    live = json.loads((ROOT / "assets/contracts/闸清单.json").read_text(encoding="utf-8"))
    ids = [r["检查项ID"] for r in live["检查项"]]
    assert len(ids) == len(set(ids)), "闸清单里有重复的检查项 ID"
    for i in _CL_IDS:
        assert ids.count(i) == 1, f"{i} 应在闸清单出现恰好一次，实得 {ids.count(i)}"


# ── 六、契约与词表不得各说各话 ──────────────────────────────────────────────
def test_contract_section_lists_the_new_families():
    """报告体契约 2.6 是给写作子代理看的，词表是执行值。两份手写一定漂移。"""
    # 契约正文用 ** ** 强调反例的关键字，比对前先剥掉，否则断言会跟着排版走
    txt = (ROOT / "assets/contracts/报告体契约.md").read_text(encoding="utf-8").replace("*", "")
    assert "2.6" in txt and "设问框架" in txt, "报告体契约缺 2.6 小节"
    for w in ("所要回答的", "抵消掉", "只调配置不改代码", "口语动词", "口语关联"):
        assert w in txt, f"契约 2.6 未列出反例「{w}」"
    for cat in NEW_CATEGORIES:
        assert cat in txt, f"契约 2.6 未提及分类「{cat}」"
    # 契约里点名放行的三条，必须真的在测试的放行例里（两处各写一份必然漂移）
    for w in ("其目的在于", "原因在于", "依据在于"):
        assert w in txt and any(w in s for s in ALLOWLIST), f"「{w}」两处口径不一致"
