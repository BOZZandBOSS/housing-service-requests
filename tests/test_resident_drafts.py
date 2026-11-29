import re
from datetime import UTC, datetime, timedelta
from html import escape

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, func, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.auth import create_session, digest
from app.database import get_db
from app.main import app
from app.map_addresses import MAP_ADDRESSES
from app.models import (
    AuthSession,
    Base,
    RequestHistory,
    RequestStatus,
    Role,
    ServiceRequest,
    User,
)


@pytest.fixture
def client():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    with factory.begin() as db:
        db.add_all(
            [
                User(id=1, login="alice", password_hash="unused", role=Role.RESIDENT),
                User(id=2, login="eve", password_hash="unused", role=Role.RESIDENT),
                User(id=3, login="bob", password_hash="unused", role=Role.DISPATCHER),
            ]
        )

    def override():
        with factory() as db:
            yield db

    app.dependency_overrides[get_db] = override
    try:
        with TestClient(app) as test_client:
            yield test_client, factory
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


@pytest.fixture
def draft_id(client):
    _, factory = client
    with factory.begin() as db:
        draft = ServiceRequest(
            resident_id=1,
            location="Подъезд 1",
            description="Течёт труба",
            created_at=datetime(2026, 1, 1, tzinfo=UTC),
            updated_at=datetime(2026, 1, 1, tzinfo=UTC),
        )
        db.add(draft)
        db.flush()
        return draft.id


def draft_snapshot(factory, request_id):
    with factory() as db:
        row = db.get(ServiceRequest, request_id)
        return (
            row.resident_id,
            row.status,
            row.location,
            row.description,
            row.created_at,
            row.updated_at,
            row.executor_id,
            row.closing_comment,
        )


def sign_in(c, factory, user_id=1):
    with factory.begin() as db:
        user = db.get(User, user_id) if user_id is not None else None
        session, token = create_session(db, user)
        csrf_token = session.csrf_token
    c.cookies.clear()
    c.cookies.set("session", token)
    return csrf_token


def csrf(response):
    return re.search(r'name="csrf_token" value="([^"]+)"', response.text).group(1)


def draft_count(factory):
    with factory() as db:
        return db.scalar(select(func.count()).select_from(ServiceRequest))


def test_create_persists_trimmed_draft_and_ignores_privileged_fields(client):
    c, factory = client
    token = sign_in(c, factory)
    response = c.post(
        "/resident/requests",
        data={
            "csrf_token": token,
            "location": "  Подъезд 1  ",
            "description": "\nТечёт труба\t",
            "resident_id": "2",
            "status": "closed",
            "executor_id": "123",
        },
        follow_redirects=False,
    )
    assert response.status_code == 303
    with factory() as db:
        saved = db.scalar(select(ServiceRequest))
        assert saved.resident_id == 1
        assert saved.status == RequestStatus.DRAFT
        assert saved.executor_id is None
        assert saved.location == "Подъезд 1"
        assert saved.description == "Течёт труба"
        detail_url = f"/resident/requests/{saved.id}"
    assert response.headers["location"] == detail_url
    detail = c.get(detail_url)
    assert detail.status_code == 200
    assert "Подъезд 1" in detail.text and "Течёт труба" in detail.text
    assert csrf(detail) == token
    assert detail.context["service_request"].resident_id == 1


