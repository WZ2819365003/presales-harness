"""可用的文本模型。API Key 不在这里，由 Mac mini 持有。"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ModelSpec:
    """一个文本模型的标识。"""

    label: str
    model_id: str
    base_url: str
    key_env: str


MODELS: dict[str, ModelSpec] = {
    "doubao": ModelSpec(
        "豆包 Seed 2.1 Pro",
        "doubao-seed-2-1-pro-260915",
        "https://ark.cn-beijing.volces.com/api/v3",
        "ARK_API_KEY",
    ),
    "deepseek": ModelSpec(
        "DeepSeek V4 Pro", "deepseek-v4-pro", "https://api.deepseek.com", "DEEPSEEK_API_KEY"
    ),
}
