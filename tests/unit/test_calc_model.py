"""测算项规划建模：三条底线、缺参跳项、成本不齐不出净收益、披露档与测算图。"""

import pytest

from presales.domain import calc_rules
from presales.scenario import calc_catalog, calc_model
from presales.settings import PROJECT_ROOT

SOURCE = (
    "园区屋顶可装光伏 800 kW，自发自用比例约 70%。储能规模待定。"
    "平台接入与运维年费 18 万元。稳定年可迁移电量为 62 万 kWh，系统总投资 115 万元，"
    "固定年运营费 9.6 万元。"
)


@pytest.fixture
def work(tmp_path):
    """只铺测算引擎的工作区。"""
    (tmp_path / "lib").symlink_to(PROJECT_ROOT / "vendor/harness/lib")
    return tmp_path


def _on(*ids):
    return tuple({"项": i, "判断": "启用", "理由": "测试"} for i in ids)


def _quote(value, text):
    return {"取值": value, "出处": text}


def _assume(value):
    return {"取值": value, "出处": "假设：行业常见口径"}


VPP = _on(
    "pv_self_use", "storage_arbitrage", "pv_capex_annual", "storage_capex_annual", "fixed_opex"
)
PV_VALUES = {
    "pv_installed_kw": _quote(800, "园区屋顶可装光伏 800 kW"),
    "pv_self_use_ratio": _quote(0.7, "自发自用比例约 70%"),
    "pv_annual_generation_hours": _assume(1100),
    "pv_system_efficiency": _assume(0.8),
    "pv_self_use_tariff": _assume(0.75),
    "pv_capex_yuan_per_w": _assume(3.2),
    "pv_lifetime_years": _assume(25),
    "storage_capacity_kwh": {"取值": None, "出处": ""},
    "storage_annual_operating_days": _assume(330),
    "storage_daily_cycles": _assume(1),
    "peak_valley_spread": _assume(0.7),
    "storage_arbitrage_capture_rate": _assume(0.9),
    "storage_round_trip_efficiency": _assume(0.88),
    "storage_usable_capacity_ratio": _assume(0.9),
    "storage_capex_yuan_per_kwh": _assume(1200),
    "storage_lifetime_years": _assume(10),
}


def _build(work, rows, values, tier="中版", added=()):
    answer = {"参数": values, "新增项": list(added), "收益爬坡": [0.5, 0.85, 1], "爬坡依据": "试点"}
    return calc_model.build(work, tier, {"rows": rows, "answer": answer, "source": SOURCE})


def test_vpp_missing_storage_scale_skips_only_storage_and_missing_opex_blocks_net(work):
    """必过例子 ②：缺储能规模只跳过储能两项；缺必要成本（固定运维）就不出净收益。"""
    _, record = _build(work, VPP, PV_VALUES)
    counted = {r["id"] for r in record["计入"]}
    assert counted == {"pv_self_use", "pv_capex_annual"}
    skipped = {r["id"]: r["原因"] for r in record["未计入"]}
    assert set(skipped) == {"storage_arbitrage", "storage_capex_annual", "fixed_opex"}
    assert "储能" in skipped["storage_arbitrage"] and "缺参数" in skipped["storage_arbitrage"]
    assert record["完整"] is False and record["图"] == ["31"]  # 只画构成，不画回收


def test_complete_costs_unlock_cash_flow_and_tier_decides_charts(work):
    values = {**PV_VALUES, "annual_fixed_opex_yuan": _quote(180000, "平台接入与运维年费 18 万元")}
    rows = _on("pv_self_use", "pv_capex_annual", "fixed_opex")
    model, record = _build(work, rows, values, tier="详版")
    assert record["完整"] is True and record["图"] == ["31", "32", "41"]
    assert len({r["变量"] for r in record["敏感性"]}) == 2
    assert model["预设引用"] == calc_catalog.EMPTY_PRESET
    _, brief = _build(work, rows, values, tier="简版")
    assert brief["披露"] == "简版" and brief["图"] == record["图"], "图数跟数据走，不按档位定死"


def test_scale_without_customer_quote_is_left_blank(work):
    values = {**PV_VALUES, "pv_installed_kw": _quote(5000, "园区屋顶可装光伏 5000 kW")}
    _, record = _build(work, _on("pv_self_use"), values)
    assert [r["参数ID"] for r in record["待补"]] == ["pv_installed_kw"]
    assert record["计入"] == [] and record["图"] == []


