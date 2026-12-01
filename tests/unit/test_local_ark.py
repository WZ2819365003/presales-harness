import base64
import io
import json
from email.message import Message
from unittest.mock import Mock

from presales.llm import local_ark, mini_bridge
from presales.llm.models import MODELS


class FakeResponse(io.BytesIO):
    status = 200

    def __init__(self, payload, content_type):
        super().__init__(payload)
        self.headers = Message()
        self.headers["Content-Type"] = content_type
        self.headers["X-Request-ID"] = "fake-request"


def test_plan_provider_uses_local_credentials_for_text_and_image(monkeypatch):
    label = "test-placeholder"
    ark = local_ark.LocalArk(local_ark.PLAN_URL, label)
    intercepted = []
    image = b"fake image bytes"

    def open_fake(request, *, timeout):
        assert timeout > 0
        assert request.get_header("Authorization") == f"Bearer {label}"
        assert request.data is not None
        data = json.loads(request.data)
        intercepted.append((request.full_url, data))
        if request.full_url.endswith("/chat/completions"):
            assert data["model"] == "doubao-seed-2.1-pro"
            return FakeResponse(b"data: [DONE]\n\n", "text/event-stream")
        assert data["model"] == "doubao-seedream-5.0-pro"
        assert data["response_format"] == "b64_json"
        data = {"model": data["model"], "data": [{"b64_json": base64.b64encode(image).decode()}]}
        return FakeResponse(json.dumps(data).encode(), "application/json")

    monkeypatch.setattr(local_ark._HTTP, "open", open_fake)
    handler = Mock()
    handler.server.server_port = 8765
    body = json.dumps({"model": MODELS["doubao"].model_id, "stream": True}).encode()
    handler.headers = {
        "Authorization": "Bearer fake-gateway",
        "Host": "127.0.0.1:8765",
        "Content-Length": str(len(body)),
    }
    handler.rfile = io.BytesIO(body)
    handler.wfile = io.BytesIO()
    mini_bridge.forward(
        handler, "doubao", MODELS["doubao"].model_id, "fake-gateway", upstream=ark.forward
    )
    assert handler.wfile.getvalue() == b"data: [DONE]\n\n"
    data, meta = ark.generate_image("图像提示词")
    assert data == image
    assert meta["request_id"] == "fake-request"
    assert [url for url, _ in intercepted] == [
        local_ark.PLAN_URL + "/chat/completions",
        local_ark.PLAN_URL + "/images/generations",
    ]
