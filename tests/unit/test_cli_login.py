"""命令行登录：令牌文件只有自己能读；没登录时花钱的命令直接拦下。"""

from __future__ import annotations

import stat

import pytest

from presales import cli
from presales.cli import credentials


def test_saved_token_is_private_and_env_token_wins(tmp_path, monkeypatch):
    path = tmp_path / "creds.json"
    credentials.save(credentials.Credentials("http://127.0.0.1:1", "psc_abc"), path)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    monkeypatch.delenv("PRESALES_TOKEN", raising=False)
    assert credentials.load("http://x", path).token == "psc_abc"  # noqa: S105
    monkeypatch.setenv("PRESALES_TOKEN", "psc_env")
    assert credentials.load("http://x", path) == credentials.Credentials("http://x", "psc_env")
    assert credentials.forget(path) and not path.exists()


def test_paid_commands_refuse_without_login(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("PRESALES_TOKEN", raising=False)
    monkeypatch.setattr(credentials, "CONFIG", tmp_path / "none.json")
    monkeypatch.setattr(credentials.require, "__defaults__", (tmp_path / "none.json",))
    assert cli.main(["score", "RUN-X"]) == 1
    assert "presales login" in capsys.readouterr().err


@pytest.mark.parametrize("command", ["doctor", "login", "user", "db", "serve", "worker"])
def test_server_side_commands_do_not_need_login(command):
    assert command in cli.NO_LOGIN


def test_about_needs_no_login_and_falls_back_offline(capsys, monkeypatch, tmp_path):
    from presales.cli import credentials, revise

    monkeypatch.setattr(credentials, "CONFIG", tmp_path / "none.json")
    monkeypatch.setattr(credentials, "load", lambda api, path=None: None)
    settings = type("S", (), {"api_url": "http://127.0.0.1:9"})()  # 没人监听：用本机这份
    assert revise.about(type("A", (), {"json": False})(), settings) == 0  # type: ignore[arg-type]
    assert "改稿" in capsys.readouterr().out


def test_edit_plan_is_printed_section_by_section():
    from presales.cli.revise import _plan_text

    item = {"节": "51", "动作": "改写", "要求": "投资按 100 万", "必做": True}
    text = _plan_text({"意见": "投资改为 100 万", "摘要": "改测算", "改动": [item], "删除": ["33"]})
    assert "51 改写（必做）：投资按 100 万" in text and "33 删除" in text
