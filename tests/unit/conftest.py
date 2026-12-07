"""单元测试公共设置：输入把关的“问模型”一步一律不真调接口。"""

import pytest

from presales.service import input_gate


@pytest.fixture(autouse=True)
def _no_model_screening(monkeypatch):
    monkeypatch.setattr(input_gate, "ask_model", lambda text: None)
