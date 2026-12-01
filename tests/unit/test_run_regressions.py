from concurrent.futures import ThreadPoolExecutor
from subprocess import TimeoutExpired
from zipfile import ZipFile

import pytest

from presales.config import default_config
from presales.domain import length
from presales.figures import images
from presales.publish import assemble
from presales.runtime import harness_hooks
from presales.storage.files import write_json
from presales.storage.lessons_store import LessonsStore


def test_hook_timeout_restores_previous_draft_and_requires_receipt(tmp_path, monkeypatch):
    draft = tmp_path / "draft.md"
    candidate = tmp_path / "candidate.md"
    draft.write_text("上次正式草稿")
    candidate.write_text("新候选稿")
    monkeypatch.setattr(harness_hooks, "chapter_paths", lambda *_: (draft, candidate))

    def timeout(*_args, **_kwargs):
        raise TimeoutExpired("hook", 65)

    monkeypatch.setattr(harness_hooks, "run_hook", timeout)
    with pytest.raises(TimeoutExpired):
        harness_hooks.commit_chapter(tmp_path, "01")
    assert draft.read_text() == "上次正式草稿"

    # 旧版本可能已经留下未检查的同字节稿件。
    draft.write_bytes(candidate.read_bytes())
    assert not harness_hooks.chapter_checked(tmp_path, "01")
    calls = []
    monkeypatch.setattr(harness_hooks, "run_hook", lambda *args, **_: calls.append(args[1]))
    harness_hooks.commit_chapter(tmp_path, "01")
    assert calls == list(harness_hooks.POST_WRITE_HOOKS)
    assert harness_hooks.chapter_checked(tmp_path, "01")


def test_concurrent_lesson_stores_preserve_updates(tmp_path):
    path = tmp_path / "lessons.json"
    config = default_config().lessons

    def propose(i):
        store = LessonsStore(path, config)
        return store.propose_from_score(
            {
                "issues": [
                    {
                        "scope": "content",
                        "severity": "important",
                        "problem": f"问题 {i}",
                        "fix": f"调整方法 {i}",
                    }
                ]
            },
            f"run-{i}",
        )

    with ThreadPoolExecutor(max_workers=8) as pool:
        assert sum(pool.map(propose, range(20))) == 20
    assert len(LessonsStore(path, config).load()["经验"]) == 20


def test_figure_allocation_uses_remaining_units_to_meet_full_tier():
    alloc: dict[str, int] = dict.fromkeys(("11", "12", "21", "22", "41", "42"), 5)
    need = length.figure_plan(13, alloc, {"11", "21", "22"})
    assert sum(need.values()) + 6 == 19
    assert all(need[key] <= alloc[key] for key in alloc)
    with pytest.raises(ValueError, match="至少需要"):
        length.figure_plan(13, dict.fromkeys(alloc, 1), set())


def test_word_floor_counts_body_images_not_unused_archive_media(tmp_path):
    word = tmp_path / "report.docx"
    with ZipFile(word, "w") as archive:
        archive.writestr(
            "word/document.xml",
            '<document xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
            '<a:blip r:embed="rId1"/></document>',
        )
        archive.writestr("word/media/unused.png", b"unused")
    assert assemble._check_word_figures(word, 1) == 1
    with pytest.raises(assemble.PublishError, match="实际嵌入 1 张"):
        assemble._check_word_figures(word, 2)


def test_figure_mode_switches_and_generate_retry(tmp_path):
    write_json(tmp_path / "figure-jobs.json", {"11": {"caption": "图题", "prompt": "内容"}})
    policy = tmp_path / "figure-policy.json"
    cache = tmp_path / "cache"
    calls = []

    def generate(prompt):
        calls.append(prompt)
        return b"\x89PNG\r\n\x1a\n" + str(len(calls)).encode(), {"model": "fake-image"}

    def render(mode):
        write_json(policy, {"mode": mode})
        return images.render(tmp_path, "11", cache, generator=generate)

    assert render("placeholder")["placeholder"]
    with pytest.raises(images.FigureError, match="没有同提示词"):
        render("cache-only")
    assert calls == []
    old = render("cache-first")
    fresh = render("generate")
    assert old["sha256"] != fresh["sha256"]
    assert render("generate")["sha256"] == fresh["sha256"]
    assert calls == ["内容", "内容"]
    assert render("placeholder")["placeholder"]
    assert render("cache-only")["sha256"] == fresh["sha256"]


def test_word_assembly_places_a_trailing_table_caption_before_its_rows():
    table = "|项目|结论|\n|---|---|\n|进度|待核验|"
    after = "\n\n下一段说明。"
    caption = "[TABLE: 核验清单]"
    assert (
        assemble.move_trailing_table_captions(f"引出句。\n\n{table}\n\n{caption}{after}")
        == f"引出句。\n\n{caption}\n{table}{after}"
    )
    already_correct = f"引出句。\n\n{caption}\n{table}{after}"
    assert assemble.move_trailing_table_captions(already_correct) == already_correct
    next_table = f"{table}\n\n{caption}\n{table}{after}"
    assert assemble.move_trailing_table_captions(next_table) == next_table


def test_queue_delivered_runs_can_be_scored():
    from presales.agents.scorer import is_published

    assert is_published({"status": "delivered", "workflow": "materials"}), "队列版运行"
    assert is_published({"status": "ready", "workflow": "materials"}), "旧 App 运行"
    assert not is_published({"status": "writing", "workflow": "materials"})
    assert not is_published({"status": "delivered", "workflow": "outline"})
