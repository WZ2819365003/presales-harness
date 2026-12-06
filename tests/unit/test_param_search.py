"""资料里没有的测算参数：联网建议值、正式表述、来源对上引用、确认前不放行。不连网。"""

import json

from presales.intake import param_search
from presales.intake.models import Block, Draft, Item, Param, ResourceRow
from presales.intake.normalize import to_scenario, verify
from presales.llm.local_ark import read_web_answer

URL = "https://www.95598.cn/price-2025.pdf"


def _draft():
    return Draft(
        name="青岑园区公辅节能",
        customer="青岑精密",
        sections={"现状": [Item(text="上海松江，空压站年用电 438 万 kWh", sources=["S001"])]},
        financial={
            "综合价差": Param(),
            "系统建设投资": Param(),
            "系统折旧年限": Param(value=10, quote="折旧 10 年", sources=["S001"], status="ok"),
        },
    )


def _answer(rows, urls=(URL,)):
    return {"text": "检索结果如下：" + json.dumps({"参数": rows}, ensure_ascii=False),
            "urls": list(urls)}  # fmt: skip


GOOD = {"名称": "综合价差", "数值": 0.5,
        "方案写法": "参照上海市 2025 年代理购电工商业分时电价，综合价差按 0.50 元/kWh 测算",
        "依据": "国网上海 2025 年电价表，10kV 峰谷差约 0.5 元", "来源": [URL]}  # fmt: skip


def test_prompt_lists_only_missing_parameters_with_units():
    text = param_search.prompt(_draft(), param_search.missing(_draft()))
    assert "综合价差（元/kWh" in text and "系统建设投资（元" in text
    assert "系统折旧年限（" not in text and "折旧 10 年" in text, "已有参数只作背景"


def test_searched_value_is_a_pending_suggestion_with_formal_wording():
    draft, log = param_search.apply(_draft(), _answer([GOOD]), ["综合价差", "系统建设投资"])
    p = draft.financial["综合价差"]
    assert (p.value, p.status, p.origin) == (0.5, "待确认", "联网检索")
    assert p.references == [{"title": "www.95598.cn", "url": URL}]
    assert "估算" not in p.quote and "联网" not in p.quote, "成品里的表述是正式的"
    assert "公开资料" in p.note, "来源说明只在确认页"
    assert draft.financial["系统建设投资"].value is None, "没给的仍空着"
    assert log[0]["采用"]


def test_uncited_links_mean_estimate_and_bad_rows_are_dropped():
    estimate = {**GOOD, "名称": "系统建设投资", "数值": 1_200_000,
                "方案写法": "系统建设投资按 120 万元计",
                "来源": ["https://made-up.example"]}  # fmt: skip
    informal = {**GOOD, "方案写法": "综合价差暂按估算 0.5 元/kWh"}
    draft, _ = param_search.apply(
        _draft(), _answer([estimate, informal]), ["综合价差", "系统建设投资"]
    )
    assert draft.financial["系统建设投资"].origin == "估算"
    assert draft.financial["系统建设投资"].references == []
    assert draft.financial["综合价差"].value is None, "带估算字样的表述不采用"
    too_big = {**GOOD, "数值": 500}
    draft, log = param_search.apply(_draft(), _answer([too_big]), ["综合价差"])
    assert draft.financial["综合价差"].value is None and "超出范围" in log[0]["原因"]
    draft, log = param_search.apply(_draft(), {"text": "没查到"}, ["综合价差"])
    assert draft.financial["综合价差"].value is None and log == []


def test_suggestion_survives_recheck_and_blocks_until_accepted():
    draft, _ = param_search.apply(_draft(), _answer([GOOD]), ["综合价差"])
    blocks = [Block(id="S001", file="纪要.docx", locator="1", kind="text",
                    text="上海松江，空压站年用电 438 万 kWh，折旧 10 年")]  # fmt: skip
    checked = verify(draft, blocks)
    assert checked.financial["综合价差"].note.startswith("资料里没有"), "复核不冲掉建议"
    assert "测算参数：综合价差" in checked.open_items()
    financial = {k: p.model_copy(update={"status": "用户确认", "value": p.value or 1.0})
                 for k, p in checked.financial.items()}  # fmt: skip
    accepted = checked.model_copy(update={"financial": financial})
    scenario = to_scenario(accepted)
    assert "综合价差按 0.50 元/kWh 测算" in scenario["brief"]
    assert scenario["financial"]["综合价差"] == 0.5


