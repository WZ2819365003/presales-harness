"""并发会话中的业务正文与推理、规划、续稿分离。"""

import json

from presales.domain.section import DraftPart
from presales.probe.draft_stream import DraftStreams


def line(**delta):
    return b"data: " + json.dumps({"choices": [{"index": 0, "delta": delta}]}).encode()


def test_parallel_draft_streams_flush_only_public_text(monkeypatch):
    clock = [10.0]
    monkeypatch.setattr("presales.probe.draft_stream.time.monotonic", lambda: clock[0])
    events = []
    streams = DraftStreams(lambda key, response, text: events.append((*key, text)))
    with (
        streams.bind("chapter1", DraftPart("11", 2, 1)),
        streams.bind("chapter2", DraftPart("21", 1)),
    ):
        a, b = streams.response("chapter1"), streams.response("chapter2")
        assert a is not None and b is not None
        a.feed(line(reasoning_content="private", tool_calls=[{"name": "hidden"}]))
        a.feed(line(content="首段"))
        a.feed(line(content="正在"))
        b.feed(line(content="并发章节"))
        clock[0] += 1.1
        a.feed(line(content="更新"))
        a.feed(line(content="。"))
        a.feed(b"data: [DONE]")
        a.flush()
    assert streams.response("chapter1") is None
    assert events == [
        ("11", 2, 1, "首段"),
        ("21", 1, 0, "并发章节"),
        ("11", 2, 1, "首段正在更新"),
        ("11", 2, 1, "首段正在更新。"),
    ]
    assert streams.response("plan") is None


def test_model_call_identity_survives_display_label_changes():
    from presales.domain.run_events import model_call

    current = model_call({"call": "自定义显示名称", "draft_part": {"section": "附录A", "draft": 3}})
    legacy = model_call({"call": "材料-21-2-续1"})
    planner = model_call({"call": "材料-21-2", "draft_part": None})
    assert (current["value"]["section"], current["value"]["draft"]) == ("附录A", 3)
    assert (legacy["value"]["section"], legacy["value"]["draft"]) == ("21", 2)
    assert planner["value"]["section"] is None
