"""输入把关：闲聊不入库，只提示；带附件放行；模型说不是需求也拦。"""

from fastapi.testclient import TestClient
from tests.support.auth import sign_in
from tests.support.runs import make_deps

from presales.service import input_gate
from presales.service.api import Services, create_app
from presales.service.bus import MemoryBus


def test_rules_block_chitchat_and_pass_files():
    for text in ["你好吗？", "  hello!! ", "在吗", "哈哈哈哈", "测试123", "", "嗯"]:
        verdict = input_gate.by_rules(text, has_files=False)
        assert verdict is not None and not verdict.ok, text
    assert input_gate.by_rules("abc", has_files=False).ok is False  # 太短
    assert input_gate.by_rules("你好", has_files=True).ok
    assert input_gate.by_rules("某医院 HIS 系统改造，需要技术方案", has_files=False) is None


def test_model_says_no(monkeypatch):
    refuse = input_gate.Verdict(ok=False, message="不是需求", by="model")
    monkeypatch.setattr(input_gate, "ask_model", lambda text: refuse)
    assert not input_gate.screen("帮我写一首关于春天的诗吧", has_files=False).ok
    monkeypatch.setattr(input_gate, "ask_model", lambda text: None)
    assert input_gate.screen("帮我写一首关于春天的诗吧", has_files=False).ok  # 模型不可用：放行


def test_blocked_input_is_not_saved(tmp_path):
    deps = make_deps(tmp_path)
    client = sign_in(TestClient(create_app(Services(deps, MemoryBus(), lambda run_id: None))), deps)
    response = client.post("/api/intakes", data={"text": "你好吗？"})
    assert response.status_code == 422
    assert "售前项目需求" in response.json()["detail"]
    intakes = deps.settings.intakes_dir
    assert not intakes.exists() or not any(intakes.iterdir())
