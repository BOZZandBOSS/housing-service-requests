import pytest
from sqlalchemy import event
from sqlalchemy.engine import Engine

from app.ollama import ReviewResult


@pytest.fixture
def approve_ai(monkeypatch):
    monkeypatch.setattr(
        "app.ollama.review_request",
        lambda settings, **details: ReviewResult(enough_info=True, questions=[]),
    )

    def check_draft(client, request_id, csrf_token):
        response = client.post(
            f"/resident/requests/{request_id}/check-ai",
            data={"csrf_token": csrf_token},
            follow_redirects=False,
        )
        assert response.status_code == 303

    return check_draft


@pytest.fixture
def reject_nul_sql_parameters():
    """SQLite допускает NUL, поэтому отдельно запрещаем его в SQL-параметрах."""

    def check_parameters(conn, cursor, statement, parameters, context, executemany):
        rows = parameters if executemany else [parameters]
        for row in rows:
            values = row.values() if isinstance(row, dict) else row
            for value in values:
                if isinstance(value, str):
                    assert "\x00" not in value, "Нулевой символ передан в БД"

    event.listen(Engine, "before_cursor_execute", check_parameters)
    try:
        yield
    finally:
        event.remove(Engine, "before_cursor_execute", check_parameters)
