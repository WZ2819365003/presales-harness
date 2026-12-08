"""资料里没有资源清单：联网建议行、来源对上引用、确认前不放行。不连网。

测算参数不在整理时取（大纲定了测算项之后由测算取参代理取），这里只剩资源清单。
"""

import json

from presales.intake import param_search
from presales.intake.models import Draft, Item, ResourceRow
from presales.intake.normalize import to_scenario
from presales.llm.local_ark import read_web_answer

URL = "https://www.95598.cn/price-2025.pdf"


def _draft():
    return Draft(
        name="青岑园区公辅节能",
        customer="青岑精密",
        sections={"现状": [Item(text="上海松江，空压站年用电 438 万 kWh", sources=["S001"])]},
    )


ROOMS = [
    {
        "名称": "主机房",
        "规模口径": "按机柜数量计",
        "确认依据": "以客户提供的机房平面图为准",
        "依据": "同类园区数据中心公开报道",
        "来源": ["https://95598.cn/"],
    },
    {"名称": "冷站", "规模口径": "按冷机台数与总冷量计", "确认依据": "以设备台账为准", "来源": []},
    {"名称": "配电系统", "规模口径": "按变压器容量计", "确认依据": "以供电合同为准", "来源": []},
]


def _answer(rooms):
    return {"text": "结果：" + json.dumps({"资源": rooms}, ensure_ascii=False), "urls": [URL]}


def test_missing_resource_list_is_searched_and_left_pending():
    """资料里没有资源清单：联网问一次，回答的资源行待确认、带来源（网站级来源对上完整链接）。"""
    asked = []

    def ask(text):
        asked.append(text)
        return _answer(ROOMS)

    draft, log = param_search.fill(_draft(), ask)
    assert len(asked) == 1 and "资源" in asked[0] and "测算参数" not in asked[0]
    assert [r.cells[0] for r in draft.resources] == ["主机房", "冷站", "配电系统"]
    assert {r.status for r in draft.resources} == {"待确认"}
    assert draft.resources[0].origin == "联网检索" and draft.resources[1].origin == "估算"
    assert [r["url"] for r in draft.resources[0].references] == [URL]
    assert log is not None and log["缺资源清单"] is True
    job = to_scenario(draft.adopted())
    assert job["resources"][0] == ["主机房", "按机柜数量计", "以客户提供的机房平面图为准"]
    assert "financial" not in job


def test_user_resource_list_is_never_searched():
    own = [ResourceRow(cells=["空压站", "4 台", "现场铭牌"], sources=["S001"])]
    draft = _draft().model_copy(update={"resources": own})
    asked = []

    def ask(text):
        asked.append(text)
        return {}

    assert param_search.fill(draft, ask) == (draft, None)
    assert asked == []


def test_bad_or_too_few_resource_rows_are_dropped():
    """格子空、带竖线或写着“估算”的行不用；合格的不足 3 行整份不用（开跑时退到占位行）。"""
    bad = [dict(ROOMS[0], 规模口径="按估算"), dict(ROOMS[1], 名称="冷站|机房"), ROOMS[2]]
    draft, log = param_search.apply(_draft(), _answer(bad))
    assert draft.resources == []
    assert "少于 3 行" in log[-1]["原因"]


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