def test_added_items_need_parameters_and_yuan_per_year(work):
    bare = {"名称": "余热回收", "类": "收益", "expr": "steam_t * 180",
            "参数": [{"参数ID": "steam_t", "标签": "蒸汽量", "单位": "t/年", "来源层": "L3",
                      "取值": 6000, "出处": "x"}]}  # fmt: skip
    wrong_unit = {"名称": "节电量", "类": "收益", "expr": "saved_kwh",
                  "参数": [{"参数ID": "saved_kwh", "标签": "节电量", "单位": "kWh/年",
                            "来源层": "L2", "取值": 1000, "出处": "假设：估算"}]}  # fmt: skip
    rows = _on("load_shift")
    values = {
        "shift_kwh": _quote(620000, "稳定年可迁移电量为 62 万 kWh"),
        "shift_spread": _assume(0.7),
    }
    _, record = _build(work, rows, values, added=[bare, wrong_unit])
    reasons = {r["名称"]: r["原因"] for r in record["未计入"]}
    assert "直接写了数字 180" in reasons["余热回收"]
    assert "元/年" in reasons["节电量"]
    assert [r["id"] for r in record["计入"]] == ["load_shift"]


def test_hospital_without_revenue_item_draws_no_revenue_chart(work):
    """必过例子 ① 的测算部分：医院不启用移峰收益，测算里没有收益项、也没有收益图。"""
    values = {
        "system_capex": _quote(1150000, "系统总投资 115 万元"),
        "system_lifetime_years": _assume(10),
    }
    _, record = _build(work, _on("system_capex_annual"), values)
    assert not any(r["类"] == "收益" for r in record["计入"])
    assert record["图"] == [] and record["完整"] is False


def test_bottom_line_helpers():
    assert calc_rules.bare_numbers("a * 365 / 1000 + b * 0.35") == [0.35]
    assert calc_rules.quote_supports(620000, "可迁移电量为 62 万 kWh", SOURCE)
    assert not calc_rules.quote_supports(620000, "可迁移电量为 62 万 kWh", "别的客户")
    payload = {"收益": [{"id": "a", "名称": "甲", "单位": "kWh/年"}], "成本": []}
    assert calc_rules.check_items(payload)[0]["id"] == "a"


def test_scale_can_be_summed_converted_or_derived_from_quotes():
    """有依据的汇总、换算、推导都算有原文依据；推导里混进原文没有的数就不算。"""
    params = [{"参数ID": "pv_kwh", "标签": "光伏年发电量", "来源层": "L3"}]
    quotes = ["园区屋顶可装光伏 800 kW"]
    good = {"pv_kwh": {"取值": 880000, "原文": quotes, "推导": "800 × 1100"}}
    taken, _ = calc_rules.check_scale(params, good, SOURCE)
    assert "pv_kwh" not in taken, "1100 不在原文里"
    source = SOURCE + "当地年等效利用小时数 1100 h。"
    both = {"pv_kwh": {"取值": 880000, "原文": [*quotes, "年等效利用小时数 1100 h"],
                       "推导": "800 × 1100"}}  # fmt: skip
    taken, missing = calc_rules.check_scale(params, both, source)
    assert taken["pv_kwh"]["取值"] == 880000 and not missing
    assert "推导" in taken["pv_kwh"]["出处"]
    total = {"pv_kwh": {"取值": 1_150_000 + 96_000, "原文": ["系统总投资 115 万元",
             "固定年运营费 9.6 万元"], "推导": "1150000 + 96000"}}  # fmt: skip
    assert "pv_kwh" in calc_rules.check_scale(params, total, SOURCE)[0]


