"""费用计算（纯逻辑）：按价目表把 token 和图片张数折成人民币，以及按历史单价预估一轮。

价目表在 config/default.yaml 的 pricing 里，单位是“元 / 百万 token”和“元 / 张”。
OpenCode 报的 input 是未命中缓存的输入，cache_read 是命中缓存的输入，两者分开计价。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

_MILLION = 1_000_000


@dataclass(frozen=True)
class TokenPrice:
    """一个模型的单价（元 / 百万 token）。"""

    input: float
    cache_read: float
    output: float


def call_cost(price: TokenPrice, tokens: Mapping[str, int]) -> float:
    """一次调用的费用（元）。

    Args:
        price: 单价。
        tokens: OpenCode 报的用量：input（未命中缓存）、cache_read、output。

    Returns:
        费用，保留 6 位小数。
    """
    total = (
        tokens.get("input", 0) * price.input
        + tokens.get("cache_read", 0) * price.cache_read
        + tokens.get("output", 0) * price.output
    )
    return round(total / _MILLION, 6)


@dataclass(frozen=True)
class Estimate:
    """一轮的费用预估。basis 说明依据，给人看。"""

    text_yuan: float
    image_yuan: float
    basis: str

    @property
    def total_yuan(self) -> float:
        """合计。"""
        return round(self.text_yuan + self.image_yuan, 2)


def estimate_run(  # noqa: PLR0913 - 预估本来就要这几个量，打包成对象反而难读
    length: int,
    yuan_per_kchar: float,
    new_images: int,
    image_price: float,
    *,
    basis: str,
) -> Estimate:
    """预估一轮的费用。

    Args:
        length: 目标篇幅（汉字）。
        yuan_per_kchar: 每千字的文字费用（来自历史运行或兜底值）。
        new_images: 预计要新生成的图片张数（缓存命中的不算）。
        image_price: 每张图的价格。
        basis: 预估依据。

    Returns:
        预估结果。
    """
    return Estimate(
        round(length / 1000 * yuan_per_kchar, 2), round(new_images * image_price, 2), basis
    )
