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