def test_one_off_investment_item_is_annualised_and_checked_in_yuan(work):
    """AI 自己新增一次性投资：总额单位是元才计入，按折旧年限年化，计入总投资。"""
    meters = {"名称": "电表改造", "类": "投资", "expr": "meter_count * meter_price",
              "折旧年限参数": "meter_life",
              "参数": [{"参数ID": "meter_count", "标签": "电表数", "单位": "个", "来源层": "L2",
                        "取值": 200, "出处": "假设：每台主要设备一块"},
                       {"参数ID": "meter_price", "标签": "电表单价", "单位": "元/个",
                        "来源层": "L1", "取值": 1500, "出处": "假设：市场常见价"},
                       {"参数ID": "meter_life", "标签": "电表寿命", "单位": "年", "来源层": "L2",
                        "取值": 10, "出处": "假设：常见寿命"}]}  # fmt: skip
    wrong = {**meters, "名称": "按电量投资", "expr": "meter_count * meter_life"}
    no_life = {key: v for key, v in meters.items() if key != "折旧年限参数"}
    values = {
        "shift_kwh": _quote(620000, "稳定年可迁移电量为 62 万 kWh"),
        "shift_spread": _assume(0.7),
    }
    model, record = _build(work, _on("load_shift"), values, added=[meters, wrong, no_life])
    counted = {r["名称"]: r for r in record["计入"]}
    assert counted["电表改造"]["金额"] == 30000 and counted["电表改造"]["类"] == "成本"
    reasons = {r["名称"]: r["原因"] for r in record["未计入"]}
    assert "应为元" in reasons["按电量投资"]
    assert "折旧年限" in next(r for n, r in reasons.items() if n not in ("按电量投资",))
    assert any(row.get("资本性") for row in model["成本项"])


def test_wrapped_quote_and_equation_style_derivation_are_accepted():
    """真实回复的写法：出处写成 原文：“……”，推导写成 62 × 10000 = 620000。"""
    params = [{"参数ID": "shift_kwh", "标签": "年可迁移电量", "来源层": "L3"},
              {"参数ID": "system_capex", "标签": "系统建设投资", "来源层": "L3"}]  # fmt: skip
    line = "原文：“稳定年可迁移电量为 62 万 kWh，系统总投资 115 万元，”"
    answers = {
        "shift_kwh": {"取值": 620000, "出处": line, "推导": "62 × 10000 = 620000"},
        "system_capex": {"取值": 1150000, "出处": line},
    }
    taken, missing = calc_rules.check_scale(params, answers, SOURCE)
    assert not missing and taken["shift_kwh"]["取值"] == 620000
    fake = {"shift_kwh": {"取值": 6200000, "出处": line, "推导": "62 × 100000 = 6200000"}}
    assert calc_rules.check_scale(params[:1], fake, SOURCE)[1], "100000 不在原文也非常量"


def test_added_item_reusing_a_counted_scale_is_a_repeat(work):
    """真实运行里 AI 新增了 expr=system_capex 的投资项：同一笔投资会被算两遍，不能计入。"""
    again = {"名称": "财务评价指标", "类": "投资", "expr": "system_capex",
             "折旧年限参数": "system_lifetime_years",
             "参数": [{"参数ID": "system_capex", "标签": "系统建设投资", "单位": "元",
                       "来源层": "L3", "取值": 1150000, "出处": "x"}]}  # fmt: skip
    values = {
        "system_capex": _quote(1150000, "系统总投资 115 万元"),
        "system_lifetime_years": _assume(10),
    }
    model, record = _build(work, _on("system_capex_annual"), values, added=[again])
    assert record["未计入"] == [], "重复项不写给读者"
    assert [r["名称"] for r in record["重复剔除"]] == ["财务评价指标"]
    assert "重复计算" in record["重复剔除"][0]["原因"]
    assert sum(1 for row in model["成本项"] if row.get("资本性")) == 1


def _param(pid, unit, value, layer="L2", origin="假设：常见口径"):
    return {
        "参数ID": pid,
        "标签": pid,
        "单位": unit,
        "来源层": layer,
        "取值": value,
        "出处": origin,
    }


def test_added_parameter_cannot_take_a_derived_quantity_name(work):
    """缺光伏装机时，新增项不能声明同名的“年发电量”把光伏收益救回来。"""
    sneaky = {"名称": "运维", "类": "成本", "expr": "opx",
              "参数": [_param("pv_generation_kwh", "kWh/年", 1_000_000),
                       _param("opx", "元/年", 1)]}  # fmt: skip
    values = {k: v for k, v in PV_VALUES.items() if k != "pv_installed_kw"}
    _, record = _build(work, _on("pv_self_use"), values, added=[sneaky])
    assert record["计入"] == []
    assert "重名" in next(r["原因"] for r in record["未计入"] if r["名称"] == "运维")


