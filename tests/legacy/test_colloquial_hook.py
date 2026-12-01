"""Harness 口语钩子遵守闸协议：只有阻断级命中才拦，提示级放行。"""

import json
import subprocess
import sys

from presales.settings import PROJECT_ROOT

HOOK = PROJECT_ROOT / "vendor/harness/lib/scripts/hook_colloquial.py"


def _run(tmp_path, text):
    draft = tmp_path / "草稿" / "01_测试.md"
    draft.parent.mkdir(parents=True, exist_ok=True)
    draft.write_text(text)
    payload = {"tool_input": {"file_path": str(draft)}}
    return subprocess.run(  # noqa: S603 - 运行仓库自带的钩子脚本
        [sys.executable, str(HOOK)], input=json.dumps(payload), text=True,
        capture_output=True, check=False,
    )  # fmt: skip


def test_hint_level_hit_is_let_through(tmp_path):
    result = _run(tmp_path, "## 一、现状\n\n乙站验收应先看生产约束是否清楚。\n")
    assert result.returncode == 0, result.stderr


def test_blocking_hit_is_stopped(tmp_path):
    result = _run(tmp_path, "## 一、现状\n\n说到底，平台只做只读采集。\n")
    assert result.returncode == 2
    assert "说到底" in result.stderr


def test_clean_draft_passes(tmp_path):
    result = _run(tmp_path, "## 一、现状\n\n平台只做只读采集，现场控制权由运营班组保留。\n")
    assert result.returncode == 0
