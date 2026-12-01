#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""事实安全闸：正文里的外部事实必须登记来源，不能是编出来的。

**为什么建**：用户四轮意见里三次点到这件事——「这个就不瞎编了」（R1-03）、
「不要预设数据」（R4-07）、「不要带数据，只需要把指标逐一验证」（R4-19）。
harness 此前只有契约文字，没有任何闸。

**为什么不是"扫所有数字"**：实测全稿 114 个带单位数值，最高频的是
`15 分钟`（28 次）、`5%`、`15 项`——这些是**设计参数**，作者自己定的，
不存在编造风险。把它们全报出来，闸就成了噪声源，第一天就会被人绕过去。

因此扫描面只对准**真正会被编造的三类**：

  ① 机构与项目名称——「南方能源大数据中心」「某某电网公司」
  ② 政策与标准文件名——《…》书名号内的
  ③ 带引用语气的外部数据——「约 14.5 亿元」「已投运 2000 架」「准确率超过 95%」
     判据是**引用语气词**（约/达/超过/已/现/规划/累计）+ 数值，
     不是数值本身。作者写「取 20%」是设定，写「已达 20%」是引用。

登记在 `配置/数据来源.json` 的一律放行。**未登记的不做机器分类**——
分类由人在登记时完成（外部事实要出处、示意值要标注句式），
机器只判"登记了没有"。Codex 审计指出「未登记的外部事实无法先验分类」，正是此意。

**级别**：第一阶段全部提示，配合人工金标跑满一轮、误报率降到
`颗粒度基准.json` 记的准入线以下，才把事实型章节内的未登记项升为阻断。

─────────────────────────────────────────────────────────────────────────────
**登记去实现耦合（C4，2026-09-07）**

老版的登记键是**闸切出来的那个字面串**：候选串归一化后拿去精确匹配
`规范文本`。后果有二，都在问题清单 2.3 记着：

  ① 登记表被迫照抄闸的实现细节——实测要登记 `已超 250 万千瓦`、`约 30 个`
    （原文「约 30 个月」，「月」被 `QUOTED` 的单位表切掉了）这种串。
    **闸的正则一改，全部登记失效**。
  ② 同一个事实（「深圳虚拟电厂接入容量超 250 万千瓦」）在完整版和简版
    要各登记一遍，因为登记表是项目级的。

现在登记项支持三种写法，**命中任一即算已登记**：

  ┌ 规范文本（人读的事实标识，向后兼容：没有 `匹配` 的老登记按逐字相同判）
  ├ 匹配.模式   `{"模式": "(?:已)?超?\\s*250\\s*万千瓦"}`  正则，原串与归一串都试
  └ 匹配.别名   `{"别名": ["250万千瓦", "30个月"]}`        归一后按词边界包含判

并支持**共享事实库**：登记表顶层写 `"引用": ["assets/事实库/<客户或主题>.json"]`，
把整库并进来。同一客户、同一批外部事实只登记一次，完整版与简版共用。

`load_registry(project)` 是**唯一读取入口**：它先经 `project_config.load_merged`
并上 `母本`（C2 的派生件继承），再展开 `引用` 的共享事实库，最后叠本项目自己的登记。
其他地方一律经此取数，不要自己 `json.load` 一份——黑名单历史上两个源不接线的教训
在 CLAUDE.md 记着。

用法:
    python3 lib/scripts/check_fact_safety.py [草稿/0X.md ...]
    python3 lib/scripts/check_fact_safety.py --project projects/<项目目录>
    python3 lib/scripts/check_fact_safety.py --candidates    # 只列候选，供建登记表
