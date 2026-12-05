import json

import httpx2
import pytest

from app.config import Settings
from app.ollama import OllamaError, review_request

DETAILS = {
    "address": "ул. Тестовая, д. 1",
    "location": "Подъезд 2",
    "description": "Течь",
}


def reply(content, *, done=True, done_reason="stop"):
    return httpx2.Response(
        200,
        json={
            "message": {"content": content},
            "done": done,
            "done_reason": done_reason,
        },
        request=httpx2.Request("POST", "http://127.0.0.1:11434/api/chat"),
    )


def test_review_sends_only_draft_text_and_uses_structured_output(monkeypatch):
    def post(url, *, json, timeout, trust_env):
        assert url == "http://127.0.0.1:11434/api/chat"
        assert timeout == 7 and not trust_env
        assert json["model"] == "test-model" and not json["stream"]
        assert set(json["format"]["required"]) == {"enough_info", "questions"}
        system, user = json["messages"]
        assert system["role"] == "system"
        assert user["role"] == "user"
        assert user["content"] == expected_details
        return reply('{"enough_info":false,"questions":[" Где течь? "]}')

    expected_details = json.dumps(
        {
            "адрес с карты": DETAILS["address"],
            "местоположение": DETAILS["location"],
            "описание": DETAILS["description"],
        },
        ensure_ascii=False,
    )
    monkeypatch.setattr("app.ollama.httpx2.post", post)
    result = review_request(
        Settings(ollama_model="test-model", ollama_timeout=7), **DETAILS
    )
    assert not result.enough_info and result.questions == ["Где течь?"]


@pytest.mark.parametrize(
    "result",
    [
        reply("не JSON"),
        reply('{"enough_info":"true","questions":[]}'),
        reply('{"enough_info":false,"questions":[]}'),
        reply('{"enough_info":true,"questions":["Уточните место"]}'),
        reply('{"enough_info":false,"questions":[" "]}'),
        reply('{"enough_info":false,"questions":["\\u0000"]}'),
        reply('{"enough_info":true,"questions":[]}', done=False),
        reply('{"enough_info":true,"questions":[]}', done_reason="length"),
        httpx2.Response(503, request=httpx2.Request("POST", "http://localhost")),
    ],
)
def test_invalid_model_reply_is_unavailable(monkeypatch, result):
    monkeypatch.setattr("app.ollama.httpx2.post", lambda *args, **kwargs: result)
    with pytest.raises(OllamaError):
        review_request(Settings(), **DETAILS)


def test_ollama_timeout_is_unavailable(monkeypatch):
    def timeout(*args, **kwargs):
        raise httpx2.ReadTimeout("server timeout")

    monkeypatch.setattr("app.ollama.httpx2.post", timeout)
    with pytest.raises(OllamaError):
        review_request(Settings(), **DETAILS)
