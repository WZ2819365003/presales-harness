#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""D1 锚点标尺脚本回归。

三件事：
  ① 两份认可稿各自量自己：8 项对自身锚点必须全部达标（同一份 docx，
     `docx_case_ingest.parse_docx()` 是纯函数，现跑一遍与已入库的 `结构.json`
     逐字段一致，ratio 应为 1.0，天然 ≥0.7）。
  ② 走命令行入口同样成立（覆盖 argparse/打印路径，不只测内部函数）。
  ③ 对 `conftest.mini_project` 渲染出的小 docx（近乎空的正文，无图无表）
     跑一遍：断言不崩、恒 exit 0——这类项目大多数指标会"偏离"，但那是
     判定该有的结果，不是脚本的错误。

两份认可稿的原始 docx 不在案例资源库内（案例库只存 `结构.json` 等派生产物），
仍留在 `projects/` 下；本机没有时跳过而不是判红，避免把"文件搬家"误判成
"脚本坏了"。
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "lib" / "scripts"
sys.path.insert(0, str(SCRIPTS))
import measure_against_anchor as M  # noqa: E402

JIANGXI_DOCX = (ROOT / "projects" / "20260728_某综合能源综合能源" / "输出"
                / "某综合能源配售电有限公司综合能源管理平台建设解决方案V3.docx")
BAOTOU_DOCX = ROOT / "projects" / "20260805_某铝业分区电价预测" / "输入" / "tpyrced_某铝业分区电价预测实施方案（详细）V4.docx"   # 2026-10-02 认可稿原件移入项目目录

ANCHOR_DOCS = [
    pytest.param(JIANGXI_DOCX, M.ANCHOR_JIANGXI, id="某省V3-决策型"),
    pytest.param(BAOTOU_DOCX, M.ANCHOR_BAOTOU, id="某市V4-实施型"),
]


# ── ① 自比：内部函数 ────────────────────────────────────────────────────
@pytest.mark.parametrize("docx_path,case_id", ANCHOR_DOCS)
def test_self_comparison_all_pass(docx_path: Path, case_id: str):
    if not docx_path.exists():
        pytest.skip(f"认可稿原始 docx 不在本机：{docx_path}")
    target = M.compute_metrics(M.DCI.parse_docx(docx_path))
    anchor = M.compute_metrics(M._case_document(case_id))
    verdicts = M.judge(target, anchor)
    failed = {k: v for k, v in verdicts.items() if not v["ok"]}
    assert not failed, f"{case_id} 自比未全部达标：{failed}"
    # 顺带断言真是 1.0×，不只是"过线"——同一份文件量自己不该有任何漂移。
    for name, v in verdicts.items():
        if v["ratio"] is not None:
            assert v["ratio"] == pytest.approx(1.0, abs=1e-9), \
                f"{case_id}.{name} 自比 ratio={v['ratio']}，不是精确 1.0"


# ── ② 自比：命令行入口 ──────────────────────────────────────────────────
@pytest.mark.parametrize("docx_path,case_id", ANCHOR_DOCS)
def test_cli_self_comparison(docx_path: Path, case_id: str):
    if not docx_path.exists():
        pytest.skip(f"认可稿原始 docx 不在本机：{docx_path}")
    r = subprocess.run(
        [sys.executable, str(SCRIPTS / "measure_against_anchor.py"), str(docx_path),
         "--anchor", case_id],
        capture_output=True, text=True,
    )
    assert r.returncode == 0, r.stdout + r.stderr
    assert "达标 8/8" in r.stdout, r.stdout
    assert "只做验收报告，不阻断" in r.stdout


@pytest.mark.parametrize("docx_path,case_id", ANCHOR_DOCS)
def test_cli_json_output(docx_path: Path, case_id: str):
    if not docx_path.exists():
        pytest.skip(f"认可稿原始 docx 不在本机：{docx_path}")
    r = subprocess.run(
        [sys.executable, str(SCRIPTS / "measure_against_anchor.py"), str(docx_path),
         "--anchor", case_id, "--json"],
        capture_output=True, text=True,
    )
    assert r.returncode == 0, r.stdout + r.stderr
    d = json.loads(r.stdout)
    assert d["判定锚点"] == case_id
    assert all(v["ok"] for v in d["判定"].values()), d["判定"]


# ── ③ 空项目渲染出的小 docx：跑不崩 ──────────────────────────────────────
def _gen(cwd: Path) -> subprocess.CompletedProcess:
    return subprocess.run(["node", str(SCRIPTS / "generate_docx.js"), "all"],
                          capture_output=True, text=True, cwd=str(cwd))


def test_mini_project_does_not_crash(as_current_project):
    """最小项目（无图无表）渲染出的 docx：脚本不崩，恒 exit 0，指标多半偏离。"""
    r = _gen(ROOT)
    assert r.returncode == 0, f"最小项目应能正常出件：{r.stdout[-500:]}{r.stderr[-300:]}"
    staged = as_current_project / "中间件" / "待发布" / "最小项目.docx"
    assert staged.exists()

    out = subprocess.run(
        [sys.executable, str(SCRIPTS / "measure_against_anchor.py"), str(staged),
         "--project", str(as_current_project)],
        capture_output=True, text=True,
    )
    assert out.returncode == 0, out.stdout + out.stderr
    assert "只做验收报告，不阻断" in out.stdout
    # 决策型骨架、无图无表：判定锚点应能按 框架类型 自动选到某省。
    assert "决策型" in out.stdout

    # --json 同样不崩，且是合法 JSON。
    out_json = subprocess.run(
        [sys.executable, str(SCRIPTS / "measure_against_anchor.py"), str(staged),
         "--project", str(as_current_project), "--json"],
        capture_output=True, text=True,
    )
    assert out_json.returncode == 0, out_json.stdout + out_json.stderr
    d = json.loads(out_json.stdout)
    assert d["判定锚点"] == M.ANCHOR_JIANGXI


# ── 执行错误（非判定结果）仍应返 2 ───────────────────────────────────────
def test_missing_file_is_execution_error():
    r = subprocess.run(
        [sys.executable, str(SCRIPTS / "measure_against_anchor.py"), "/不存在/路径.docx"],
        capture_output=True, text=True,
    )
    assert r.returncode == 2


def test_unknown_anchor_case_id_is_execution_error(as_current_project):
    r = _gen(ROOT)
    assert r.returncode == 0
    staged = as_current_project / "中间件" / "待发布" / "最小项目.docx"
    r = subprocess.run(
        [sys.executable, str(SCRIPTS / "measure_against_anchor.py"), str(staged),
         "--anchor", "不存在的案例"],
        capture_output=True, text=True,
    )
    assert r.returncode == 2


def test_no_args_prints_usage_and_errors():
    r = subprocess.run([sys.executable, str(SCRIPTS / "measure_against_anchor.py")],
                       capture_output=True, text=True)
    assert r.returncode == 2


# ── 无 --project / --anchor 时只对照不判定 ──────────────────────────────
@pytest.mark.parametrize("docx_path,_case_id", ANCHOR_DOCS)
def test_bare_docx_without_anchor_has_no_verdict(docx_path: Path, _case_id: str):
    if not docx_path.exists():
        pytest.skip(f"认可稿原始 docx 不在本机：{docx_path}")
    r = subprocess.run(
        [sys.executable, str(SCRIPTS / "measure_against_anchor.py"), str(docx_path)],
        capture_output=True, text=True,
    )
    assert r.returncode == 0, r.stdout + r.stderr
    assert "不出判定" in r.stdout
