"""多章流水线（旧接口）。实现已迁到 presales.pipeline.materials 及各层（P1）。

App（app.py）仍调用这里的 validate 与 execute；其余名字保留给旧测试与冻结的老流程。
"""
from __future__ import annotations

import os

from presales.agents import writer as _writer
from presales.domain.section import SectionSpec as _Spec
from presales.config import default_config
from presales.domain import text as _text
from presales.gates.sections import banned_phrases, check_section as _check
from presales.pipeline import materials as _materials
from presales.runtime.opencode import ModelRoute
from presales.settings import load_settings

_CFG = default_config()
TECHNICAL = set(_CFG.figures.technical_slots)
MIN_HAN = (_CFG.writing.min_chars_narrative, _CFG.writing.min_chars_finance)
BATCH = _CFG.writing.batch_units
ADVICE_RATIO = _CFG.length.advice_ratio
FIELDS = _materials.FIELDS
FIGURE_MARK = _text.FIGURE_MARK
SELFREF_DETERMINER = _text.SELFREF_DETERMINER
clean = _text.clean
blocks = _text.blocks
join = _text.join
prose_han = _text.prose_han
merge_revision = _writer.merge_revision


def validate(payload):
    return _materials.validate_payload(payload, _CFG)


def length_advice(body, target, units):
    return _text.length_advice(body, target, len(units), advice_ratio=ADVICE_RATIO,
                               lead_chars=_CFG.length.lead_chars)


def locate(problems, body, titles, target=None):
    """target 参数已不再使用，保留只为兼容旧调用。"""
    return _text.locate(problems, body, titles)


def section_checks(work, key, body, heading, kind, titles=(), target=None, figures=0):
    units = tuple({"标题": t, "覆盖": ""} for t in titles)
    spec = _Spec(key, heading, kind, "", target=target, units=units, figures=figures)
    return _check(work, spec, body, _CFG.writing)


def execute(work, job, event, token, *, ark=None):
    """App 入口：网关地址取自 App 启动时设置的环境变量，令牌由 App 传入。"""
    settings = load_settings()
    route = ModelRoute(os.environ["PRESALES_GATEWAY_URL"], token)
    live = _materials.LiveRuntime(settings.opencode_binary, route, ark.generate_image if ark else None)
    return _materials.execute(work, job, event, _CFG, (_materials.paths_from(settings), live))
