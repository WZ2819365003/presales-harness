"""可观测性：结构化日志（structlog）与调用链跨度（OpenTelemetry）。

- 日志：每条一行 JSON，自动带上 contextvars 里绑定的运行编号、阶段。
- 跨度：每个阶段、每次模型调用一个跨度，属性按 OpenTelemetry GenAI 约定（gen_ai.*，实验状态）。
  默认不导出（零开销）；配置 PRESALES_TRACE_FILE 时写到本地文件，以后接 Langfuse 换导出器即可。
"""

from __future__ import annotations

import logging
import sys
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, ExitStack, contextmanager
from pathlib import Path
from typing import Any, TextIO

import structlog
from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import ConsoleSpanExporter, SimpleSpanProcessor

from presales.settings import Settings

tracer = trace.get_tracer("presales")
log = structlog.get_logger("presales")
_TRACE_OUT: list[TextIO] = []


@contextmanager
def optional_observer[T](factory: Callable[[], AbstractContextManager[T]]) -> Iterator[T | None]:
    """观察器装配或清理失败时降级；业务代码自己的异常仍按原路径传播。"""
    cleanup = ExitStack()
    try:
        observer = cleanup.enter_context(factory())
    except Exception:  # noqa: BLE001 - 观察器不可用时业务照常执行
        log.warning("observer_attach_failed")
        observer = None
    try:
        yield observer
    finally:
        try:
            cleanup.close()
        except Exception:  # noqa: BLE001 - 清理失败不得覆盖原业务异常
            log.warning("observer_detach_failed")


def configure(settings: Settings, service: str) -> None:
    """进程启动时调用一次：配置日志格式和跨度导出。

    Args:
        settings: 运行配置（log_json、trace_file）。
        service: 服务名，如 presales-worker、presales-api。
    """
    renderer: Any = (
        structlog.processors.JSONRenderer(ensure_ascii=False)
        if settings.log_json
        else structlog.dev.ConsoleRenderer()
    )
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso"),
            renderer,
        ],
        wrapper_class=structlog.make_filtering_bound_logger(logging.INFO),
        logger_factory=structlog.PrintLoggerFactory(sys.stdout),
        cache_logger_on_first_use=True,
    )
    if settings.trace_file is not None:
        enable_trace_file(settings.trace_file, service)


def enable_trace_file(path: Path, service: str) -> None:
    """把跨度逐条写进本地文件（每条一段 JSON）。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    out = path.open("a", encoding="utf-8")
    _TRACE_OUT.append(out)
    provider = TracerProvider(resource=Resource.create({"service.name": service}))
    provider.add_span_processor(SimpleSpanProcessor(ConsoleSpanExporter(out=out)))
    trace.set_tracer_provider(provider)


def bind_run(**fields: Any) -> None:
    """把运行编号、阶段等绑到当前上下文，之后的日志自动带上。"""
    structlog.contextvars.bind_contextvars(**fields)


def clear_run() -> None:
    """清掉当前上下文绑定。"""
    structlog.contextvars.clear_contextvars()