def test_map_address_is_resolved_on_server_and_seen_by_both_roles(client):
    c, factory = client
    token = sign_in(c, factory)
    first_id, second_id = list(MAP_ADDRESSES)[:2]
    first, second = MAP_ADDRESSES[first_id], MAP_ADDRESSES[second_id]
    created = c.post(
        "/resident/requests",
        data={
            "csrf_token": token,
            "description": "Течёт труба",
            "map_address_id": first_id,
            "map_address": "Подменённый адрес",
            "latitude": "10",
            "longitude": "20",
        },
        follow_redirects=False,
    )
    assert created.status_code == 303
    url = created.headers["location"]
    request_id = int(url.rsplit("/", 1)[1])
    with factory() as db:
        saved = db.get(ServiceRequest, request_id)
        assert saved.location == ""
        assert saved.map_address_id == first_id
        assert saved.map_address == first.address
        assert (saved.latitude, saved.longitude) == (first.latitude, first.longitude)
    assert first.address in c.get(url).text
    form = c.get(f"{url}/edit")
    assert form.context["map_address_id"] == first_id
    assert (
        f'value="{first_id}" data-latitude="{first.latitude}" '
        f'data-longitude="{first.longitude}" selected' in form.text
    )

    updated = c.post(
        f"{url}/edit",
        data={
            "csrf_token": token,
            "description": "Течёт труба",
            "location": "  Подъезд 1, этаж 3  ",
            "map_address_id": second_id,
        },
        follow_redirects=False,
    )
    assert updated.status_code == 303
    with factory() as db:
        saved = db.get(ServiceRequest, request_id)
        assert saved.map_address_id == second_id
        assert saved.map_address == second.address
        assert (saved.latitude, saved.longitude) == (second.latitude, second.longitude)
    display = f"{second.address}, Подъезд 1, этаж 3"
    assert display in c.get(url).text
    assert display in c.get("/resident").text
    assert c.post(f"{url}/submit", data={"csrf_token": token}).status_code == 200
    sign_in(c, factory, 3)
    assert display in c.get(f"/dispatcher/requests/{request_id}").text
    assert display in c.get("/dispatcher").text


def test_edit_preserves_selection_on_validation_error_and_allows_manual_address(
    client, draft_id
):
    c, factory = client
    token = sign_in(c, factory)
    url = f"/resident/requests/{draft_id}/edit"
    address_id = next(iter(MAP_ADDRESSES))
    data = {
        "csrf_token": token,
        "description": "Течёт труба",
        "location": "Подъезд 3",
        "map_address_id": address_id,
    }
    legacy_form = c.get(url)
    assert legacy_form.context["location"] == "Подъезд 1"
    assert legacy_form.context["map_address_id"] is None
    invalid = c.post(url, data={**data, "description": ""})
    assert invalid.status_code == 422
    assert invalid.context["map_address_id"] == address_id
    assert re.search(rf'<option value="{address_id}"[^>]+ selected>', invalid.text)
    assert c.post(url, data=data, follow_redirects=False).status_code == 303

    manual = "Санкт-Петербург, другой дом, подъезд 3"
    updated = c.post(
        url,
        data={**data, "location": manual, "map_address_id": ""},
        follow_redirects=False,
    )
    assert updated.status_code == 303
    assert manual in c.get(updated.headers["location"]).text
    with factory() as db:
        saved = db.get(ServiceRequest, draft_id)
        assert saved.location == manual
        assert saved.map_address_id is None and saved.map_address is None
        assert saved.latitude is None and saved.longitude is None


@pytest.mark.parametrize("marker_id", ["unknown", "\x00", "x" * 5000])
def test_invalid_map_marker_does_not_create_or_change_request(
    client, draft_id, marker_id
):
    c, factory = client
    token = sign_in(c, factory)
    before = draft_snapshot(factory, draft_id)
    for url in ("/resident/requests", f"/resident/requests/{draft_id}/edit"):
        invalid = c.post(
            url,
            data={
                "csrf_token": token,
                "description": "Течёт труба",
                "location": "Подменённое место",
                "map_address_id": marker_id,
            },
        )
        assert invalid.status_code == 422
        assert invalid.context["errors"].keys() == {"map_address_id"}
        assert "map-address-error" in invalid.text
    assert draft_count(factory) == 1
    assert draft_snapshot(factory, draft_id) == before
    with factory() as db:
        saved = db.get(ServiceRequest, draft_id)
        assert saved.map_address_id is None and saved.map_address is None
        assert saved.latitude is None and saved.longitude is None


def test_empty_list_and_form_get_do_not_create_requests(client):
    c, factory = client
    token = sign_in(c, factory)
    page = c.get("/resident")
    assert page.status_code == 200
    assert page.context["service_requests"] == []
    assert "/resident/requests/new" in page.text
    for _ in range(2):
        form = c.get("/resident/requests/new")
        assert form.status_code == 200
        assert csrf(form) == token
        assert form.context["location"] == form.context["description"] == ""
        assert form.context["errors"] == {}
    assert draft_count(factory) == 0


