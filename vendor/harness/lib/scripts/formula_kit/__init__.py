#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""公式模块：三个 harness（专利 / 售前 / 投标）共用的一份公式判据。

来源与设计见 `公式模块/README.md`：判据层原样承自通用专利 Harness 的公式四件，
本包只改三处——**统一输入层**（corpus）、**协议适配**（protocol）、
**去掉对各 harness 私有模块的依赖**（原来依赖 hooks 插件包、_paths、load_config）。

    from formula_kit import corpus, sanity, syntax, numeric, protocol

    c = corpus.build(["草稿/05.md"])
    findings = sanity.check(c, strictness="strict")
    code = protocol.exit_code(findings, "three")
"""
from __future__ import annotations

__all__ = ["corpus", "sanity", "syntax", "numeric", "protocol", "__version__"]

from pathlib import Path


def _read_version() -> str:
    for p in (Path(__file__).resolve().parent / "VERSION",
              Path(__file__).resolve().parent.parent / "VERSION"):
        if p.exists():
            return p.read_text(encoding="utf-8").strip().split("\n")[0].strip()
    return "0.0.0"


__version__ = _read_version()