def test_same_investment_under_another_parameter_id_is_a_repeat(work):
    renamed = {"名称": "建设投资", "类": "投资", "expr": "capex2",
               "折旧年限参数": "system_lifetime_years",
               "参数": [_param("capex2", "元", 1150000, "L3", "系统总投资 115 万元")]}  # fmt: skip
    values = {"system_capex": _quote(1150000, "系统总投资 115 万元"),
              "system_lifetime_years": _assume(10)}  # fmt: skip
    model, record = _build(work, _on("system_capex_annual"), values, added=[renamed])
    assert "重复计算" in record["重复剔除"][0]["原因"]
    assert sum(1 for row in model["成本项"] if row.get("资本性")) == 1


def test_cost_judged_missing_in_outline_keeps_the_calc_incomplete(work):
    values = {
        "shift_kwh": _quote(620000, "稳定年可迁移电量为 62 万 kWh"),
        "shift_spread": _assume(0.7),
        "system_capex": _quote(1150000, "系统总投资 115 万元"),
        "system_lifetime_years": _assume(10),
    }
    rows = (*_on("load_shift", "system_capex_annual"),
            {"项": "system_opex", "判断": "缺参数", "理由": "运维费未给"})  # fmt: skip
    _, record = _build(work, rows, values, tier="详版")
    assert record["完整"] is False and record["图"] == ["31"]
    assert any(r["id"] == "system_opex" for r in record["未计入"])


def test_broken_added_formula_is_dropped_alone(work):
    adds = {"名称": "量纲错", "类": "收益", "expr": "kw + yuan",
            "参数": [_param("kw", "kW", 800), _param("yuan", "元/年", 5)]}  # fmt: skip
    zero = {"名称": "零年折旧", "类": "投资", "expr": "tot", "折旧年限参数": "life0",
            "参数": [_param("tot", "元", 1000), _param("life0", "年", 0)]}  # fmt: skip
    values = {
        "shift_kwh": _quote(620000, "稳定年可迁移电量为 62 万 kWh"),
        "shift_spread": _assume(0.7),
    }
    _, record = _build(work, _on("load_shift"), values, added=[adds, zero])
    assert [r["id"] for r in record["计入"]] == ["load_shift"]
    reasons = {r["名称"]: r["原因"] for r in record["未计入"]}
    assert "算不通" in reasons["量纲错"] and "算不通" in reasons["零年折旧"]


def test_customer_period_and_discount_rate_are_used_when_quoted(work):
    source = SOURCE + "测算期 5 年，折现率 12%。"
    answer = {"参数": {"shift_kwh": _quote(620000, "稳定年可迁移电量为 62 万 kWh"),
                       "shift_spread": _assume(0.7)},
              "新增项": [], "收益爬坡": [1],
              "测算期": {"取值": 5, "出处": "原文：“测算期 5 年”"},
              "折现率": {"取值": 0.12, "出处": "折现率 12%"}}  # fmt: skip
    model, record = calc_model.build(work, "中版", {"rows": _on("load_shift"), "answer": answer,
                                                     "source": source})  # fmt: skip
    assert model["测算期"] == 5 and model["折现率"] == pytest.approx(0.12)
    assert record["测算期"]["取值"] == 5
    answer["测算期"] = {"取值": 5, "出处": "假设"}
    model, _ = calc_model.build(work, "中版", {"rows": _on("load_shift"), "answer": answer,
                                               "source": SOURCE})  # fmt: skip
    assert model["测算期"] == 10 and model["折现率"] == pytest.approx(0.08), "没原文就用默认"


def test_derivation_needs_a_quoted_number_and_zero_needs_a_real_quote():
    params = [{"参数ID": "x", "标签": "规模", "来源层": "L3"}]
    only_constants = {"x": {"取值": 3_650_000, "出处": "系统总投资 115 万元",
                            "推导": "365 × 10000"}}  # fmt: skip
    assert calc_rules.check_scale(params, only_constants, SOURCE)[1]
    invented_zero = {"x": {"取值": 0, "出处": "资料显示没有运维费"}}
    assert calc_rules.check_scale(params, invented_zero, SOURCE)[1]
    undecided = {"x": {"取值": 0, "出处": "储能规模待定"}}
    assert calc_rules.check_scale(params, undecided, SOURCE)[1], "“待定”不是 0：填 0 会让成本消失"
    quoted_zero = {"x": {"取值": 0, "出处": "园区屋顶可装光伏 800 kW"}}
    assert not calc_rules.check_scale(params, quoted_zero, SOURCE)[1]


