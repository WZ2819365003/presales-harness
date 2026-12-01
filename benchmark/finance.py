"""测算章装配（旧接口）。实现已迁到 presales.finance.report（P1）。"""
from __future__ import annotations

from presales.finance import report as _report

paragraph_and_table = _report.paragraph_and_table
compose = _report.compose
register_locked = _report.register_locked


def clean_model_output(text):
    """已迁到 presales.domain.text.strip_model_envelope（P1）。"""
    from presales.domain.text import strip_model_envelope
    return strip_model_envelope(text)