def test_list_own_requests_all_statuses_newest_first_and_detail_access(client):
    c, factory = client
    sign_in(c, factory)
    earlier = datetime(2026, 1, 1, tzinfo=UTC)
    later = earlier + timedelta(days=1)
    with factory.begin() as db:
        for row_id, owner, status, created in [
            (1, 1, RequestStatus.DRAFT, earlier),
            (2, 1, RequestStatus.DRAFT, later),
            (3, 1, RequestStatus.DRAFT, later),
            (4, 2, RequestStatus.DRAFT, later),
            (5, 1, RequestStatus.NEW, later),
            (6, 1, RequestStatus.IN_PROGRESS, later),
            (7, 1, RequestStatus.CLOSED, later),
        ]:
            db.add(
                ServiceRequest(
                    id=row_id,
                    resident_id=owner,
                    location=f"Место {row_id}",
                    description=f"Описание {row_id}",
                    status=status,
                    created_at=created,
                )
            )
    page = c.get("/resident")
    assert page.status_code == 200
    assert [row.id for row in page.context["service_requests"]] == [7, 6, 5, 3, 2, 1]
    assert page.text.index("Место 3") < page.text.index("Место 2")
    assert page.text.index("Место 2") < page.text.index("Место 1")
    for row_id in (1, 2, 3, 5, 6, 7):
        assert f"/resident/requests/{row_id}" in page.text
        assert c.get(f"/resident/requests/{row_id}").status_code == 200
    for row_id in (4, 999):
        assert f"Место {row_id}" not in page.text
        assert c.get(f"/resident/requests/{row_id}").status_code == 404


@pytest.mark.parametrize("identity", ["anonymous", "guest", "expired", "dispatcher"])
def test_all_routes_require_active_resident_session(client, draft_id, identity):
    c, factory = client
    before = draft_snapshot(factory, draft_id)
    token = ""
    if identity != "anonymous":
        token = sign_in(
            c, factory, {"guest": None, "expired": 1, "dispatcher": 3}[identity]
        )
    if identity == "expired":
        with factory.begin() as db:
            db.scalar(
                select(AuthSession).where(
                    AuthSession.token_digest == digest(c.cookies["session"])
                )
            ).expires_at = datetime.now(UTC) - timedelta(seconds=1)
    for method, route in [
        ("GET", "/resident"),
        ("GET", "/resident/requests/new"),
        ("GET", "/resident/requests/1"),
        ("POST", "/resident/requests"),
        ("GET", f"/resident/requests/{draft_id}/edit"),
        ("POST", f"/resident/requests/{draft_id}/edit"),
        ("POST", f"/resident/requests/{draft_id}/submit"),
    ]:
        response = c.request(
            method,
            route,
            data={"csrf_token": token, "location": "Место", "description": "Течь"},
            follow_redirects=False,
        )
        assert response.status_code == (403 if identity == "dispatcher" else 303)
        if identity != "dispatcher":
            assert response.headers["location"] == "/login"
    assert draft_count(factory) == 1
    assert draft_snapshot(factory, draft_id) == before


def test_creation_rejects_missing_invalid_and_other_session_csrf(client):
    c, factory = client
    token = sign_in(c, factory)
    with TestClient(app) as other:
        other_token = sign_in(other, factory, 2)
    for invalid in (None, "", "invalid", "ä" * 43, other_token):
        data = {"location": "Место", "description": "Течь"}
        if invalid is not None:
            data["csrf_token"] = invalid
        assert c.post("/resident/requests", data=data).status_code == 403
    assert draft_count(factory) == 0
    assert csrf(c.get("/resident/requests/new")) == token