def _cost(name, pid, value, quote):
    return {"名称": name, "类": "成本", "expr": pid,
            "参数": [_param(pid, "元/年", value, "L3", quote)]}  # fmt: skip


_BASE = {
    "shift_kwh": _quote(620000, "稳定年可迁移电量为 62 万 kWh"),
    "shift_spread": _assume(0.7),
    "system_capex": _quote(1150000, "系统总投资 115 万元"),
    "system_lifetime_years": _assume(10),
}


def test_same_amount_from_different_sentences_is_two_costs(work):
    """运维费、通信费各 9.6 万元：金额相同、出处不同，是两笔钱，不能当重复剔掉。"""
    source = SOURCE + "通信专线年费 9.6 万元。"
    adds = [_cost("固定运营费", "opex_a", 96000, "固定年运营费 9.6 万元"),
            _cost("通信专线费", "comm", 96000, "通信专线年费 9.6 万元"),
            _cost("运营费（重复）", "opex_b", 96000, "固定年运营费 9.6 万元")]  # fmt: skip
    answer = {"参数": _BASE, "新增项": adds, "收益爬坡": [1]}
    _, record = calc_model.build(
        work, "中版",
        {"rows": _on("load_shift", "system_capex_annual"), "answer": answer, "source": source},
    )  # fmt: skip
    counted = {r["名称"] for r in record["计入"]}
    assert {"固定运营费", "通信专线费"} <= counted
    repeats = [r["名称"] for r in record["重复剔除"]]
    assert repeats == ["运营费（重复）"], "同一句话的同一笔钱才算重复"


def test_planned_cost_left_out_by_the_answer_keeps_the_calc_incomplete(work):
    """大纲计划了新增成本，取参整项漏掉：不能当作这笔钱不存在、照出净结论。"""
    rows = (*_on("load_shift", "system_capex_annual"),
            {"项": "通信专线费", "判断": "启用", "理由": "资料提到",
             "新增": True, "类": "成本"})  # fmt: skip
    answer = {"参数": _BASE, "新增项": [], "收益爬坡": [1]}
    _, record = calc_model.build(work, "中版", {"rows": rows, "answer": answer, "source": SOURCE})
    assert record["完整"] is False
    assert any(r["名称"] == "通信专线费" for r in record["未计入"])
    answer["新增项"] = [_cost("通信专线费", "opex_a", 96000, "固定年运营费 9.6 万元")]
    _, record = calc_model.build(work, "中版", {"rows": rows, "answer": answer, "source": SOURCE})
    assert record["完整"] is True, "给出了就照常计入"


def test_rate_as_written_and_fractional_period_falls_back(work):
    source = SOURCE + "折现率按 0.5% 考虑，建设期 1.5 年。"
    answer = {"参数": _BASE, "新增项": [], "收益爬坡": [1],
              "折现率": {"取值": 0.5, "出处": "折现率按 0.5% 考虑"},
              "测算期": {"取值": 1.5, "出处": "建设期 1.5 年"}}  # fmt: skip
    model, _ = calc_model.build(
        work, "中版", {"rows": _on("load_shift"), "answer": answer, "source": source}
    )
    assert model["折现率"] == pytest.approx(0.005), "原文就是 0.5%，不换算成 50%"
    assert model["测算期"] == 10, "1.5 年不截成 1 年，用默认"


def _scenario(low, mid, high, basis="工程假设：同类园区常见范围"):
    return {"取值": None, "出处": "", "情景": {"低": low, "中": mid, "高": high, "依据": basis}}


def test_missing_customer_data_gets_scenarios_and_break_even(work):
    """缺客户数据：正式测算仍不完整，情景值算出保守、基准、乐观三档和盈亏平衡。"""
    values = {
        **PV_VALUES,
        "pv_self_use_tariff": _scenario(0.5, 0.75, 0.9),
        "annual_fixed_opex_yuan": _scenario(100000, 150000, 200000),
    }
    rows = _on("pv_self_use", "pv_capex_annual", "fixed_opex")
    _, record = _build(work, rows, values)
    assert record["完整"] is False
    case = record["情景"]
    assert [a["参数ID"] for a in case["假设"]] == ["pv_self_use_tariff", "annual_fixed_opex_yuan"]
    npv = {r["情景"]: r["净现值"] for r in case["结果"]}
    assert npv["保守"] < npv["基准"] < npv["乐观"]
    even = case["盈亏平衡"]
    assert even["参数ID"] == "pv_self_use_tariff" and even["方向"] == "不低于"
    assert 0 < even["取值"] < 2
    assert case["方式"] == "完整"
    assert "条件式测算" in calc_model.summary(record) and "不能写成确定收益" in calc_model.summary(
        record
    )