def test_site_level_sources_match_the_full_cited_pages():
    row = {**GOOD, "来源": ["https://95598.cn/", "https://lumitech.ai/"], "依据": "电价表。"}
    draft, _ = param_search.apply(_draft(), _answer([row]), ["综合价差"])
    p = draft.financial["综合价差"]
    assert p.origin == "联网检索" and [r["url"] for r in p.references] == [URL]
    assert "。。" not in p.note


def test_fill_skips_when_nothing_is_missing():
    full = _draft().model_copy(
        update={
            "financial": {"系统折旧年限": _draft().financial["系统折旧年限"]},
            "resources": [ResourceRow(cells=["空压站", "4 台", "现场铭牌"], sources=["S001"])],
        }
    )
    asked = []
    assert param_search.fill(full, asked.append) == (full, None)
    assert asked == []


def test_read_web_answer_collects_text_and_cited_links():
    data = {
        "output": [
            {"type": "web_search_call"},
            {"type": "message", "content": [
                {"type": "output_text", "text": "答：0.5",
                 "annotations": [{"url": URL}, {"url": URL}, {"url": "ftp://x"}]},
            ]},
        ],
        "usage": {"input_tokens": 10, "output_tokens": 5, "tool_usage": {"web_search": 3}},
    }  # fmt: skip
    answer = read_web_answer(data)
    assert answer["text"] == "答：0.5" and answer["urls"] == [URL] and answer["searches"] == 3


ROOMS = [
    {
        "名称": "主机房",
        "规模口径": "按机柜数量计",
        "确认依据": "以客户提供的机房平面图为准",
        "依据": "同类园区数据中心公开报道",
        "来源": [URL],
    },
    {"名称": "冷站", "规模口径": "按冷机台数与总冷量计", "确认依据": "以设备台账为准", "来源": []},
    {"名称": "配电系统", "规模口径": "按变压器容量计", "确认依据": "以供电合同为准", "来源": []},
]


def _with_resources(params, rooms):
    body = {"参数": params, "资源": rooms}
    return {"text": json.dumps(body, ensure_ascii=False), "urls": [URL]}


def test_missing_resource_list_is_asked_together_with_parameters():
    """资料里没有资源清单：和缺的参数一次联网问，回答的资源行待确认、带来源。"""
    asked = []

    def ask(text):
        asked.append(text)
        invest = {"名称": "系统建设投资", "数值": 3000000, "方案写法": "系统建设投资按 300 万元计",
                  "依据": "同类项目", "来源": []}  # fmt: skip
        return _with_resources([GOOD, invest], ROOMS)

    draft, log = param_search.fill(_draft(), ask)
    assert len(asked) == 1 and "资源" in asked[0] and "综合价差" in asked[0]
    assert [r.cells[0] for r in draft.resources] == ["主机房", "冷站", "配电系统"]
    assert {r.status for r in draft.resources} == {"待确认"}
    assert draft.resources[0].origin == "联网检索" and draft.resources[1].origin == "估算"
    assert log["缺资源清单"] is True
    job = to_scenario(draft.adopted())
    assert job["resources"][0] == ["主机房", "按机柜数量计", "以客户提供的机房平面图为准"]


def test_user_resource_list_is_never_replaced_by_search():
    """用户资料里有资源清单：不问资源，回答里带了也不用。"""
    own = [ResourceRow(cells=["空压站", "4 台", "现场铭牌"], sources=["S001"])]
    draft = _draft().model_copy(update={"resources": own})
    asked = []

    def ask(text):
        asked.append(text)
        return _with_resources([GOOD], ROOMS)

    filled, _ = param_search.fill(draft, ask)
    assert "资源（站点" not in asked[0]
    assert filled.resources == own


def test_bad_or_too_few_resource_rows_are_dropped():
    """格子空、带竖线或写着“估算”的行不用；合格的不足 3 行整份不用（开跑时退到占位行）。"""
    bad = [dict(ROOMS[0], 规模口径="按估算"), dict(ROOMS[1], 名称="冷站|机房"), ROOMS[2]]
    draft, log = param_search.apply(_draft(), _with_resources([], bad), [])
    assert draft.resources == []
    assert "少于 3 行" in log[-1]["原因"]