@pytest.mark.parametrize(
    "location,description,error_fields",
    [
        ("", "", {"location", "description"}),
        (" \t\n", " \n\t", {"location", "description"}),
        ("я" * 256, "Описание", {"location"}),
        ("Место", "я" * 10001, {"description"}),
        ("\x00", "Описание", {"location"}),
        ("\x00Место", "Описание", {"location"}),
        ("Ме\x00сто", "Описание", {"location"}),
        ("Место\x00", "Описание", {"location"}),
        ("Место", "\x00", {"description"}),
        ("Место", "\x00Описание", {"description"}),
        ("Место", "Опи\x00сание", {"description"}),
        ("Место", "Описание\x00", {"description"}),
        ("Место\x00", "Описание\x00", {"location", "description"}),
    ],
)
@pytest.mark.parametrize("operation", ["create", "edit"])
def test_invalid_form_preserves_values_and_does_not_save(
    client,
    draft_id,
    reject_nul_sql_parameters,
    location,
    description,
    error_fields,
    operation,
):
    c, factory = client
    token = sign_in(c, factory)
    before = draft_snapshot(factory, draft_id)
    url = (
        "/resident/requests"
        if operation == "create"
        else f"/resident/requests/{draft_id}/edit"
    )
    response = c.post(
        url,
        data={"csrf_token": token, "location": location, "description": description},
    )
    assert response.status_code == 422
    assert response.context["location"] == location
    assert response.context["description"] == description
    assert set(response.context["errors"]) == error_fields
    for message in response.context["errors"].values():
        assert message in response.text
    for field, value in (("location", location), ("description", description)):
        if "\x00" in value:
            assert "нулевой символ" in response.context["errors"][field]
    assert csrf(response) == token
    assert draft_count(factory) == 1
    assert draft_snapshot(factory, draft_id) == before
    if operation == "edit":
        assert response.context["edit_id"] == draft_id
        assert f'action="{url}"' in response.text


@pytest.mark.parametrize("location,description", [("я", "я"), ("я" * 255, "я" * 10000)])
def test_valid_boundaries_count_characters_after_trimming(
    client, location, description
):
    c, factory = client
    token = sign_in(c, factory)
    response = c.post(
        "/resident/requests",
        data={
            "csrf_token": token,
            "location": f" {location}\n",
            "description": f"\t{description} ",
        },
        follow_redirects=False,
    )
    assert response.status_code == 303
    with factory() as db:
        row = db.scalar(select(ServiceRequest))
        assert row.location == location and row.description == description


def test_form_and_saved_data_escape_html(client):
    c, factory = client
    token = sign_in(c, factory)
    location = '<script>alert("location")</script>'
    description = '</textarea><script>alert("description")</script>'
    invalid = c.post(
        "/resident/requests",
        data={"csrf_token": token, "location": location, "description": ""},
    )
    assert invalid.status_code == 422
    assert location not in invalid.text
    assert "&lt;script&gt;" in invalid.text
    invalid_description = c.post(
        "/resident/requests",
        data={"csrf_token": token, "location": "", "description": description},
    )
    assert invalid_description.status_code == 422
    assert description not in invalid_description.text
    assert "&lt;/textarea&gt;" in invalid_description.text
    created = c.post(
        "/resident/requests",
        data={"csrf_token": token, "location": location, "description": description},
        follow_redirects=False,
    )
    assert created.status_code == 303
    for page in (c.get("/resident"), c.get(created.headers["location"])):
        assert page.status_code == 200
        assert location not in page.text and description not in page.text
        # Jinja escapes quotes as numeric entities, so check the tag boundaries.
        assert escape("<script>") in page.text
    with factory() as db:
        row = db.scalar(select(ServiceRequest))
        assert row.location == location and row.description == description


def test_edit_prefills_current_values_and_cancel_keeps_database(client, draft_id):
    c, factory = client
    token = sign_in(c, factory)
    before = draft_snapshot(factory, draft_id)
    detail_url = f"/resident/requests/{draft_id}"
    edit_url = f"{detail_url}/edit"
    assert f'href="{edit_url}"' in c.get(detail_url).text
    for _ in range(2):
        form = c.get(edit_url)
        assert form.status_code == 200
        assert csrf(form) == token
        assert form.context["location"] == before[2]
        assert form.context["description"] == before[3]
        assert form.context["errors"] == {}
        assert f'action="{edit_url}"' in form.text
        assert f'href="{detail_url}">Отмена</a>' in form.text
    assert c.get(detail_url).status_code == 200
    assert draft_snapshot(factory, draft_id) == before
    assert draft_count(factory) == 1