退出码: 0 通过 / 1 有未登记项（提示级）/ 2 执行错误
"""
from __future__ import annotations

import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mdblocks  # noqa: E402
import project_config as PC  # noqa: E402 —— 母本/extends 合并视图（C2），登记表的上游一层
from _paths import HARNESS_ROOT, project_dir  # noqa: E402

CATEGORIES = ("外部事实", "客户输入", "设计目标", "计算结果", "工程假设", "示意值")
# 每类必须给出的证据字段——没有证据的登记等于把编造合法化
EVIDENCE = {
    "外部事实": "出处",
    "客户输入": "来源文件",
    "设计目标": "决策依据",
    "计算结果": "载荷键",
    "工程假设": "假设声明",
    "示意值": "标注句式",
}

# ① 机构与项目名称：以「中心/公司/集团/研究院/枢纽/场站」收尾的专有名词。
# 前缀里不能出现虚词与指代词——否则 `[一-龥]{2,12}` 会贪心吞掉前面的正文，
# 把「使单机柜功率密度由传统数据中心」整段当成机构名（实测 45 个候选里 30 个是这么来的）。
_FUNC = "的由是使在和与或则但该本某其了将把对从个每这那并且也都不"
# 「场站」「变电站」是设施通称不是机构名，收了会把「新能源场站」这类术语全报出来。
# 「落地于」「位于」这类动词也要挡在前缀外，否则会把动词一起吞进机构名。
_LEAD = _FUNC + "落地位于设在建成投运接入依托"
ORG = re.compile(rf"[^{_LEAD}\s，。；、]{{2,16}}"
                 r"(?:大数据中心|电网公司|供电局|研究院|枢纽节点)")
# ② 政策与标准文件名
DOC = re.compile(r"《[^》]{2,40}》")
# ③ 引用语气 + 数值：作者写「取 20%」是设定，写「已达 20%」是引用
QUOTED = re.compile(
    r"(?:约|达|超过|已|现|规划|累计|实测|统计|发布|投运|建成)[^，。；]{0,6}"
    r"\d+(?:\.\d+)?\s*(?:亿元|万元|元|万千瓦|兆瓦|MW|kW|架|台|个|座|%|吨)")

# `QUOTED` 的单位表是**枚举**，遇到更长的单位就会从中间截断：原文「约 30 个月」
# 被切成「约 30 个」（问题清单 2.3 的原始症状），登记表只好照抄这个残串。
# 修法是向右吸收**一个**汉字单位字。集合刻意收得很窄——实测两个某港区项目 + 案例库
# 里数值后紧跟的汉字有「个月/台纯/个日/枪大/台重/个时/吨每/个块/个乘」等，
# 只有「个月」是被截断的单位，其余下一字都不在本集合内，不会被吸走。
_UNIT_TAIL = "月年台座枪个张"


# 本项目术语与通称不是"机构名"——这类词满篇都是，不排除会淹掉真命中
GENERIC = ("数据中心内", "数据中心的", "本数据中心", "该数据中心", "同类数据中心",
           "数据中心", "算力中心")


class GateError(Exception):
    """闸的输入损坏。按闸协议属执行错误级，返 2。"""


# ─── 登记表：读取 → 编译匹配器 → 判命中 ──────────────────────────────────────
@dataclass
class Matcher:
    """一条登记项编译后的形态。`源` 记它来自项目登记表还是哪个共享事实库。"""
    item: dict
    源: str
    规范: str                                   # 归一后的规范文本（向后兼容的精确键）
    模式: list = field(default_factory=list)     # 编译好的正则
    别名: list = field(default_factory=list)     # 归一后的别名串

    @property
    def id(self) -> str:
        return str(self.item.get("id") or "?")


def _load_json(f: Path) -> dict:
    try:
        return json.loads(f.read_text(encoding="utf-8"))
    except Exception as e:                       # noqa: BLE001
        raise GateError(f"{f.name} 解析失败：{e}") from e


def _resolve_library(ref: str, project: Path) -> Path:
    """共享事实库路径：先按 harness 根解析，再按项目根解析。"""
    for base in (HARNESS_ROOT, project):
        p = (base / ref)
        if p.is_file():
            return p
    raise GateError(f"引用的共享事实库不存在：{ref}"
                    f"（在 {HARNESS_ROOT} 与 {project} 下都没找到）")


def load_registry(project: Path | None = None) -> dict:
    """**唯一读取入口**：返回登记表的合并视图 `{"说明":…, "事实型章节":[…], "登记":[…]}`。

    合并链只有一条，从下往上叠：

        母本（`extends`，C2 的 `project_config.load_merged`）
          → 共享事实库（顶层 `引用` 列出的 `assets/事实库/*.json`，本函数展开）
            → 本项目自己的登记

    `引用` 的每个库其 `登记` 整体并入，每条带上 `_源` 标明出自哪个库
    （报错时要指得回原文件）。库自己也可以再 `引用` 别的库，按引用图深度优先展开，
    同一个库只并一次（防环）。

    **别在调用方各写一遍读取**：黑名单历史上两个源不接线的教训在 CLAUDE.md 记着，
    单一真源接线是本 harness 的既定 doctrine。
    """
    root = Path(project).resolve() if project is not None else None
    if not (_project_dir("配置", root) / "数据来源.json").exists():
        return {}
    try:
        base = PC.load_merged("数据来源", root=root)
    except PC.InheritError as e:
        raise GateError(f"数据来源.json 继承链读取失败：{e}") from e
    if not isinstance(base, dict):
        raise GateError("数据来源.json 顶层必须是对象")

    merged = dict(base)
    登记: list = []
    seen: set = set()
    home = root if root is not None else _data_root()

    def _pull(d: dict, 源: str) -> None:
        for ref in d.get("引用", []) or []:
            if not isinstance(ref, str):
                raise GateError(f"{源} 的『引用』只能是文件路径字符串，得到 {ref!r}")
            lib = _resolve_library(ref, home)
            key = str(lib.resolve())
            if key in seen:
                continue
            seen.add(key)
            ld = _load_json(lib)
            if not isinstance(ld, dict):
                raise GateError(f"共享事实库 {lib.name} 顶层必须是对象")
            _pull(ld, lib.name)
            for it in ld.get("登记", []) or []:
                登记.append({**it, "_源": lib.name})

    _pull(base, "数据来源.json")
    for it in base.get("登记", []) or []:
        登记.append({**it, "_源": it.get("_源", "项目登记表")})
    merged["登记"] = 登记
    return merged


def build_matchers(reg: dict) -> list[Matcher]:
    """把登记项编译成匹配器，顺带做登记表体检（体检不过一律 GateError → 返 2）。"""
    out: list[Matcher] = []
    for item in reg.get("登记", []) or []:
        源 = item.get("_源", "项目登记表")
        ident = f"登记项 {item.get('id')}（{源}）"
        cat = item.get("类别")
        if cat not in CATEGORIES:
            raise GateError(f"{ident} 的类别「{cat}」不在 {CATEGORIES}")
        need = EVIDENCE[cat]
        if not (item.get("证据") or {}).get(need):
            raise GateError(f"{ident}（{cat}）缺证据字段「{need}」——"
                            "没有证据的登记等于把编造合法化")
        text = item.get("规范文本")
        if not text:
            raise GateError(f"{ident} 缺『规范文本』——它是这条事实的人读标识，"
                            "即使用了『匹配』也必须写")
        m = Matcher(item=item, 源=源, 规范=_norm(text))

        spec = item.get("匹配")
        if spec is not None:
            if not isinstance(spec, dict) or not ({"模式", "别名"} & set(spec)):
                raise GateError(f"{ident} 的『匹配』必须是 "
                                "{\"模式\": \"<正则>\"} 或 {\"别名\": [\"…\"]}")
            pat = spec.get("模式")
            if pat is not None:
                if not isinstance(pat, str) or not pat.strip():
                    raise GateError(f"{ident} 的『匹配.模式』必须是非空正则字符串")
                try:
                    c = re.compile(pat)
                except re.error as e:
                    raise GateError(f"{ident} 的『匹配.模式』不是合法正则：{e}") from e
                # `.*` / `\d*` 这类能匹配空串的模式会把整张候选表一次放行——
                # 白名单写宽了不报错，只会让闸静默失效，所以在登记时就拦。
                if c.search(""):
                    raise GateError(f"{ident} 的『匹配.模式』能匹配空串，过宽——"
                                    "它会把所有候选串一次放行，等于关掉本闸")
                m.模式.append(c)
            al = spec.get("别名")
            if al is not None:
                if not isinstance(al, list) or not al or not all(
                        isinstance(a, str) and a.strip() for a in al):
                    raise GateError(f"{ident} 的『匹配.别名』必须是非空字符串数组")
                m.别名 = [_norm(a) for a in al]
        out.append(m)
    return out


def _norm(t: str) -> str:
    return re.sub(r"[\s，,。、《》()（）]", "", t)


def _alias_hit(norm_cand: str, norm_alias: str) -> bool:
    """别名按「归一后包含」判，但不许从数字中间切进去。

    直接用子串会出事：别名「20%」能匹配候选「约 120%」。所以命中位置的
    左右两侧都不能是数字——「约120%」里「20%」的左邻是 `1`，判不命中；
    「已超250万千瓦」里「250万千瓦」的左邻是「超」，判命中。
    """
    if not norm_alias:
        return False
    start = 0
    while True:
        i = norm_cand.find(norm_alias, start)
        if i < 0:
            return False
        j = i + len(norm_alias)
        left = norm_cand[i - 1] if i else ""
        right = norm_cand[j] if j < len(norm_cand) else ""
        if not (left.isdigit() or right.isdigit()):
            return True
        start = i + 1


def is_registered(text: str, matchers: list[Matcher]) -> Matcher | None:
    """候选串命中哪条登记项；都不命中返 None。

    三种写法并列，命中任一即算已登记：规范文本逐字（向后兼容）／模式／别名。
    """
    n = _norm(text)
    for m in matchers:
        if m.规范 and m.规范 == n:
            return m
        for p in m.模式:
            if p.search(text) or p.search(n):
                return m
        for a in m.别名:
            if _alias_hit(n, a):
                return m
    return None


# ─── 项目定位：默认当前项目，`--project` 可显式指定（测试与批量核查用） ───────
def _data_root() -> Path:
    from _paths import DATA_ROOT
    return DATA_ROOT


_DIR_ALIASES = {"配置": ("配置", "config"), "草稿": ("草稿",)}


def _project_dir(kind: str, project: Path | None) -> Path:
    if project is None:
        return project_dir(kind)
    for n in _DIR_ALIASES.get(kind, (kind,)):
        p = project / n
        if p.is_dir():
            return p
    return project / _DIR_ALIASES.get(kind, (kind,))[0]


def _registry(project: Path | None = None) -> tuple[list[Matcher], list]:
    """(匹配器表, 事实型章节名)。缺省不检查。"""
    reg = load_registry(project)
    if not reg:
        return [], []
    return build_matchers(reg), reg.get("事实型章节", [])


def load_matchers(project: Path | None = None,
                  类别: tuple[str, ...] | None = None) -> list[Matcher]:
    """给**别的闸**用的入口：直接拿到编译好的匹配器，按类别可筛。

    `check_case_reference` 的「外部参考件事实疑似泄入」要判「这个候选串是不是
    本项目已登记的同一公开事实」，判的是同一件事，就必须用同一套匹配——
    自己再读一份登记表、只比 `规范文本` 的字面串，登记一改成模式/别名就会少认。
    用法：`FS.is_registered(候选串, FS.load_matchers(root, ("外部事实", "客户输入")))`。
    """
    ms, _ = _registry(project)
    if 类别 is not None:
        ms = [m for m in ms if m.item.get("类别") in 类别]
    return ms


# ─── 候选切分 ────────────────────────────────────────────────────────────────
def quoted_candidates(text: str) -> list[str]:
    """`QUOTED` 命中串，向右吸收一个汉字单位（治「约 30 个月」被切成「约 30 个」）。"""
    out = []
    for m in QUOTED.finditer(text):
        e = m.end()
        if e < len(text) and text[e] in _UNIT_TAIL:
            e += 1
        out.append(text[m.start():e])
    return out


def candidates(files: list[Path]) -> list[tuple[str, int, str, str]]:
    """返回 [(文件, 行号, 类型, 原文)]。"""
    out = []
    for f in files:
        for b in mdblocks.parse(f):
            if b.kind not in ("正文", "列表", "表格"):
                continue
            text = b.text or " ".join(b.raw)
            for m in DOC.finditer(text):
                out.append((f.name, b.line, "政策文件", m.group(0)))
            for m in ORG.finditer(text):
                if m.group(0) in GENERIC:
                    continue
                out.append((f.name, b.line, "机构名称", m.group(0)))
            for s in quoted_candidates(text):
                out.append((f.name, b.line, "引用数据", s))
    return out


def _project_arg(argv: list[str]) -> tuple[Path | None, list[str]]:
    """取出 `--project <路径>`，返回 (项目根, 余下参数)。"""
    proj = None
    rest = []
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == "--project":
            if i + 1 >= len(argv):
                raise GateError("--project 后面要跟项目目录")
            proj = Path(argv[i + 1]).resolve()
            if not proj.is_dir():
                raise GateError(f"--project 指定的目录不存在：{argv[i + 1]}")
            i += 2
            continue
        if a.startswith("--project="):
            proj = Path(a.split("=", 1)[1]).resolve()
            i += 1
            continue
        rest.append(a)
        i += 1
    return proj, rest


def main() -> int:
    project, rest = _project_arg(sys.argv[1:])
    args = [a for a in rest if not a.startswith("--")]
    files = [Path(a) for a in args] or sorted(
        _project_dir("草稿", project).glob("*.md"))
    files = [f for f in files if f.exists() and not f.name.startswith("_")]
    if not files:
        print("⚠️  没有找到草稿 md")
        return 0

    cands = candidates(files)
    if "--candidates" in sys.argv:
        print(f"\n📋 事实候选 {len(cands)} 项（供建 配置/数据来源.json）")
        for fn, ln, kind, txt in cands:
            print(f"  {kind}　{fn}:{ln}　{txt}")
        return 0

    matchers, fact_chapters = _registry(project)
    库 = sorted({m.源 for m in matchers if m.源 != "项目登记表"})
    print(f"\n🔍 事实安全闸（候选 {len(cands)} 项 / 登记 {len(matchers)} 项"
          + (f" / 引用事实库 {len(库)} 个：{'、'.join(库)}" if 库 else "") + "）")
    print("─" * 62)
    if not matchers:
        print("ℹ️  未建 配置/数据来源.json，跳过。")
        print("   建表：python3 lib/scripts/check_fact_safety.py --candidates")
        return 0

    miss = [(fn, ln, kind, txt) for fn, ln, kind, txt in cands
            if is_registered(txt, matchers) is None]
    if not miss:
        print(f"✅ {len(cands)} 项事实全部有来源登记")
        return 0

    in_fact_chapter = [x for x in miss if any(c in x[0] for c in fact_chapters)]
    for fn, ln, kind, txt in miss[:14]:
        flag = "🔶" if any(c in fn for c in fact_chapters) else "·"
        print(f"  {flag} [{kind}] {fn}:{ln}　「{txt}」未登记")
    if len(miss) > 14:
        print(f"  · …另 {len(miss) - 14} 项")

    print("\n" + "─" * 62)
    print(f"⚠️  {len(miss)} 项未登记（其中事实型章节内 {len(in_fact_chapter)} 项）。")
    print("   登记在 配置/数据来源.json，按类别给出证据；确属示意值的要标注句式。")
    print("   登记键有三种写法：规范文本逐字 / 匹配.模式（正则）/ 匹配.别名；"
          "同一客户的外部事实建议放 assets/事实库/ 并用顶层『引用』并入。")
    print("   本闸第一阶段全部提示级——误报率降到准入线以下后，"
          "事实型章节内的未登记项才升为阻断。")
    return 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except GateError as e:
        print(f"❌ {e}")
        sys.exit(2)
    except Exception as e:                       # noqa: BLE001
        print(f"❌ check_fact_safety 执行错误：{type(e).__name__}: {e}")
        sys.exit(2)
