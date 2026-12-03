"""两级图片缓存：本机没有时从对象存储取回；新图两边都存；远端坏了当作没命中。"""

import pytest

from presales.figures import images, placement
from presales.llm.mini_bridge import ImageConnectionError, MiniBridgeError
from presales.storage.files import write_json
from presales.storage.object_store import LocalObjectStore

PROMPT = "冷链园区能流示意图"
DATA = b"\x89PNG\r\n\x1a\n" + b"fake-image"


def test_new_image_goes_to_both_levels_and_is_pulled_back(tmp_path):
    remote = LocalObjectStore(tmp_path / "remote")
    first = images.ImageCache(tmp_path / "machine-a", remote)
    images.remember(first, PROMPT, DATA, {"suffix": ".png", "model": "m"})
    assert any(k.startswith(images.REMOTE_PREFIX) for k in remote.list_keys(""))

    other_machine = images.ImageCache(tmp_path / "machine-b", remote)
    hit = images.cached(other_machine, PROMPT)

    assert hit is not None
    path, meta = hit
    assert path.read_bytes() == DATA and meta["model"] == "m"
    assert path.parent == tmp_path / "machine-b", "远端命中后拷回本机"


def test_corrupt_remote_copy_is_a_miss(tmp_path):
    remote = LocalObjectStore(tmp_path / "remote")
    images.remember(images.ImageCache(tmp_path / "a", remote), PROMPT, DATA, {"suffix": ".png"})
    for key in remote.list_keys(images.REMOTE_PREFIX):
        if key.endswith(".png"):
            remote.put(key, b"tampered")

    assert images.cached(images.ImageCache(tmp_path / "b", remote), PROMPT) is None


def test_plain_directory_still_works(tmp_path):
    images.remember(tmp_path, PROMPT, DATA, {"suffix": ".png"})
    assert images.cached(tmp_path, PROMPT) is not None


def test_technical_and_inline_images_retry_only_unfinished_slots(tmp_path, monkeypatch):
    write_json(tmp_path / "figure-jobs.json", {"11": {"caption": "接入图", "prompt": PROMPT}})
    write_json(tmp_path / "figure-policy.json", {"mode": "generate"})
    monkeypatch.setattr(placement.time, "sleep", lambda _: None)
    calls = []
    events = []

    def generate(prompt):
        calls.append(prompt)
        if calls.count(prompt) == 1:
            raise ImageConnectionError("暂时无法连接")
        return DATA, {"model": "fake", "request_id": "test"}

    def event(label, message, **_):
        events.append((label, message))

    cache = tmp_path / "cache"
    first = placement.render_technical(tmp_path, "11", event, cache, generator=generate)
    saved = placement.render_technical(tmp_path, "11", event, cache, generator=generate)
    sections = {"12": "[FIGURE: 用能示意 | 站区接入]"}
    inline = placement.render_marked(tmp_path, sections, event, cache, generator=generate)

    assert saved["reused_from_run"] and saved["sha256"] == first["sha256"]
    assert len(calls) == 4 and calls.count(PROMPT) == 2
    assert len([label for label, _ in events if label == "生图重试"]) == 2
    assert inline["12a"]["filename"] in sections["12"]

    def denied(_):
        calls.append("denied")
        raise MiniBridgeError("HTTP 403")

    with pytest.raises(placement.FigurePlacementError, match="403"):
        placement.render_marked(tmp_path, {"22": "[FIGURE: 新图 | 新提示]"}, event, cache,
                                generator=denied)  # fmt: skip
    assert calls.count("denied") == 1


def test_extra_figure_marks_beyond_the_plan_are_dropped():
    from presales.figures.placement import _drop_extra_marks

    def mark(n):
        return f"[FIGURE: 图{n} | 场景{n}]"

    sections = {
        "12": "正文。\n" + mark(1) + "\n后文。",
        "42": "正文。\n" + "\n".join(mark(i) for i in range(2, 9)) + "\n后文。",  # 写了 7 个
    }
    events = []
    _drop_extra_marks(sections, {"12": 1, "42": 3}, 0, lambda *a, **k: events.append(k.get("ag")))
    assert sections["12"].count("[FIGURE:") == 1
    assert sections["42"].count("[FIGURE:") == 3, "只留规划的 3 张"
    assert mark(2) in sections["42"] and mark(8) not in sections["42"], "保留前面的、删后面的"
    assert "后文。" in sections["42"]
    assert events[0]["value"] == {"section": "42", "marks": 7, "kept": 3, "planned": 3}


def test_spare_capacity_goes_to_extra_marks_when_another_section_wrote_too_few():
    from presales.figures.placement import _drop_extra_marks

    sections = {"12": "正文。", "42": "\n".join(f"[FIGURE: 图{i} | 场景{i}]" for i in range(5))}
    _drop_extra_marks(sections, {"12": 1, "42": 3}, 0, lambda *a, **k: None)
    assert sections["42"].count("[FIGURE:") == 4, (
        "12 节没写图，余下的 1 张给 42 节，总数仍满足图下限"
    )


def test_dropping_a_mark_also_drops_its_lead_in_sentence():
    from presales.figures.placement import _drop_extra_marks

    sections = {
        "42": "\n".join([
            "风险按三类管理。",
            "第一类风险的处置如下图所示。",
            "[FIGURE: 图一 | 场景一]",
            "",
            "第二类风险的应对路径见下图。",
            "[FIGURE: 图二 | 场景二]",
            "",
            "| 风险 | 处置 |",
            "|---|---|",
            "| 通讯中断 | 回退 |",
        ])
    }  # fmt: skip
    _drop_extra_marks(sections, {"42": 1}, 0, lambda *a, **k: None)
    text = sections["42"]
    assert "[FIGURE: 图一 | 场景一]" in text and "第一类风险的处置如下图所示。" in text
    assert "图二" not in text and "见下图" not in text, "删图时引出句一起删，不能指着后面的表"
    assert "风险按三类管理。" in text and "| 通讯中断 | 回退 |" in text