@pytest.mark.parametrize("location,description", [("я", "я"), ("я" * 255, "я" * 10000)])
def test_edit_saves_existing_draft_and_ignores_privileged_fields(
    client, draft_id, location, description
):
    c, factory = client
    token = sign_in(c, factory)
    before = draft_snapshot(factory, draft_id)
    response = c.post(
        f"/resident/requests/{draft_id}/edit",
        data={
            "csrf_token": token,
            "location": f" {location}\n",
            "description": f"\t{description} ",
            "id": "999",
            "resident_id": "2",
            "status": "closed",
            "executor_id": "123",
            "closing_comment": "Подмена",
            "updated_at": "2000-01-01",
        },
        follow_redirects=False,
    )
    assert response.status_code == 303
    assert response.headers["location"] == f"/resident/requests/{draft_id}"
    after = draft_snapshot(factory, draft_id)
    assert after[:2] == before[:2]
    assert after[2:4] == (location, description)
    assert after[4] == before[4]
    assert after[5] > before[5]
    assert after[6:] == before[6:]
    assert draft_count(factory) == 1
    # Обновлённый текст читается из новой сессии БД и после повторного входа.
    sign_in(c, factory)
    for page in (c.get(response.headers["location"]), c.get("/resident")):
        assert location in page.text
    assert description in c.get(response.headers["location"]).text


@pytest.mark.parametrize("status", list(RequestStatus))
def test_edit_rechecks_owner_and_current_status(client, draft_id, status):
    c, factory = client
    token = sign_in(c, factory)
    url = f"/resident/requests/{draft_id}/edit"
    assert c.get(url).status_code == 200
    with factory.begin() as db:
        row = db.get(ServiceRequest, draft_id)
        row.status = status
        if status == RequestStatus.DRAFT:
            row.resident_id = 2
    before = draft_snapshot(factory, draft_id)
    for request_id in (draft_id, 999):
        url = f"/resident/requests/{request_id}/edit"
        assert c.get(url).status_code == 404
        response = c.post(
            url,
            data={"csrf_token": token, "location": "Новое", "description": "Текст"},
        )
        assert response.status_code == 404
        assert before[2] not in response.text and before[3] not in response.text
    assert draft_snapshot(factory, draft_id) == before
    assert draft_count(factory) == 1


def test_edit_rejects_invalid_and_other_session_csrf(client, draft_id):
    c, factory = client
    token = sign_in(c, factory)
    before = draft_snapshot(factory, draft_id)
    with TestClient(app) as other:
        other_token = sign_in(other, factory, 2)
    for invalid in (None, "", "invalid", "ä" * 43, other_token):
        data = {"location": "Новое", "description": "Текст"}
        if invalid is not None:
            data["csrf_token"] = invalid
        assert (
            c.post(f"/resident/requests/{draft_id}/edit", data=data).status_code == 403
        )
    assert draft_snapshot(factory, draft_id) == before
    assert csrf(c.get(f"/resident/requests/{draft_id}/edit")) == token


def test_edited_html_is_escaped_in_form_card_and_list(client, draft_id):
    c, factory = client
    token = sign_in(c, factory)
    location = '"><script>alert(1)</script>'
    description = "</textarea><script>alert(2)</script>\nВторая строка"
    url = f"/resident/requests/{draft_id}/edit"
    response = c.post(
        url,
        data={"csrf_token": token, "location": location, "description": description},
        follow_redirects=False,
    )
    assert response.status_code == 303
    for page in (c.get(url), c.get(response.headers["location"]), c.get("/resident")):
        assert page.status_code == 200
        assert location not in page.text and description not in page.text
        assert "&lt;script&gt;" in page.text
    invalid = c.post(
        url, data={"csrf_token": token, "location": "", "description": description}
    )
    assert invalid.status_code == 422
    assert description not in invalid.text
    assert "&lt;/textarea&gt;" in invalid.text
    with factory() as db:
        row = db.get(ServiceRequest, draft_id)
        assert row.location == location and row.description == description


