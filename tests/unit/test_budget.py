"""费用与预算：单价折算、账本记费、超预算熔断、续跑累计、历史预估。不花钱。"""

import json

import pytest
from structlog.testing import capture_logs

from presales.domain.pricing import TokenPrice, call_cost, estimate_run
from presales.runtime.budget import BudgetExceededError, BudgetMeter, Limits, MemoryDailySpend
from presales.runtime.sessions import Ledger

PRICE = TokenPrice(input=6.0, cache_read=1.2, output=30.0)
TOKENS = {"input": 100_000, "cache_read": 200_000, "output": 10_000}  # 0.6 + 0.24 + 0.3 = 1.14 元


def _meter(per_run=5.0, per_day=20.0, spent=0.0, daily=None):
    return BudgetMeter((PRICE, 0.3), Limits(per_run, per_day), daily or MemoryDailySpend(), spent)


def test_call_cost_prices_cached_input_separately():
    assert call_cost(PRICE, TOKENS) == pytest.approx(1.14)
    assert call_cost(PRICE, {}) == 0


def test_estimate_adds_text_and_images():
    guess = estimate_run(20000, 0.062, 10, 0.3, basis="测试")
    assert (guess.text_yuan, guess.image_yuan, guess.total_yuan) == (1.24, 3.0, 4.24)


def test_ledger_records_cost_then_halts_when_over_budget(tmp_path):
    ledger = Ledger(tmp_path, _meter(per_run=2.0))
    ledger.record(call="写-1", role="writer", tokens=TOKENS, replayed=False)
    with pytest.raises(BudgetExceededError, match="单轮预算"):
        ledger.record(call="写-2", role="writer", tokens=TOKENS, replayed=False)

    rows = [json.loads(line) for line in ledger.path.read_text().splitlines()]
    assert [r["cost"] for r in rows] == [pytest.approx(1.14)] * 2, "超预算那次也照常记账"
    assert ledger.spent() == pytest.approx(2.28)


def test_replayed_calls_are_free(tmp_path):
    ledger = Ledger(tmp_path, _meter(per_run=0.01))
    ledger.record(call="回放", role="writer", tokens=TOKENS, replayed=True)
    assert ledger.spent() == 0


def test_daily_limit_is_shared_across_runs(tmp_path):
    daily = MemoryDailySpend(start=19.5)
    ledger = Ledger(tmp_path, _meter(daily=daily))
    with pytest.raises(BudgetExceededError, match="当天预算"):
        ledger.record(call="写-1", role="writer", tokens=TOKENS, replayed=False)


def test_resumed_run_counts_what_it_already_spent(tmp_path):
    Ledger(tmp_path, _meter()).record(call="写-1", role="writer", tokens=TOKENS, replayed=False)
    spent = Ledger(tmp_path).spent()
    resumed = Ledger(tmp_path, _meter(per_run=2.0, spent=spent))
    with pytest.raises(BudgetExceededError):
        resumed.record(call="写-2", role="writer", tokens=TOKENS, replayed=False)


def test_budget_error_is_not_a_runtime_error():
    """插图会捕获 RuntimeError 并重试；预算错误绝不能被当成“再试一次”。"""
    assert not issubclass(BudgetExceededError, (RuntimeError, ValueError))


def test_each_call_is_logged_with_cost(tmp_path):
    with capture_logs() as logs:
        Ledger(tmp_path, _meter()).record(call="写-1", role="writer", tokens=TOKENS, replayed=False)
    assert logs[0]["event"] == "model_call"
    assert logs[0]["cost"] == pytest.approx(1.14)


def test_image_that_would_cross_the_budget_is_never_started(tmp_path):
    from presales.pipeline.stages import _metered

    calls = []
    meter = _meter(per_run=0.5)
    ledger = Ledger(tmp_path, meter)
    generate = _metered(
        lambda prompt: calls.append(prompt) or (b"img", {"model": "m"}), ledger, meter
    )

    assert generate("图一") == (b"img", {"model": "m"})
    with pytest.raises(BudgetExceededError, match="未发起"):
        generate("图二")
    assert calls == ["图一"], "放不下就不调用生图接口，一分钱也不花"
    rows = [json.loads(line) for line in ledger.path.read_text().splitlines()]
    assert [(r["role"], r["cost"]) for r in rows] == [("image", 0.3)]


def test_concurrent_images_reserve_against_each_other():
    meter = _meter(per_run=0.7)
    meter.reserve(0.3)
    meter.reserve(0.3)
    with pytest.raises(BudgetExceededError):
        meter.reserve(0.3)  # 0.9 > 0.7：前两张还没生完，第三张也不能发起
    meter.release(0.3)
    meter.reserve(0.3)
    assert meter.reserved == pytest.approx(0.6)


def test_paid_image_is_kept_even_when_its_charge_crosses_the_limit(tmp_path):
    from presales.pipeline.stages import _metered

    daily = MemoryDailySpend()
    meter = _meter(per_run=1.0, daily=daily)
    ledger = Ledger(tmp_path, meter)
    generate = _metered(lambda prompt: (b"img", {"model": "m"}), ledger, meter)
    # 占位时还放得下；生成期间别的调用把钱花了，记账这一笔越过上限
    meter.reserve(0.0)

    def slow_generator(prompt):
        meter.spent = 0.9
        return b"paid", {"model": "m"}

    generate = _metered(slow_generator, ledger, meter)
    assert generate("图") == (b"paid", {"model": "m"}), "钱已经花了，图必须交还"
    with pytest.raises(BudgetExceededError):
        generate("下一张")


def test_image_call_names_continue_across_attempts(tmp_path):
    from presales.pipeline.stages import _metered

    first = Ledger(tmp_path, _meter())
    _metered(lambda p: (b"i", {}), first, first.meter)("图")
    second = Ledger(tmp_path, _meter(spent=first.spent()))
    _metered(lambda p: (b"i", {}), second, second.meter)("图")
    rows = [json.loads(line) for line in second.path.read_text().splitlines()]
    assert [r["call"] for r in rows] == ["生图-1", "生图-2"]
