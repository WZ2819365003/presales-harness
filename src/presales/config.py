"""业务参数：从 config/default.yaml 读取并校验。

和 settings.py 的区别：settings 是“连到哪里”（数据库地址、密钥），随机器变化；
这里是“怎么写”（篇幅、预算、上限），随产品迭代变化，进版本管理。
"""

from __future__ import annotations

from functools import cache
from pathlib import Path

import yaml
from pydantic import BaseModel, Field, model_validator

DEFAULT_PATH = Path(__file__).resolve().parents[2] / "config" / "default.yaml"


class Tier(BaseModel):
    """篇幅档位：要么直接给目标，要么引用归档方案编号取均值。"""

    name: str
    target: int | None = None
    refs: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _one_source(self) -> Tier:
        if (self.target is None) == (not self.refs):
            raise ValueError(f"档位 {self.name} 须且只能给 target 或 refs 之一")
        return self


class LengthConfig(BaseModel):
    """篇幅与单元颗粒度。"""

    min_target: int
    max_target: int
    default_target: int
    fixed_chars: int
    max_units: int
    unit_floor: int
    unit_ceil: int
    unit_default: int
    tolerance: float
    lead_chars: int
    advice_ratio: float
    tiers: list[Tier]


class FigureConfig(BaseModel):
    """图下限。"""

    fixed: int
    floor_factor: float
    technical_slots: list[str]


class WritingConfig(BaseModel):
    """写作调用。"""

    batch_units: int
    min_chars_narrative: int
    min_chars_finance: int


class ContextConfig(BaseModel):
    """写作消息的槽位预算。"""

    budgets: dict[str, int]
    send_once: list[str]
    never_cut: list[str]


class LessonsConfig(BaseModel):
    """跨运行经验库。"""

    decay_runs: int
    inject_limit: int


class DiagnoseConfig(BaseModel):
    """运行诊断。"""

    shingle_chars: int


class TextCap(BaseModel):
    """正文达成率低于 below 时的分数上限。"""

    below: float
    decision: int
    delivery: int
    writing: int


class FigureCap(BaseModel):
    """图数达成率低于 below 时的分数上限。"""

    below: float
    visuals: int


class ScoringConfig(BaseModel):
    """评分上限，按 below 从小到大排列，命中第一个即用。"""

    text_caps: list[TextCap]
    figure_caps: list[FigureCap]


class RetentionConfig(BaseModel):
    """对象存储保留期（天）：到期由存储服务自动删除。Word、图、草稿、报告长期保留。"""

    log_days: int = Field(gt=0)
    image_cache_days: int = Field(gt=0)


class AppConfig(BaseModel):
    """全部业务参数。"""

    length: LengthConfig
    figures: FigureConfig
    writing: WritingConfig
    context: ContextConfig
    lessons: LessonsConfig
    diagnose: DiagnoseConfig
    scoring: ScoringConfig
    retention: RetentionConfig


def load_config(path: Path = DEFAULT_PATH) -> AppConfig:
    """读取并校验业务参数。

    Args:
        path: YAML 文件路径。

    Returns:
        校验通过的参数。
    """
    return AppConfig.model_validate(yaml.safe_load(path.read_text()))


@cache
def default_config() -> AppConfig:
    """默认参数（进程内只读一次）。供迁移期的旧模块使用，新代码应显式传参。"""
    return load_config()