def test_submit_persists_status_and_history_and_prevents_editing(client, draft_id):
    c, factory = client
    token = sign_in(c, factory)
    before = draft_snapshot(factory, draft_id)
    url = f"/resident/requests/{draft_id}"
    assert "История пока пуста" in c.get(url).text
    response = c.post(
        f"{url}/submit",
        data={
            "csrf_token": token,
            "resident_id": "2",
            "actor_id": "3",
            "status": "closed",
            "location": "Подмена",
            "description": "Подмена",
            "comment": "Подмена",
        },
        follow_redirects=False,
    )
    assert response.status_code == 303
    assert response.headers["location"] == url
    after = draft_snapshot(factory, draft_id)
    assert after[0] == before[0]
    assert after[1] == RequestStatus.NEW
    assert after[2:5] == before[2:5]
    assert after[5] > before[5]
    assert after[6:] == before[6:]
    with factory() as db:
        entry = db.scalar(select(RequestHistory))
        assert entry.request_id == draft_id
        assert entry.actor_id == 1
        assert entry.previous_status == RequestStatus.DRAFT
        assert entry.new_status == RequestStatus.NEW
        assert entry.created_at == after[5]
        assert entry.comment is None
        history_id = entry.id
    # Новый вход подтверждает, что карточка читается из сохранённых данных.
    token = sign_in(c, factory)
    page = c.get(url)
    assert page.status_code == 200
    assert "Новая" in page.text and "Черновик → Новая" in page.text
    assert "alice" in page.text and "UTC" in page.text
    assert [entry.id for entry in page.context["history"]] == [history_id]
    assert f"{url}/submit" not in page.text and f"{url}/edit" not in page.text
    assert c.get(f"{url}/edit").status_code == 404
    assert (
        c.post(
            f"{url}/edit",
            data={"csrf_token": token, "location": "Другое", "description": "Другое"},
        ).status_code
        == 404
    )
    assert draft_snapshot(factory, draft_id) == after
    listing = c.get("/resident")
    assert "Новая" in listing.text and url in listing.text


@pytest.mark.parametrize(
    "status", [RequestStatus.NEW, RequestStatus.IN_PROGRESS, RequestStatus.CLOSED]
)
def test_repeated_submit_does_not_duplicate_history_or_reset_status(
    client, draft_id, status
):
    c, factory = client
    token = sign_in(c, factory)
    url = f"/resident/requests/{draft_id}/submit"
    assert c.post(url, data={"csrf_token": token}).status_code == 200
    with factory.begin() as db:
        db.get(ServiceRequest, draft_id).status = status
    before = draft_snapshot(factory, draft_id)
    for _ in range(2):
        response = c.post(url, data={"csrf_token": token}, follow_redirects=False)
        assert response.status_code == 303
    assert draft_snapshot(factory, draft_id) == before
    with factory() as db:
        assert db.scalar(select(func.count()).select_from(RequestHistory)) == 1


def test_submit_between_edit_read_and_save_prevents_text_changes(
    client, draft_id, monkeypatch
):
    c, factory = client
    token = sign_in(c, factory)
    before = draft_snapshot(factory, draft_id)
    url = f"/resident/requests/{draft_id}"
    with TestClient(app) as other:
        other_token = sign_in(other, factory)

        def submit_before_validation(location, description, map_address_id):
            assert (
                other.post(
                    f"{url}/submit", data={"csrf_token": other_token}
                ).status_code
                == 200
            )
            return {}

        monkeypatch.setattr("app.main.draft_form_errors", submit_before_validation)
        response = c.post(
            f"{url}/edit",
            data={"csrf_token": token, "location": "Подмена", "description": "Подмена"},
        )
    assert response.status_code == 404
    after = draft_snapshot(factory, draft_id)
    assert after[1] == RequestStatus.NEW
    assert after[2:5] == before[2:5]
    with factory() as db:
        assert db.scalar(select(func.count()).select_from(RequestHistory)) == 1


