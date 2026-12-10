"""测算建议项：读 config/测算建议项/*.json，给 AI 看的目录与展开，按选择拼项目测算模型。

建议项沿用引擎预设格式，参数不带业务取值（只有单位换算常量有值）。拼出的模型自带全部
条目，挂一个空预设——引擎是“预设打底、项目值覆盖”，挂原预设会把示例值带回来。
"""

from __future__ import annotations

import ast
import json
import re
from collections.abc import Collection, Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

from presales.domain import calc_rules
from presales.domain.scenario import MODEL_DEFAULTS
from presales.settings import PROJECT_ROOT

CATALOG_DIR = PROJECT_ROOT / "config/测算建议项"
EMPTY_PRESET = "项目自建测算"
PHASE = "一期"
_ENGINE_KEYS = (
    "id",
    "名称",
    "大类",
    "分层",
    "expr",
    "折减因子",
    "资源基底ID",
    "收益事件ID",
    "分配系数参数",
    "资本性",
    "capex总额",
    "折旧年限参数",
    "随收益缩放",
)


def load(folder: Path = CATALOG_DIR) -> list[dict[str, Any]]:
    """全部建议项文件（通用在前）。"""
    files = sorted(folder.glob("*.json"), key=lambda f: (f.stem != "通用", f.stem))
    return [json.loads(f.read_text()) for f in files]


def entries(catalogs: Sequence[Mapping[str, Any]]) -> dict[str, dict[str, Any]]:
    """测算项 id → {"目录", "类"（收益/成本）, 条目}。"""
    out = {}
    for catalog in catalogs:
        for kind, key in (("收益", "收益品种"), ("成本", "成本项")):
            for row in catalog[key]:
                out[row["id"]] = {"目录": catalog["名称"], "类": kind, "条目": row}
    return out


def summary(catalogs: Sequence[Mapping[str, Any]]) -> str:
    """给大纲代理看的目录：只有名称、一句话、适用场景（选中的才展开公式和参数）。"""
    lines = []
    for catalog in catalogs:
        note = "（未经业务审）" if catalog.get("未经业务审") else ""
        lines.append(f"【{catalog['名称']}】{note}")
        for kind, key in (("收益", "收益品种"), ("成本", "成本项")):
            for row in catalog[key]:
                mutex = f"；与 {'、'.join(row['互斥'])} 互斥" if row.get("互斥") else ""
                lines.append(
                    f"- {row['id']}（{kind}）{row['名称']}：{row['一句话']}"
                    f"（适用：{row['适用场景']}{mutex}）"
                )
    return "\n".join(lines)


_COUNTS = re.compile(r"(?<![\u4e00-\u9fff])[套个只块组点支](?![\u4e00-\u9fff])")


def count_unit(unit: Any) -> str:
    """计数量词统一成“台”：台、套、个、只……都是件数，单位运算里要能相乘相加。"""
    return _COUNTS.sub("台", str(unit or ""))


def expr_names(expr: str) -> set[str]:
    """公式里用到的名字（参数或派生量），不含函数名。"""
    tree = ast.parse(expr, mode="eval")
    calls = {
        n.func.id
        for n in ast.walk(tree)
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
    }
    return {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)} - calls


def _pools(catalogs: Sequence[Mapping[str, Any]]) -> tuple[dict, dict]:
    params = {p["参数ID"]: p for c in catalogs for p in c["参数"]}
    derived = {d["id"]: d for c in catalogs for d in c["派生量"]}
    return params, derived


