#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""check_layout._policy 的返回元组一致性回归（C12）。

病因：`_policy()` 在项目 `配置/项目配置.json` 不存在、或存在但 JSON 损坏时都
`return _DEFAULT_KEEP, _DEFAULT_LIMIT`——一个 2 元组；而调用方
`KEEP_MAX, KEEP_MIN, SIZE_LIMIT_MB = _policy()` 按 3 元组解包，两条分支都会
触发 ValueError。且这行解包写在模块顶层（import 期求值），落在
`if __name__ == "__main__":` 里那道 try/except 之外，异常直接冒泡，
退出码被 Python 默认成 1——不是闸协议（`assets/contracts/闸协议.md`）
要求的「未捕获异常一律归一为 2」。

修复后语义分两条：
- 配置缺失：不是错误，静默给缺省值（与"配置存在但未写 `备份保留策略`"相同），
  `check_layout` 不抛异常，退出码由其余目录检查结果决定（0 或 1）。
- 配置存在但 JSON 损坏：是执行环境损坏，`_policy()` 不再吞掉解析异常，
  异常经由已移入 `main()` 的调用点冒泡，被顶层 try/except 归一成退出码 2。

用 `as_current_project` 夹具切当前项目（conftest 的单一入口），不自己碰
`.current_project`——子进程读盘上的指针，进程内调用吃 monkeypatch 过的
`DATA_ROOT`，两条路都由夹具管，用例结束逐字节还原。
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "lib" / "scripts"
sys.path.insert(0, str(SCRIPTS))
import check_layout as L  # noqa: E402


def _run_check_layout() -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(SCRIPTS / "check_layout.py")],
                          capture_output=True, text=True, cwd=ROOT)


def test_missing_config_does_not_raise_and_exits_0_or_1(as_current_project):
    """①无 项目配置.json：不抛异常，退出码 ∈ {0,1}（按其余目录检查结果）。"""
    cfg = as_current_project / "配置" / "项目配置.json"
    assert cfg.exists(), "夹具应先自带一份合法配置"
    cfg.unlink()
    r = _run_check_layout()
    assert r.returncode in (0, 1), (
        f"缺配置不应触发未捕获异常/退出码 2，实际 {r.returncode}：\n"
        f"stdout: {r.stdout[-500:]}\nstderr: {r.stderr[-500:]}")
    assert "Traceback" not in r.stderr, f"缺配置不应抛出未捕获异常：{r.stderr[-500:]}"


def test_corrupt_config_json_exits_2(as_current_project):
    """②项目配置.json 是坏 JSON：退出码归一为 2（闸协议：执行错误一律返 2）。"""
    cfg = as_current_project / "配置" / "项目配置.json"
    cfg.write_text("{ 这不是合法 JSON ,,,", encoding="utf-8")
    r = _run_check_layout()
    assert r.returncode == 2, (
        f"配置损坏应归一为退出码 2，实际 {r.returncode}：\n"
        f"stdout: {r.stdout[-500:]}\nstderr: {r.stderr[-500:]}")


def test_normal_config_behavior_unchanged(as_current_project):
    """③正常配置：行为不变——不抛异常，退出码仍由其余目录检查结果决定（0 或 1）。"""
    cfg = as_current_project / "配置" / "项目配置.json"
    assert cfg.exists()
    r = _run_check_layout()
    assert r.returncode in (0, 1), (
        f"正常配置不应退出码 2，实际 {r.returncode}：\n"
        f"stdout: {r.stdout[-500:]}\nstderr: {r.stderr[-500:]}")
    assert "Traceback" not in r.stderr


def test_policy_always_returns_a_3_tuple(as_current_project):
    """直接单测 `_policy()`：配置缺失/存在两条路径都必须回同形 3 元组。"""
    cfg = as_current_project / "配置" / "项目配置.json"

    result = L._policy()
    assert isinstance(result, tuple) and len(result) == 3

    cfg.unlink()
    result = L._policy()
    assert isinstance(result, tuple) and len(result) == 3
    assert result == (L._DEFAULT_KEEP, min(L._DEFAULT_KEEP, 1), L._DEFAULT_LIMIT)
