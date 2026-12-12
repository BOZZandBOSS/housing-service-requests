from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.auth import create_session
from app.main import app
from app.models import (
    Attachment,
    AuthSession,
    Base,
    Executor,
    RequestStatus,
    Role,
    ServiceRequest,
    User,
)

API = "/api/resident/requests"


@pytest.fixture
def client(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'requests.db'}")
    Base.metadata.create_all(engine)
    factory = sessionmaker(engine)
    monkeypatch.setattr("app.database.get_session_factory", lambda: factory)
    with factory.begin() as db:
        db.add_all(
            [
                User(id=1, login="alice", role=Role.RESIDENT, password_hash="unused"),
                User(id=2, login="eve", role=Role.RESIDENT, password_hash="unused"),
                User(id=3, login="bob", role=Role.DISPATCHER, password_hash="unused"),
                Executor(id=1, name="Петров", specialization="Электрик"),
            ]
        )
    with TestClient(app) as c:
        yield c, factory
    engine.dispose()


def sign_in(c, factory, user_id):
    with factory.begin() as db:
        session, cookie = create_session(db, db.get(User, user_id))
        csrf = session.csrf_token
    c.cookies.clear()
    c.cookies.set("session", cookie)
    return csrf


def test_list_only_own_sorted_by_creation_and_id(client):
    c, factory = client
    sign_in(c, factory, 1)
    assert c.get(API).json() == {"requests": []}
    now = datetime.now(UTC)
    with factory.begin() as db:
        for number, owner, date in [
            (4, 1, now - timedelta(days=1)),
            (3, 1, now),
            (1, 1, now),
            (2, 2, now),
        ]:
            db.add(
                ServiceRequest(
                    id=number,
                    resident_id=owner,
                    location=f"Этаж {number}",
                    description="Нет света",
                    created_at=date,
                )
            )
    result = c.get(API, params={"resident_id": 2})
    assert result.headers["cache-control"] == "no-store"
    assert result.json()["requests"] == [
        {"id": n, "status": "draft", "display_location": f"Этаж {n}"} for n in (3, 1, 4)
    ]


@pytest.mark.parametrize("status", list(RequestStatus))
def test_foreign_request_indistinguishable_from_missing(client, status):
    c, factory = client
    with factory.begin() as db:
        db.add(
            ServiceRequest(
                resident_id=2, location="Лифт", description="Чужая", status=status
            )
        )
    sign_in(c, factory, 1)
    assert c.get(API).json()["requests"] == []
    for number in (1, 2):
        response = c.get(f"{API}/{number}")
        assert response.status_code == 404
        assert response.json() == {"detail": "Заявка не найдена"}


@pytest.mark.parametrize("path", [API, f"{API}/1"])
def test_requires_active_resident_session(client, path):
    c, factory = client
    assert c.get(path).status_code == 401
    c.get("/api/session")
    assert c.get(path).status_code == 401
    sign_in(c, factory, 3)
    assert c.get(path).status_code == 403
    sign_in(c, factory, 1)
    with factory.begin() as db:
        row = db.scalar(select(AuthSession).where(AuthSession.user_id == 1))
        row.expires_at = datetime.now(UTC) - timedelta(minutes=1)
    assert c.get(path).status_code == 401


def test_web_draft_and_dispatcher_updates_visible_in_api(client, approve_ai):
    c, factory = client
    csrf = sign_in(c, factory, 1)
    form = {
        "csrf_token": csrf,
        "location": "Подъезд 2",
        "map_address_id": "pulkovskaya-6k1",
        "description": "Не горит лампа",
    }
    created = c.post("/resident/requests", data=form, follow_redirects=False)
    assert created.headers["location"] == "/resident/requests/1"
    with factory.begin() as db:
        db.get(ServiceRequest, 1).created_at = datetime(2026, 1, 1, 9, 30, tzinfo=UTC)
        db.add(
            Attachment(
                request_id=1,
                filename="свет.jpg",
                storage_key="secret",
                size=4,
                media_type="image/jpeg",
            )
        )
    path = f"{API}/1"
    response = c.get(path)
    assert response.headers["cache-control"] == "no-store"
    assert response.json() == {
        "id": 1,
        "status": "draft",
        "display_location": "Санкт-Петербург, Пулковская ул., 6 к. 1, Подъезд 2",
        "description": "Не горит лампа",
        "created_at": "2026-01-01T09:30:00Z",
        "executor": None,
        "closing_comment": None,
        "attachments": [{"id": 1, "filename": "свет.jpg"}],
        "history": [],
    }
    approve_ai(c, 1, csrf)
    c.post("/resident/requests/1/submit", data={"csrf_token": csrf})
    assert c.get(path).json()["status"] == "new"
    with TestClient(app) as dispatcher:
        token = sign_in(dispatcher, factory, 3)
        dispatcher.post(
            "/dispatcher/requests/1/start", data={"csrf_token": token, "executor_id": 1}
        )
        progress = c.get(path).json()
        assert progress["status"] == "in_progress"
        assert progress["executor"] == {"name": "Петров", "specialization": "Электрик"}
        dispatcher.post(
            "/dispatcher/requests/1/close",
            data={"csrf_token": token, "closing_comment": "Лампу заменили"},
        )
    assert c.get(API).json()["requests"][0]["status"] == "closed"
    detail = c.get(path).json()
    assert detail["status"] == "closed"
    assert detail["closing_comment"] == "Лампу заменили"
    events = detail["history"]
    dates = [event["created_at"] for event in events]
    assert dates == sorted(dates) and all(date.endswith("Z") for date in dates)
    assert [
        (e["actor"], e["previous_status"], e["new_status"], e["comment"])
        for e in events
    ] == [
        ("alice", "draft", "new", None),
        ("bob", "new", "in_progress", "Назначен исполнитель: Петров."),
        ("bob", "in_progress", "closed", "Лампу заменили"),
    ]
