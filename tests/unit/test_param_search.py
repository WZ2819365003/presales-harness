"""资料里没有的测算参数：联网建议值、正式表述、来源对上引用、确认前不放行。不连网。"""

import json

from presales.intake import param_search
from presales.intake.models import Block, Draft, Item, Param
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
        update={"financial": {"系统折旧年限": _draft().financial["系统折旧年限"]}}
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