def test_submit_rejects_foreign_missing_and_invalid_csrf(client, draft_id):
    c, factory = client
    own_token = sign_in(c, factory)
    url = f"/resident/requests/{draft_id}/submit"
    before = draft_snapshot(factory, draft_id)
    other_token = sign_in(c, factory, 2)
    for request_id in (draft_id, 999):
        response = c.post(
            f"/resident/requests/{request_id}/submit", data={"csrf_token": other_token}
        )
        assert response.status_code == 404
        assert before[2] not in response.text and before[3] not in response.text
    own_token = sign_in(c, factory)
    for invalid in (None, "", "invalid", "ä" * 43, other_token):
        data = {} if invalid is None else {"csrf_token": invalid}
        assert c.post(url, data=data).status_code == 403
    # GET не отправляет заявку, действующий токен не меняется.
    assert c.get(url).status_code == 405
    assert csrf(c.get(f"/resident/requests/{draft_id}")) == own_token
    assert draft_snapshot(factory, draft_id) == before
    with factory() as db:
        assert db.scalar(select(func.count()).select_from(RequestHistory)) == 0


@pytest.mark.parametrize("failure_point", ["before_insert", "after_insert"])
def test_submit_rolls_back_status_and_history_on_write_failure(
    client, draft_id, monkeypatch, failure_point
):
    c, factory = client
    token = sign_in(c, factory)
    before = draft_snapshot(factory, draft_id)
    # Проверяем обработчик вместе с настоящей зависимостью get_db и её rollback.
    app.dependency_overrides.pop(get_db)
    monkeypatch.setattr("app.database.get_session_factory", lambda: factory)

    def fail(mapper, connection, target):
        assert (
            connection.scalar(
                select(ServiceRequest.status).where(ServiceRequest.id == draft_id)
            )
            == RequestStatus.NEW
        )
        raise RuntimeError("history write failed")

    event.listen(RequestHistory, failure_point, fail)
    try:
        with pytest.raises(RuntimeError, match="history write failed"):
            c.post(f"/resident/requests/{draft_id}/submit", data={"csrf_token": token})
    finally:
        event.remove(RequestHistory, failure_point, fail)
    assert draft_snapshot(factory, draft_id) == before
    with factory() as db:
        assert db.scalar(select(func.count()).select_from(RequestHistory)) == 0
    assert (
        c.post(
            f"/resident/requests/{draft_id}/submit", data={"csrf_token": token}
        ).status_code
        == 200
    )


def test_history_is_ordered_escaped_and_visible_only_to_owner(client, draft_id):
    c, factory = client
    sign_in(c, factory)
    earlier = datetime(2026, 11, 1, tzinfo=UTC)
    later = earlier + timedelta(hours=1)
    with factory.begin() as db:
        db.get(ServiceRequest, draft_id).status = RequestStatus.CLOSED
        db.get(User, 3).login = "<script>dispatcher</script>"
        for entry_id, previous, new, created, actor, comment in [
            (
                3,
                RequestStatus.IN_PROGRESS,
                RequestStatus.CLOSED,
                later,
                3,
                "<script>Итог</script>\nГотово",
            ),
            (2, RequestStatus.NEW, RequestStatus.IN_PROGRESS, later, 3, None),
            (1, RequestStatus.DRAFT, RequestStatus.NEW, earlier, 1, None),
        ]:
            db.add(
                RequestHistory(
                    id=entry_id,
                    request_id=draft_id,
                    actor_id=actor,
                    previous_status=previous,
                    new_status=new,
                    created_at=created,
                    comment=comment,
                )
            )
    page = c.get(f"/resident/requests/{draft_id}")
    assert page.status_code == 200
    assert [entry.id for entry in page.context["history"]] == [1, 2, 3]
    assert "01.11.2026 01:00 UTC" in page.text
    assert "Черновик → Новая" in page.text
    assert "Новая → В работе" in page.text
    assert "В работе → Закрыта" in page.text
    assert "&lt;script&gt;Итог&lt;/script&gt;\nГотово" in page.text
    assert "&lt;script&gt;dispatcher&lt;/script&gt;" in page.text
    assert "<script>" not in page.text
    for identity, expected in [(2, 404), (3, 403)]:
        sign_in(c, factory, identity)
        denied = c.get(f"/resident/requests/{draft_id}")
        assert denied.status_code == expected
        assert "Итог" not in denied.text