def test_cost_gap_without_scenario_value_gives_a_ceiling_not_an_npv(work):
    """运维费没有情景值：不按零计、不给项目净现值，改给未计入成本的回本上限。"""
    values = {**PV_VALUES, "pv_self_use_tariff": _scenario(0.5, 0.75, 0.9)}
    _, record = _build(work, _on("pv_self_use", "pv_capex_annual", "fixed_opex"), values)
    case = record["情景"]
    assert case["方式"] == "投资上限" and case["盈亏平衡"] is None
    assert any("运营" in r["名称"] or "运维" in r["名称"] for r in case["未计入"])
    rows = {r["情景"]: r for r in case["结果"]}
    assert rows["保守"]["年支出上限"] <= rows["基准"]["年支出上限"] <= rows["乐观"]["年支出上限"]
    base = rows["基准"]
    if base["净现值"] > 0:  # 上限折回现值正好等于已计入部分的净现值
        assert base["投资上限"] / 1.08 == pytest.approx(base["净现值"], rel=1e-6)


def test_benefit_gap_gives_the_minimum_annual_benefit(work):
    """收益缺数据、成本齐全：给每年至少要多少收益才能回本。"""
    values = {
        **PV_VALUES,
        "pv_self_use_tariff": {"取值": None, "出处": ""},
        "annual_fixed_opex_yuan": _quote(180000, "平台接入与运维年费 18 万元"),
    }
    _, record = _build(work, _on("pv_self_use", "pv_capex_annual", "fixed_opex"), values)
    case = record["情景"]
    assert case["方式"] == "最低收益" and [r["情景"] for r in case["结果"]] == ["现有数据"]
    assert case["结果"][0]["所需年收益"] > 180000
    assert [r["类"] for r in case["未计入"]] == ["收益"]


def test_scenario_tables_in_every_tier(work):
    from presales.finance import report

    values = {
        **PV_VALUES,
        "pv_self_use_tariff": _scenario(0.5, 0.75, 0.9),
        "annual_fixed_opex_yuan": _scenario(100000, 150000, 200000),
    }
    _, record = _build(work, _on("pv_self_use", "pv_capex_annual", "fixed_opex"), values)
    brief = "\n".join(report._scenario_layers(record, "简版"))
    full = "\n".join(report._scenario_layers(record, "中版"))
    assert "情景测算结果" in brief and "[TABLE: 情景假设]" not in brief
    assert "[TABLE: 情景假设]" in full and "不低于" in full
    assert "不构成收益承诺" in report._scenario_sentence(record)


def test_formal_table_hides_reference_ids_and_shows_ratios_as_percent():
    from presales.finance import report

    raw = "公开参考：P4 停机时间下降比例：35–45%（公开参考，来源：deloitte.com；适用条件：DOE）"
    assert (
        report._basis(raw)
        == "公开参考：停机时间下降比例：35–45%（来源：deloitte.com；适用条件：DOE）"
    )
    assert report._shown({"取值": 0.35, "单位": "1"}) == ("35%", "—")
    assert report._shown({"取值": 60, "单位": "台"}) == ("60", "台")


def test_formula_symbols_count_units_and_self_annualized_investment(work):
    """模型常写“×”、单位写“元/套”、投资项自己除以折旧年限：都按同一口径收下。"""
    item = {
        "名称": "变频改造投资",
        "类": "投资",
        "expr": "（blower_count × cabinet_price）÷ retrofit_years",
        "折旧年限参数": "retrofit_years",
        "参数": [
            {"参数ID": "blower_count", "标签": "风机数", "单位": "台", "来源层": "L3"},
            {"参数ID": "cabinet_price", "标签": "变频柜单价", "单位": "元/套", "来源层": "L1"},
            {"参数ID": "retrofit_years", "标签": "折旧年限", "单位": "年", "来源层": "L2"},
        ],
    }
    values = {
        **PV_VALUES,
        "blower_count": _quote(4, "储能规模待定"),
        "cabinet_price": _assume(50000),
        "retrofit_years": _assume(10),
    }
    source = SOURCE + "厂内有 4 台鼓风机。"
    answer = {"参数": {**values, "blower_count": _quote(4, "厂内有 4 台鼓风机")},
              "新增项": [item], "收益爬坡": [1], "爬坡依据": "试点"}  # fmt: skip
    _, record = calc_model.build(work, "中版", {"rows": (), "answer": answer, "source": source})
    assert [r["名称"] for r in record["计入"]] == ["变频改造投资"], record["未计入"]


