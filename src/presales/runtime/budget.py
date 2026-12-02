"""预算熔断：每次真实调用后记账，单轮或当天累计超过上限就抛 BudgetExceededError。

- 已经发生的调用照常记账（钱已经花了），抛错只是阻止下一次调用。
- 回放调用不花钱，记 0 元。
- 当天累计跨运行共享：生产用 Redis 计数器，测试用内存版。
"""

from __future__ import annotations

import threading
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Protocol

from presales.domain.pricing import TokenPrice, call_cost


class BudgetExceededError(Exception):
    """超出预算。

    故意不继承 RuntimeError / ValueError：插图、规划等处会捕获这两类错误并重试，
    预算错误绝不能被当成“再试一次”。
    """


class DailySpend(Protocol):
    """当天累计花费（跨运行共享）。"""

    def add(self, yuan: float) -> float:
        """累加并返回当天累计。"""
        ...


class MemoryDailySpend:
    """进程内的当天累计，测试或没有 Redis 时用。"""

    def __init__(self, start: float = 0.0) -> None:
        """从 start 开始累计。"""
        self.total = start
        self._lock = threading.Lock()

    def add(self, yuan: float) -> float:
        """累加。"""
        with self._lock:
            self.total += yuan
            return self.total


@dataclass(frozen=True)
class Limits:
    """预算上限（元）。"""

    per_run: float
    per_day: float


class BudgetMeter:
    """一轮运行的计费表。线程安全：两批写作和插图是并行的。"""

    def __init__(
        self,
        prices: tuple[TokenPrice, float],
        limits: Limits,
        daily: DailySpend,
        spent: float = 0.0,
    ) -> None:
        """创建计费表。

        Args:
            prices: (文字模型单价, 每张图价格)。
            limits: 预算上限。
            daily: 当天累计。
            spent: 本轮之前已花（续跑时从账本累加）。
        """
        self.token_price, self.image_price = prices
        self.limits = limits
        self.daily = daily
        self.spent = spent
        self.reserved = 0.0
        self._lock = threading.Lock()

    def reserve(self, yuan: float) -> None:
        """发起一次已知价格的调用（生图）之前先占住这笔钱：放不下就不发起，一分钱也不花。

        并发的几张图各自占位，所以不会出现“检查时都还没超、生完一起超”的情况。

        Raises:
            BudgetExceededError: 加上这笔（和其他已占住的）会超过上限。
        """
        with self._lock:
            after = round(self.spent + self.reserved + yuan, 6)
            if after > self.limits.per_run:
                raise BudgetExceededError(
                    f"本轮已花约 {self.spent:.2f} 元，再生成一张图（{yuan:.2f} 元）"
                    f"会超过单轮预算 {self.limits.per_run:.2f} 元，未发起"
                )
            today = self.daily.add(0.0) + self.reserved + yuan
            if today > self.limits.per_day:
                raise BudgetExceededError(
                    f"今天已花约 {today - yuan:.2f} 元，再生成一张图会超过当天预算 "
                    f"{self.limits.per_day:.2f} 元，未发起"
                )
            self.reserved = round(self.reserved + yuan, 6)

    def release(self, yuan: float) -> None:
        """释放占位（调用结束后，无论成败；真实费用另由 charge 记账）。"""
        with self._lock:
            self.reserved = max(0.0, round(self.reserved - yuan, 6))

    def price_call(self, tokens: Mapping[str, int]) -> float:
        """一次文字调用的费用（不记账）。"""
        return call_cost(self.token_price, tokens)

    def charge(self, yuan: float) -> None:
        """记一笔已经发生的费用；超出上限就抛错，阻止后续调用。

        Raises:
            BudgetExceededError: 本轮或当天累计超过上限。
        """
        with self._lock:
            self.spent = round(self.spent + yuan, 6)
            today = self.daily.add(yuan)
            if self.spent > self.limits.per_run:
                raise BudgetExceededError(
                    f"本轮已花约 {self.spent:.2f} 元，超过单轮预算 {self.limits.per_run:.2f} 元"
                )
            if today > self.limits.per_day:
                raise BudgetExceededError(
                    f"今天已花约 {today:.2f} 元，超过当天预算 {self.limits.per_day:.2f} 元"
                )
