#!/usr/bin/env python3
"""口语化表达闸——扫草稿正文里的口语与文学化措辞，给出书面替换建议。

为什么单独立一个闸：售前方案报告的读者是客户决策层，口语化在这个语境里不是亲和、
是不专业。而口语痕迹的特点是**写的时候察觉不到**——首稿写完自我感觉良好，
用户一眼看出"要用书面语言来写，这里面存在很多"，全文扫出 52 处、27 类。
靠自觉不行，得靠闸。

词表不写在本脚本里，而在 `assets/contracts/口语词表.json`。改词只改那份 JSON，
不改脚本——两处各存一份必然漂移。

用法：
    python3 lib/scripts/check_colloquial.py 草稿/05_解决方案设计.md
    python3 lib/scripts/check_colloquial.py 草稿/*.md --json
    python3 lib/scripts/check_colloquial.py 草稿/0X.md --warn-only   # WARN 不影响退出码

退出码：0 = 通过；1 = 仅提示级命中；2 = 有阻断级命中或闸自身执行错误。
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _paths import HARNESS_ROOT

WORDLIST = HARNESS_ROOT / "assets" / "contracts" / "口语词表.json"

EXEMPT_LINE = "<!-- 口语豁免 -->"
EXEMPT_BEGIN = "<!-- 口语豁免:开始 -->"
EXEMPT_END = "<!-- 口语豁免:结束 -->"

SKIP_PREFIX = ("|", ">", "[IMAGE", "[IMAGE_ASSET", "[TABLE")
FENCE_RE = re.compile(r"^\s*```")


@dataclass
class Hit:
    line_no: int
    word: str
    level: str
    suggest: str
    category: str
    excerpt: str
    # 规则 ID。词表早就每条带 ID，但命中对象一直只发「命中的文字」——
    # 于是测试只能按字面断言，正则条目的字面随原句而变，断言就跟着漂。
    # 带上 ID 之后，「这一条判据有没有生效」才是可复现的问题。缺省空串，
    # 老词条（若有未登记 ID 的）不至于因此报错。
    rule_id: str = ""


def load_wordlist(path: Path = WORDLIST) -> list[dict]:
    """把分类词表摊平成一维规则表。缺文件即报错——闸不能静默失效。"""
    if not path.exists():
        raise FileNotFoundError(
            f"口语词表不存在: {path}\n"
            "这道闸依赖词表运行，缺文件不应静默通过——请恢复该文件后重跑。"
        )
    data = json.loads(path.read_text(encoding="utf-8"))
    rules: list[dict] = []
    for key, val in data.items():
        if not isinstance(val, list):
            continue  # 说明/字段说明/豁免机制/跳过规则 等非规则段
        for item in val:
            if isinstance(item, dict) and "词" in item:
                rules.append({**item, "分类": key})
    if not rules:
        raise ValueError(f"口语词表为空或格式不符: {path}")
    return rules


def _exempt_regions(lines: list[str]) -> set[int]:
    """整段豁免区的行号集合（含标记行本身）。"""
    out: set[int] = set()
    depth = 0
    for i, line in enumerate(lines):
        if EXEMPT_BEGIN in line:
            depth += 1
            out.add(i)
            continue
        if EXEMPT_END in line:
            out.add(i)
            depth = max(0, depth - 1)
            continue
        if depth:
            out.add(i)
    return out


def _fence_regions(lines: list[str]) -> set[int]:
    """代码/公式围栏内的行号集合。"""
    out: set[int] = set()
    inside = False
    for i, line in enumerate(lines):
        if FENCE_RE.match(line):
            inside = not inside
            out.add(i)
            continue
        if inside:
            out.add(i)
    return out


def _matches(line: str, rule: dict) -> list[int]:
    """返回该行内命中该规则的起始下标；已扣除前接/后接/同行白名单。

    三种防护字段（词表的 `字段说明` 段是它们的口径真源）：
      - `除非同行含`：整行含任一串即整条不判（业务正题词的场景防护）。
      - `除非后接`  ：命中处**紧接其后**是任一串即不算命中。
      - `除非前接`  ：命中处**紧接其前**是任一串即不算命中。

    两处向后兼容的收紧（C10b）：
      1. 后接/前接原先只能写单字（老实现取 `line[end:end+1]` 比对），
         现改为按串前缀/后缀比对——单字写法结果完全不变，多字写法才新生效。
      2. 两道防护过去只作用于字面条目，正则条目直接放行；现对正则条目同样生效。
         这是纯增量：本次之前没有任何正则条目带这两个字段，行为不会回退。
    中文没有词边界，「说到底线」「预算什么时间」「年产值多少」这类
    近形复合词撞上字面判据是常态，防护字段就是唯一的收窄手段——
    收紧判据，不删规则。
    """
    word = rule["词"]
    tail_ok = [c for c in (rule.get("除非后接") or "").split(",") if c]
    head_ok = [c for c in (rule.get("除非前接") or "").split(",") if c]
    row_ok = [s for s in (rule.get("除非同行含") or "").split(",") if s]
    if any(s and s in line for s in row_ok):
        return []

    def _guarded(start: int, end: int) -> bool:
        """该次命中是否被前后文白名单挡下。"""
        if tail_ok and any(line.startswith(t, end) for t in tail_ok):
            return True
        if head_ok and any(line.endswith(h, 0, start) for h in head_ok):
            return True
        return False

    # 正则条目：词表判词判不了句式。用户第五轮指出反问句与设问框架完全没被识别——
    # 「…要回答的是：…」在全稿出现 9 次，密集反例里 8 个口语表达只报出 2 个。
    # `词` 字段存**裸正则**，不带 `re:` 前缀（专利 harness 用前缀，加载时剥；
    # 两套机制并存会把 `re:` 当成正则正文的一部分，故售前只用 `正则: true` 一套）。
    if rule.get("正则"):
        return [m.start() for m in re.finditer(word, line)
                if not _guarded(m.start(), m.end())]
    hits = []
    start = 0
    while True:
        idx = line.find(word, start)
        if idx < 0:
            break
        if not _guarded(idx, idx + len(word)):
            hits.append(idx)
        start = idx + len(word)
    return hits


def scan(path: Path, rules: list[dict]) -> list[Hit]:
    lines = path.read_text(encoding="utf-8").split("\n")
    skip = _exempt_regions(lines) | _fence_regions(lines)
    out: list[Hit] = []
    for i, line in enumerate(lines):
        if i in skip:
            continue
        s = line.lstrip()
        if not s or EXEMPT_LINE in line:
            continue
        in_table = s.startswith("|")
        # 表格行过去整行跳过，于是「越大越好／越小越好」这批**来自表格方向列**的词条
        # 在它唯一的来源场景里完全打不着——机制建了却在原地失效。
        # 改为按词条的「扫表格」属性决定：缺省 false（保持既有行为），
        # 方向词标 true。
        if not in_table and s.startswith(SKIP_PREFIX):
            continue
        for rule in rules:
            if in_table and not rule.get("扫表格"):
                continue
            # 单位写法只管交付内容；预处理目录里有客户原稿与工作底稿，原文单位照录。
            if rule["分类"] == "单位写法" and path.parent.name == "预处理":
                continue
            for idx in _matches(line, rule):
                # 正则条目要显示**命中的实际文字**，不是模式本身——
                # 报错里印一串 `[^。；]{0,12}(为什么|…)` 没人看得懂改哪里。
                if rule.get("正则"):
                    m = re.compile(rule["词"]).match(line, idx)
                    shown = m.group(0) if m else line[idx:idx + 12]
                else:
                    shown = rule["词"]
                lo, hi = max(0, idx - 12), min(len(line), idx + len(shown) + 14)
                out.append(Hit(
                    line_no=i + 1, word=shown, level=rule.get("级别", "提示"),
                    suggest=rule.get("改为", ""), category=rule["分类"],
                    rule_id=rule.get("ID", ""),
                    excerpt=("…" if lo else "") + line[lo:hi].strip() + ("…" if hi < len(line) else ""),
                ))
    return out


# ── 版面语气：粗体强调密度 ──────────────────────────────────────────────────
# 词表查的是"用了什么词"，查不出"语气"。实测（2026-08-18）：用户判两章"口语化严重"，
# 而词表全绿——问题在版面。某市认可稿 36,855 字仅 4 处粗体（0.1/千字）、某省 26,887 字为 0，
# 我的稿子达 5.3~8.5/千字。中文正式报告不用粗体强调论点，每段加粗一句"金句"是演讲腔。
BOLD_WARN = 0.5      # 每千汉字，超过即提示
BOLD_BLOCK = 1.5     # 超过即阻断（认可稿实测 0.0~0.1，留足余量）


def check_bold_density(path, text):
    import re as _re
    zh = len(_re.findall(r"[一-鿿]", text))
    if zh < 400:
        return []
    n = len(_re.findall(r"\*\*[^*\n]+\*\*", text))
    d = n / (zh / 1000)
    if d <= BOLD_WARN:
        return []
    lvl = "❌" if d > BOLD_BLOCK else "⚠️"
    return [(lvl, 0, f"粗体强调密度 {d:.1f}/千字（{n} 处），"
                     f"认可稿实测 0.0~0.1/千字。中文正式报告不用粗体强调论点，"
                     f"删去后由行文本身承担轻重。")]


# 破折号同属版面语气。认可稿实测 1.4~2.4/千字，本方案一度达 5.4——
# 破折号一多，行文就从陈述变成边说边补充的口吻。只提示不阻断：认可稿自身也用，
# 界线不像粗体那样清晰，交人判断。
# 自指密度：用文档部件（本节/本章/本维度）当主语，是导览不是叙述。
# 认可稿实测 0.2/千字——它们让被讲的对象当主语：「感知层是整个体系的底层支撑」
# 「数据来源层负责多源异构数据的统一接入」；我的第三章达 1.8/千字，每节都以
# 「本维度的作用是…」开篇，用户判为"不是报告的语言，报告应该是叙述性的"。
# 注意：「本方案/本项目」不在此列——认可稿用到 1.7~2.1/千字，但它们是行动主体
# （本项目采用…、本方案不以…入账），与文档部件自指是两回事。
SELFREF_WARN = 0.5
SELFREF_BLOCK = 1.2


def check_selfref_density(path, text):
    import re as _re
    zh = len(_re.findall(r"[一-鿿]", text))
    if zh < 400:
        return []
    # 「成本节约」「资本节约」会被 `本节` 命中——2026-09-07 实测误报两处。
    # 前后各加一道否定环视：前面不能是成/资，「本节」后面不能跟约/省。
    hits = _re.findall(r"(?<![成资])本(?:节(?![约省])|章|维度|小节|表|图)", text)
    d = len(hits) / (zh / 1000)
    if d <= SELFREF_WARN:
        return []
    lvl = "❌" if d > SELFREF_BLOCK else "⚠️"
    return [(lvl, 0, f"文档部件自指密度 {d:.1f}/千字（{len(hits)} 处），认可稿实测 0.2/千字。"
                     f"小节开篇应让被讲的对象作主语（如「感知层是整个体系的底层支撑」），"
                     f"不用「本节/本维度」作主语——那是导览不是叙述。"
                     f"「本方案/本项目」作行动主体不在此列。")]


DASH_WARN = 3.0


def check_dash_density(path, text):
    import re as _re
    zh = len(_re.findall(r"[一-鿿]", text))
    if zh < 400:
        return []
    n = text.count("——")
    d = n / (zh / 1000)
    if d <= DASH_WARN:
        return []
    return [("⚠️", 0, f"破折号密度 {d:.1f}/千字（{n} 处），认可稿实测 1.4~2.4/千字。"
                      f"破折号过密会让陈述读成边说边补充的口吻，可改为独立分句或分号。")]


def main() -> int:
    ap = argparse.ArgumentParser(description="口语化表达闸")
    ap.add_argument("drafts", nargs="+", help="草稿 md 路径")
    ap.add_argument("--json", action="store_true", help="输出 JSON")
    ap.add_argument("--warn-only", action="store_true", help="提示级不影响退出码（默认即如此）")
    ap.add_argument("--strict", action="store_true", help="提示级也计入退出码")
    args = ap.parse_args()

    rules = load_wordlist()
    all_hits: dict[str, list[Hit]] = {}
    for p in args.drafts:
        path = Path(p)
        if not path.exists():
            print(f"❌ 文件不存在: {p}", file=sys.stderr)
            return 2
        hits = scan(path, rules)
        # 版面语气：粗体强调密度。与词表并行，命中同样计入阻断/提示。
        body = path.read_text(encoding="utf-8")
        # 版面语气三项只量正文草稿。预处理里的大纲、材料盘点是工作文档，
        # 加粗与「本节」在那里是正常的组织手段，量它们等于拿报告的尺子量笔记。
        tone = []
        if "草稿" in path.parts:
            tone = (check_bold_density(path, body) + check_dash_density(path, body)
                    + check_selfref_density(path, body))
        for lvl, ln, msg in tone:
            hits.append(Hit(line_no=ln, level=("阻断" if lvl == "❌" else "提示"),
                            word=("粗体强调密度" if "粗体" in msg else
                                  "破折号密度" if "破折号" in msg else "文档部件自指密度"),
                            category="版面语气",
                            excerpt=msg, suggest="删去粗体，由行文本身承担轻重"))
        if hits:
            all_hits[p] = hits

    n_block = sum(1 for hs in all_hits.values() for h in hs if h.level == "阻断")
    n_warn = sum(1 for hs in all_hits.values() for h in hs if h.level != "阻断")

    if args.json:
        print(json.dumps({
            "阻断": n_block, "提示": n_warn,
            "明细": {f: [h.__dict__ for h in hs] for f, hs in all_hits.items()},
        }, ensure_ascii=False, indent=2))
    elif not all_hits:
        print(f"✅ 口语化闸通过：{len(args.drafts)} 个文件，未发现口语或文学化措辞。")
    else:
        for f, hits in all_hits.items():
            print(f"\n📄 {f}")
            for h in sorted(hits, key=lambda x: (x.level != "阻断", x.line_no)):
                mark = "❌" if h.level == "阻断" else "⚠️"
                print(f"  {mark} 第{h.line_no}行 「{h.word}」（{h.category}）")
                print(f"      {h.excerpt}")
                if h.suggest:
                    print(f"      ↳ 改为：{h.suggest}")
        print(f"\n合计：阻断 {n_block} 处，提示 {n_warn} 处。")
        if n_block:
            print("阻断级须改后再出件。确属用户指定句式或引用原文时，"
                  f"在该行加 {EXEMPT_LINE} 并注明理由。")

    # 闸协议（assets/contracts/闸协议.md）：0 通过 / 1 提示 / 2 阻断或执行错误。
    # 旧实现阻断也只返 1，钩子"透传"后阻断会被聚合器当成 WARN 放行——
    # 这正是"标 strict 的闸在总验收里不阻断"那条链的一环。
    if n_block:
        return 2
    if n_warn:
        return 1
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:                       # noqa: BLE001
        # 闸协议（assets/contracts/闸协议.md）：未捕获异常必须归一为 2。
        # Python 未捕获异常本身返 1，会被聚合器读成"提示"——配置损坏、文件读不动
        # 这类执行错误于是静默降级成 WARN，闸看着绿其实根本没跑完。
        print(f"❌ {Path(__file__).stem} 执行错误：{type(e).__name__}: {e}")
        sys.exit(2)
