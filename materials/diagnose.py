"""运行诊断（旧接口）。实现已迁到 presales.report.diagnose（P1）。"""
from presales.config import default_config
from presales.report import diagnose as _diagnose

REJECT_TAGS = _diagnose.REJECT_TAGS
_tags = _diagnose._tags
sections = _diagnose.sections
gate_warnings = _diagnose.gate_warnings
scale = _diagnose.scale
ratio = _diagnose.ratio
ledger = _diagnose.ledger
evidence_lines = _diagnose.evidence_lines
render = _diagnose.render
SHINGLE = default_config().diagnose.shingle_chars


def repetition(logs):
    return _diagnose.repetition(logs, SHINGLE)


def collect(root):
    return _diagnose.collect(root, SHINGLE)


def write(root):
    return _diagnose.write(root, SHINGLE)
