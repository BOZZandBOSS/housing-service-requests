from fastapi.testclient import TestClient

from app.config import Settings


def test_home_page(monkeypatch):
    monkeypatch.delenv("APP_NAME", raising=False)
    monkeypatch.delenv("APP_DEBUG", raising=False)
    monkeypatch.setattr("app.config.Settings", lambda: Settings(_env_file=None))
    from app.main import app

    def no_database():
        raise AssertionError("Главная страница не должна обращаться к БД")

    monkeypatch.setattr("app.database.get_session_factory", no_database)
    with TestClient(app) as client:
        response = client.get("/")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    assert "<h1>Заявки в жилищную службу</h1>" in response.text
    assert (
        "Сообщайте о проблемах в доме и следите за выполнением заявок." in response.text
    )
    assert 'href="/login"' in response.text
    assert "/static/styles.css" in response.text


def test_health_without_login_or_database(monkeypatch):
    from app.main import app

    def no_database():
        raise AssertionError("Проверка связи не должна обращаться к БД")

    monkeypatch.setattr("app.database.get_session_factory", no_database)
    with TestClient(app) as client:
        response = client.get("/api/health", follow_redirects=False)

    assert response.status_code == 200
    assert response.json() == {"service": "housing-service-requests", "status": "ok"}
    assert "set-cookie" not in response.headers


def test_missing_page_has_html_and_json_responses():
    from app.main import app

    with TestClient(app) as client:
        page = client.get("/missing", headers={"Accept": "text/html"})
        assert page.status_code == 404
        assert "<h1>Страница не найдена</h1>" in page.text
        assert page.headers["vary"] == "Accept"
        assert client.get("/missing").json() == {"detail": "Not Found"}
