"""doctor 的 Harness 快照检查：契约文件缺了、知识库被改了都要报出来。不花钱。"""

import hashlib
import json

from presales.cli.doctor import check_vendor
from presales.settings import Settings

CONTRACT = """TRACKED = [
    "lib/scripts/check_contract_integrity.py",
    ".claude/settings.json",
]
"""


def _harness(tmp_path):
    root = tmp_path / "harness"
    (root / "lib/scripts").mkdir(parents=True)
    (root / "lib/scripts/check_contract_integrity.py").write_text(CONTRACT)
    (root / ".claude").mkdir()
    (root / ".claude/settings.json").write_text("{}")
    (root / "assets").mkdir()
    (root / "assets/知识.md").write_text("原文")
    digest = hashlib.sha256("原文".encode()).hexdigest()
    stamp = {"files": {"assets/知识.md": digest}}
    (root / "assets/KB_EXPORT_STAMP.json").write_text(json.dumps(stamp, ensure_ascii=False))
    return root


def test_complete_snapshot_passes(tmp_path):
    result = check_vendor(Settings(vendor_harness_dir=_harness(tmp_path)))
    assert result.is_ok, result.detail


def test_missing_contract_file_is_reported(tmp_path):
    root = _harness(tmp_path)
    (root / ".claude/settings.json").unlink()
    result = check_vendor(Settings(vendor_harness_dir=root))
    assert not result.is_ok and ".claude/settings.json" in result.detail


def test_changed_knowledge_file_is_reported(tmp_path):
    root = _harness(tmp_path)
    (root / "assets/知识.md").write_text("被改了")
    result = check_vendor(Settings(vendor_harness_dir=root))
    assert not result.is_ok and "不一致" in result.detail