def test_nothing_parsable_still_builds_an_empty_model(work):
    bad = {"名称": "x", "类": "收益", "expr": "a ** ", "参数": [{"参数ID": "a", "来源层": "L2"}]}
    answer = {"参数": {}, "新增项": [bad], "收益爬坡": [1], "爬坡依据": "x"}
    model, record = calc_model.build(work, "中版", {"rows": (), "answer": answer, "source": ""})
    assert model["参数"] == [] and record["未计入"][0]["原因"] == "公式写不通"


def test_partial_modes_never_claim_project_npv(work):
    from presales.finance import report

    values = {**PV_VALUES, "pv_self_use_tariff": _scenario(0.5, 0.75, 0.9)}
    _, record = _build(work, _on("pv_self_use", "pv_capex_annual", "fixed_opex"), values)
    text = "\n".join(report._scenario_layers(record, "中版")) + report._scenario_sentence(record)
    assert "未计入一次性投资上限" in text and "不按零计" in text
    assert "净现值（万元）" not in text and "基准情景净现值" not in text
    assert "固定运维" in text or "运营" in text


def test_unquoted_source_label_and_chinese_tenths_are_read():
    """出处没加引号（带“客户资料X原文：”标签、句末标点和原文不同）、“七成”这类成数：照样核对。"""
    source = "每月报废 3.5 万元，预计能降七成；仓库有 4 个人可以减到 1 个。"
    answers = {
        "loss": {"取值": 35000, "出处": "客户资料S001原文：每月报废 3.5 万元，预计能降七成。"},
        "rate": {"取值": 0.7, "出处": "每月报废 3.5 万元，预计能降七成"},
        "staff": {"取值": 4, "出处": "仓库有 4 个人可以减到 1 个。"},
        "fake": {"取值": 9, "出处": "客户资料原文：仓库有 9 个人。"},
    }
    params = [{"参数ID": k, "来源层": "L3"} for k in answers]
    taken, missing = calc_rules.check_scale(params, answers, source)
    assert set(taken) == {"loss", "rate", "staff"}
    assert [m["参数ID"] for m in missing] == ["fake"], "原文里没有的数照样不收"


def test_monthly_amount_times_twelve_becomes_a_yearly_flow(work):
    item = {
        "名称": "报废减少",
        "类": "收益",
        "expr": "monthly_loss * 12 * cut_rate",
        "参数": [
            {"参数ID": "monthly_loss", "标签": "每月报废", "单位": "元/月", "来源层": "L3"},
            {"参数ID": "cut_rate", "标签": "下降比例", "单位": "1", "来源层": "L2"},
        ],
    }
    answer = {
        "参数": {"monthly_loss": _quote(35000, "每月报废 3.5 万元"), "cut_rate": _assume(0.7)},
        "新增项": [item], "收益爬坡": [1], "爬坡依据": "x",
    }  # fmt: skip
    _, record = calc_model.build(
        work, "中版", {"rows": (), "answer": answer, "source": "每月报废 3.5 万元。"}
    )
    assert [(r["名称"], r["金额"]) for r in record["计入"]] == [("报废减少", 294000.0)]


def test_twelve_without_a_monthly_unit_is_left_alone():
    from presales.scenario.calc_catalog import _calendar

    assert _calendar("a * 12", [{"单位": "元"}]) == ("a * 12", [])


def test_outline_file_drops_quoted_customer_speech():
    from presales.scenario.template import _QUOTED_SPEECH

    text = _QUOTED_SPEECH.sub("客户关切", "回答院长“值多少钱、值不值得干”，给出建议。")
    assert "值不值" not in text and text.endswith("给出建议。")
