"""本机模型网关的防护：不调用 Mac mini，不花钱。"""

import urllib.error
import urllib.request
from unittest import mock

import pytest

from presales.llm import gateway, mini_bridge


@pytest.fixture
def running():
    with (
        mock.patch.object(mini_bridge, "probe", return_value={"doubao": True, "deepseek": True}),
        gateway.serve_gateway() as gw,
    ):
        yield gw


def _post(gw, path, headers):
    base = gw.url.rsplit("/model", 1)[0]
    request = urllib.request.Request(  # noqa: S310 - 只访问本机网关
        base + path, data=b'{"model":"x"}', headers={"Content-Type": "application/json", **headers}
    )
    try:
        return urllib.request.urlopen(request, timeout=5).status  # noqa: S310
    except urllib.error.HTTPError as error:
        return error.code


def test_rejects_missing_token(running):
    assert _post(running, "/model/deepseek/chat/completions", {}) == 401


def test_rejects_unknown_route(running):
    auth = {"Authorization": "Bearer " + running.token}
    assert _post(running, "/model/other/chat/completions", auth) == 404


def test_rejects_model_not_allowed(running):
    auth = {"Authorization": "Bearer " + running.token}
    assert _post(running, "/model/deepseek/chat/completions", auth) == 400


def test_refuses_to_start_without_both_models():
    with (
        mock.patch.object(mini_bridge, "probe", return_value={"doubao": True, "deepseek": False}),
        pytest.raises(mini_bridge.MiniBridgeError),
        gateway.serve_gateway(),
    ):
        pass