def requirements(
    catalogs: Sequence[Mapping[str, Any]], ids: Iterable[str]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """选中的测算项要用到的参数和派生量（顺着派生量展开到底），按首次出现排序。"""
    params, derived = _pools(catalogs)
    found = entries(catalogs)
    need_params: dict[str, dict[str, Any]] = {}
    need_derived: dict[str, dict[str, Any]] = {}

    def walk(expr: str) -> None:
        for name in sorted(expr_names(expr)):
            if name in derived and name not in need_derived:
                need_derived[name] = derived[name]
                walk(derived[name]["expr"])
            elif name in params:
                need_params.setdefault(name, params[name])

    for item_id in ids:
        row = found[item_id]["条目"]
        walk(row["expr"])
        for ref in (row.get("capex总额"), row.get("折旧年限参数"), row.get("分配系数参数")):
            if ref:
                walk(ref)
    # 派生量按依赖顺序（先被依赖的在前），引擎按顺序求值
    ordered = [d for d in derived.values() if d["id"] in need_derived]
    return list(need_params.values()), ordered


def detail(catalogs: Sequence[Mapping[str, Any]], ids: Sequence[str]) -> str:
    """给取参代理看的展开：选中项的公式，以及要取的参数（含来源层、取数方法、参考口径）。"""
    found = entries(catalogs)
    params, derived = requirements(catalogs, ids)
    lines = ["选中的测算项（公式里的名字是参数或派生量）："]
    for item_id in ids:
        row = found[item_id]["条目"]
        lines.append(f"- {item_id} {row['名称']}（{found[item_id]['类']}）= {row['expr']}")
    if derived:
        lines.append("\n派生量（程序算，不用取）：")
        lines += [f"- {d['id']}（{d.get('标签') or d['id']}）= {d['expr']}" for d in derived]
    lines.append("\n要取的参数：")
    for p in params:
        if p.get("取值") is not None:
            continue
        hint = f"；参考口径：{p['参考']}" if p.get("参考") else ""
        lines.append(
            f"- {p['参数ID']} {p['标签']}（{p['单位']}，{p['来源层']}）：{p['取数方法']}{hint}"
        )
    return "\n".join(lines)


def build_model(  # noqa: PLR0913
    catalogs: Sequence[Mapping[str, Any]],
    ids: Sequence[str],
    values: Mapping[str, Mapping[str, Any]],
    added: Sequence[Mapping[str, Any]] = (),
    *,
    ramp: Sequence[float] = (1.0,),
    years: int = MODEL_DEFAULTS["测算期"],
    rate: float = MODEL_DEFAULTS["折现率"] / 100,
) -> dict[str, Any]:
    """按选中的测算项拼项目测算模型（挂空预设，条目全在模型里）。

    Args:
        catalogs: 建议项目录。
        ids: 启用的建议项 id。
        values: 收下的参数取值：参数ID → {"取值", "出处"}；没收下的参数取值留空（引擎列为待补）。
        added: AI 新增项（已过底线 1 的公式检查）：{"id","名称","类","expr","参数":[...]}。
        ramp: 收益爬坡（逐年达产比例）。
        years: 测算期（年）。
        rate: 折现率（小数）。
    """
    found = entries(catalogs)
    params, derived = requirements(catalogs, ids)
    params = params + [p for item in added for p in item.get("参数", [])]
    layers = {d["id"]: d for c in catalogs for d in c["分层定义"]}
    model: dict[str, Any] = {
        "预设引用": EMPTY_PRESET,
        "测算期": years,
        "折现率": rate,
        "分层定义": list(layers.values()),
        "期次": [
            {"id": PHASE, "投资发生年": 1, "capex占比": 1, "收益起始年": 1, "收益爬坡": list(ramp)}
        ],
        "参数": [
            {
                "参数ID": p["参数ID"],
                "标签": p.get("标签") or p["参数ID"],
                "单位": count_unit(p.get("单位", "")),
                "来源层": p.get("来源层", "L3"),
                "取值": (values.get(p["参数ID"]) or {}).get("取值"),
                "取值依据": (values.get(p["参数ID"]) or {}).get("出处", "待补"),
                **({"是否折减因子": True} if p.get("是否折减因子") else {}),
            }
            for p in {p["参数ID"]: p for p in params}.values()
        ],
        "派生量": [{k: d[k] for k in ("id", "expr", "单位", "标签") if k in d} for d in derived],
        "收益品种": [],
        "成本项": [],
        "口径不重叠": [],
    }
    for item_id in ids:
        kind, row = found[item_id]["类"], found[item_id]["条目"]
        clean = {k: row[k] for k in _ENGINE_KEYS if k in row}
        if clean.get("资本性"):
            clean["归属期次"] = PHASE
        model["收益品种" if kind == "收益" else "成本项"].append(clean)
    for item in added:
        row = {"id": item["id"], "名称": item["名称"], "expr": item["expr"]}
        if item["类"] == "收益":
            model["收益品种"].append({**row, "分层": "项目增量收益"})
        elif item["类"] == "投资":
            # 一次性投资：总额（元）记成派生量，按折旧年限年化成年成本，现金流里第 1 年支付
            total, life = total_id(item["id"]), item["折旧年限参数"]
            model["派生量"].append({"id": total, "expr": item["expr"], "标签": item["名称"]})
            model["成本项"].append({
                **row, "expr": f"{total} / {life}", "分层": "年化成本", "资本性": True,
                "capex总额": total, "折旧年限参数": life, "归属期次": PHASE,
            })  # fmt: skip
        else:
            model["成本项"].append({**row, "分层": "年化成本", "资本性": False})
    return model


def total_id(item_id: str) -> str:
    """AI 新增一次性投资的总额派生量 id。"""
    return f"{item_id}_total"


ADDED_KINDS = ("收益", "成本", "投资")
"""AI 新增项的性质：年度收益、年度成本（结果 元/年），一次性投资（结果 元，按年限年化）。"""
DEFAULT_PLAN = (
    {"项": "load_shift", "判断": "启用", "理由": "AI 大纲未通过校验，沿用通用移峰口径"},
    {"项": "system_capex_annual", "判断": "启用", "理由": "移峰收益对应的系统建设投资"},
    {"项": "system_opex", "判断": "启用", "理由": "移峰收益对应的固定运营费用"},
)
"""AI 大纲两次不合格、回落到四章模板时的测算项规划（原四章模板的移峰口径）。"""
MAX_RAMP_YEARS = 5


def exclusions(catalogs: Sequence[Mapping[str, Any]]) -> dict[str, list[str]]:
    """建议项 id → 与它互斥的项（双向）。"""
    out: dict[str, set[str]] = {i: set() for i in entries(catalogs)}
    for item_id, found in entries(catalogs).items():
        for other in found["条目"].get("互斥") or ():
            out[item_id].add(other)
            out.setdefault(other, set()).add(item_id)
    return {k: sorted(v) for k, v in out.items()}


def _added_item(
    index: int, item: Any, known: set[str], reserved: Collection[str] = ()
) -> tuple[dict[str, Any] | None, str]:
    """AI 新增项的公式检查（底线 1 的一半）：公式能解析、没有裸数字、只用声明过的参数。"""
    if not isinstance(item, Mapping):
        return None, "格式不对"
    expr = calc_rules.normal_expr(str(item.get("expr") or ""))
    declared = [p for p in item.get("参数") or [] if isinstance(p, Mapping) and p.get("参数ID")]
    try:
        names = expr_names(expr)
    except SyntaxError:
        return None, "公式写不通"
    bare = calc_rules.bare_numbers(expr)
    if bare:
        return None, f"公式里直接写了数字 {bare[0]:g}，规模和单价要写成参数并给出处"
    ids = {str(p["参数ID"]) for p in declared}
    clash = sorted(ids & set(reserved))
    if clash:
        return None, f"参数 {'、'.join(clash)} 和建议项的派生量重名，会顶替那个量；要另起名字"
    unknown = sorted(names - ids - known)
    if not names or unknown:
        return None, "公式用了没有声明的参数 " + "、".join(unknown)
    params = [
        {
            "参数ID": str(p["参数ID"]),
            "标签": str(p.get("标签") or p["参数ID"]),
            "单位": str(p.get("单位") or ""),
            "来源层": p.get("来源层") if p.get("来源层") in ("L1", "L2", "L3") else "L3",
        }
        for p in declared
        if str(p["参数ID"]) not in known
    ]
    expr, calendar = _calendar(expr, params)
    params += calendar
    kind = str(item.get("类") or "收益")
    if kind not in ADDED_KINDS:
        return None, f"类别要是 {'、'.join(ADDED_KINDS)} 之一"
    name = str(item.get("名称") or f"新增项{index}")
    clean = {"id": f"ai_{index}", "名称": name, "类": kind, "expr": expr, "参数": params}
    if kind == "投资":
        life = str(item.get("折旧年限参数") or "")
        if life not in ids | known:
            return None, "一次性投资要给折旧年限参数（参数ID，单位 年）"
        clean["折旧年限参数"] = life
        clean["expr"] = _undo_annualize(expr, life)
    return clean, ""


_PERIODS = (  # (公式里的常数, 参数单位的分母, 换算参数)
    (12, ("月",), {"参数ID": "months_per_year", "标签": "每年月数", "单位": "月/年"}),
    (365, ("日", "天"), {"参数ID": "days_per_year", "标签": "每年天数", "单位": "日/年"}),
)


def _calendar(expr: str, params: Sequence[Mapping[str, Any]]) -> tuple[str, list[dict[str, Any]]]:
    """按月、按日的金额乘 12、365 折成年：给这个常数配上“月/年”“日/年”单位。

    数值不变，只补单位，引擎才算得出“元/年”；公式里没有按月、按日计的参数时不动。
    """
    tree = ast.parse(expr, mode="eval")
    units = [str(p.get("单位") or "") for p in params]
    extra: list[dict[str, Any]] = []
    for number, denominators, param in _PERIODS:
        unit = next((u for u in units for d in denominators if u.endswith("/" + d)), None)
        hits = [n for n in ast.walk(tree) if isinstance(n, ast.Constant) and n.value == number]
        if unit is None or not hits:
            continue
        name = param["参数ID"]
        per = unit.rsplit("/", 1)[1]
        tree = _Swap(number, name).visit(tree)
        extra.append({**param, "单位": f"{per}/年", "来源层": "L1", "取值": number})
    return (ast.unparse(tree) if extra else expr), extra


class _Swap(ast.NodeTransformer):
    def __init__(self, number: float, name: str) -> None:
        self.number, self.name = number, name

    def visit_Constant(self, node: ast.Constant) -> ast.AST:  # noqa: N802 - ast 规定的方法名
        return ast.Name(self.name, ast.Load()) if node.value == self.number else node


def _undo_annualize(expr: str, life: str) -> str:
    """投资项写成“总额 / 折旧年限”时去掉这层除法：投资按一次性总额记，年化由引擎按折旧年限做。"""
    tree = ast.parse(expr, mode="eval").body
    if (
        isinstance(tree, ast.BinOp)
        and isinstance(tree.op, ast.Div)
        and isinstance(tree.right, ast.Name)
        and tree.right.id == life
    ):
        return ast.unparse(tree.left)
    return expr


def _side(kind: str) -> str:
    return "收益" if kind == "收益" else "成本"  # 投资年化后计入成本


def _repeats(
    catalogs: Sequence[Mapping[str, Any]],
    ids: Sequence[str],
    added: list[dict[str, Any]],
    taken: Mapping[str, Mapping[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """同一个客户规模量在同类项（收益、或成本含投资）里只计一次。

    “同一个”按两种口径认：参数 ID 相同；或换了参数 ID，但单位、取值相同且引的是资料里同一句话
    （例：建议项用 system_capex=115 万元，AI 新增投资另起 capex_total=115 万元，两者都引
    “系统总投资 115 万元”，是同一笔钱）。金额相同但出处不同的（运维费、通信费各 9.6 万元）是两笔钱。
    例：建议项“系统建设投资年化”已经用了 system_capex，AI 再新增一个 expr=system_capex 的
    投资项，就是把同一笔投资算两遍。建议项先占，新增项按顺序后占，撞上的不计入并写明原因。
    """
    pool, _ = _pools(catalogs)
    found = entries(catalogs)
    by_id: dict[str, dict[str, str]] = {"收益": {}, "成本": {}}
    by_value: dict[str, list[tuple[str, float, list[str], str]]] = {"收益": [], "成本": []}

    def quotes(pid: str) -> list[str]:
        origin = str((taken.get(pid) or {}).get("出处") or "")
        return [q for q in (calc_rules.plain(t) for t in calc_rules.quote_texts(origin)) if q]

    def same_money(side: str, pid: str, unit: str, value: float) -> str | None:
        mine = quotes(pid)
        for u, v, theirs, owner in by_value[side]:
            if (u, v) == (unit, value) and any(a in b or b in a for a in mine for b in theirs):
                return owner
        return None

    def claim(side: str, pid: str, unit: str, owner: str) -> None:
        by_id[side].setdefault(pid, owner)
        value = (taken.get(pid) or {}).get("取值")
        if isinstance(value, int | float) and not isinstance(value, bool) and value:
            by_value[side].append((unit, float(value), quotes(pid), owner))

    for item_id in ids:
        for param in requirements(catalogs, [item_id])[0]:
            if param.get("来源层") == "L3":
                claim(found[item_id]["类"], param["参数ID"], str(param.get("单位") or ""),
                      found[item_id]["条目"]["名称"])  # fmt: skip
    kept, dropped = [], []
    for item in added:
        own = {p["参数ID"]: p for p in item["参数"]}
        meta = {k: v for k, v in pool.items()} | own
        scale = sorted(
            n for n in expr_names(item["expr"]) if (meta.get(n) or {}).get("来源层") == "L3"
        )
        side = _side(item["类"])
        hit = ""
        for name in scale:
            value = (taken.get(name) or {}).get("取值")
            unit = str((meta.get(name) or {}).get("单位") or "")
            owner = by_id[side].get(name)
            if owner is None and isinstance(value, int | float) and not isinstance(value, bool):
                owner = same_money(side, name, unit, float(value))
            if owner:
                hit = f"和“{owner}”用的是同一个客户规模量（{name}）"
                break
        if hit:
            dropped.append({"id": item["id"], "名称": item["名称"], "类": item["类"], "重复": True,
                            "原因": hit + "，同类项里再算一遍就是重复计算"})  # fmt: skip
            continue
        for name in scale:
            claim(side, name, str((meta.get(name) or {}).get("单位") or ""), item["名称"])
        kept.append(item)
    return kept, dropped


def _ramp(value: Any) -> tuple[float, ...] | None:
    """收益爬坡：逐年达产比例，0–1 之间、不下降、最后到 1，至多 5 年。不合格返回 None。"""
    if not isinstance(value, list) or not 0 < len(value) <= MAX_RAMP_YEARS:
        return None
    if not all(isinstance(x, int | float) and not isinstance(x, bool) for x in value):
        return None
    ramp = tuple(float(x) for x in value)
    ordered = all(a <= b for a, b in zip(ramp, ramp[1:], strict=False))
    return ramp if ordered and ramp[0] > 0 and ramp[-1] == 1 else None


def _setting(answer: Mapping[str, Any], key: str, source: str) -> dict[str, Any] | None:
    """客户资料写明的测算期（年）或折现率（%）：要有原文，取值在合理范围内；否则用默认。"""
    raw = answer.get(key)
    if not isinstance(raw, Mapping):
        return None
    value, origin = raw.get("取值"), str(raw.get("出处") or "")
    if not isinstance(value, int | float) or isinstance(value, bool):
        return None
    quotes = calc_rules.quote_texts(origin)

    def supported(number: float) -> bool:
        return any(calc_rules.quote_supports(number, q, source) for q in quotes)

    if key == "测算期" and value != int(value):
        return None  # 测算期按整年算：“1.5 年”多半是建设期，不截成 1 年，用默认
    if key == "折现率" and 0 < value < 1 and not calc_rules.written(value, quotes):
        value = value * 100  # 原文写“8%”、AI 填 0.08 时才换算；原文就是“0.5%”的照原样
    low, high = (1, 30) if key == "测算期" else (0.1, 30)
    if not low <= value <= high or not supported(value):
        return None
    return {"取值": int(value) if key == "测算期" else float(value), "出处": origin}


def assemble(
    catalogs: Sequence[Mapping[str, Any]],
    rows: Sequence[Mapping[str, Any]],
    answer: Mapping[str, Any],
    source: str,
    reference: str = "",
) -> tuple[dict[str, Any], dict[str, Any]]:
    """按大纲的测算项规划和取参回答拼模型，同时过底线 1（客户规模要有本客户原文）。

    Args:
        catalogs: 建议项目录。
        rows: 大纲里的测算项规划。
        answer: 取参代理的回答：{"参数": {参数ID: {"取值", "出处"}}, "新增项": [...],
            "收益爬坡": [...], "爬坡依据": "...", "测算期"/"折现率": {"取值", "出处"}（可无）}。
        source: 本客户资料原文（核对 L3 引用）。
        reference: 联网检索到的公开参考清单（可无；只能作单价、系数，不能当客户规模）。

    Returns:
        (测算模型, 记录)。记录：启用的建议项、新增项、未计入的项及原因、参数取值与出处、
        待补参数、收益爬坡、测算期与折现率。
    """
    ids = [r["项"] for r in rows if r["判断"] == "启用" and not r.get("新增")]
    params, _ = requirements(catalogs, ids)
    pool, derived = _pools(catalogs)
    known = {p["参数ID"] for p in params}
    reserved = set(derived)  # 派生量算不出时引擎会读同名参数：新增项不能拿来重名
    added, dropped = [], []
    for i, item in enumerate(answer.get("新增项") or [], 1):
        clean, reason = _added_item(i, item, known, reserved)
        if clean is None:
            name = item.get("名称") if isinstance(item, Mapping) else None
            kind = item.get("类") if isinstance(item, Mapping) else None
            dropped.append({"id": f"ai_{i}", "名称": str(name or f"新增项{i}"),
                            "类": str(kind or "收益"), "原因": reason})  # fmt: skip
        else:
            added.append(clean)
    # 大纲计划了的新增成本/投资，取参没给出公式：这笔钱不能当作不存在（否则净收益虚高）
    given = [calc_rules.plain(str(i.get("名称") or "")) for i in answer.get("新增项") or []
             if isinstance(i, Mapping)]  # fmt: skip
    for row in rows:
        name = calc_rules.plain(str(row["项"]))
        if not (row["判断"] == "启用" and row.get("新增") and row.get("类") in ("成本", "投资")):
            continue
        if not any(name and g and (name in g or g in name) for g in given):
            dropped.append({"id": str(row["项"]), "名称": str(row["项"]), "类": str(row["类"]),
                            "原因": "资料里没有找到这一项的金额依据"})  # fmt: skip
    values = {str(k): v for k, v in (answer.get("参数") or {}).items() if isinstance(v, Mapping)}
    for item in answer.get("新增项") or []:
        for p in item.get("参数") or [] if isinstance(item, Mapping) else []:
            if isinstance(p, Mapping) and p.get("参数ID"):
                values.setdefault(
                    str(p["参数ID"]), {k: p.get(k) for k in ("取值", "出处", "原文", "推导")}
                )
    wanted = params + [p for item in added for p in item["参数"]]
    taken, missing = calc_rules.check_scale(wanted, values, source, reference)
    added, repeated = _repeats(catalogs, ids, added, taken)  # 不进“未计入”：读者看不到重复项
    wanted = params + [p for item in added for p in item["参数"]]
    used = {p["参数ID"] for p in wanted}
    missing = [m for m in missing if m["参数ID"] in used]
    ramp = _ramp(answer.get("收益爬坡"))
    years, rate = _setting(answer, "测算期", source), _setting(answer, "折现率", source)
    model = build_model(
        catalogs, ids, taken, added, ramp=ramp or (1.0,),
        years=years["取值"] if years else MODEL_DEFAULTS["测算期"],
        rate=(rate["取值"] if rate else MODEL_DEFAULTS["折现率"]) / 100,
    )  # fmt: skip
    record = {
        "建议项": ids,
        "新增项": [{**a, "参数": [p["参数ID"] for p in a["参数"]]} for a in added],
        "未计入": dropped,
        "参数": [
            {
                "参数ID": p["参数ID"],
                "标签": p.get("标签") or p["参数ID"],
                "单位": p.get("单位", ""),
                "来源层": p.get("来源层", "L3"),
                **taken[p["参数ID"]],
            }
            for p in {p["参数ID"]: p for p in wanted}.values()
            if p["参数ID"] in taken
        ],
        "待补": missing,
        "重复剔除": repeated,
        "收益爬坡": list(ramp or (1.0,)),
        "爬坡依据": str(answer.get("爬坡依据") or "").strip()
        if ramp
        else "未给出合格的爬坡，按投运当年即达产计",
        "测算期": years or {"取值": MODEL_DEFAULTS["测算期"], "出处": "默认口径"},
        "折现率": rate or {"取值": MODEL_DEFAULTS["折现率"], "出处": "默认口径"},
    }
    return model, record
