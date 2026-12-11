"""Полный сценарий приложения на временной PostgreSQL 17."""

import json
import re
import subprocess
from base64 import b64decode
from datetime import timedelta
from time import monotonic, sleep

import httpx2
import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.exc import OperationalError

from app import cleanup_sessions, main
from app.auth import create_session, hash_password
from app.config import DemoSettings, Settings
from app.database import get_engine, get_session_factory
from app.map_addresses import MAP_ADDRESSES
from app.models import AICheckStatus, AuthSession, RequestStatus, Role, User, utc_now
from app.seed_demo import seed_demo
from app.seed_executors import seed_executors

USER = "housing_check"
DB_PASSWORD = "temporary-postgres-check"
DEMO_PASSWORD = "temporary-demo-check"
MAP_ID = "pulkovskaya-6k1"
INCOMPLETE = "Нужен ремонт."
COMPLETE = "На лестничной площадке второго этажа не горит свет."
MANUAL_ADDRESS = "ул. Примерная, д. 10, подъезд 2"
QUESTION = "Что именно сломалось?"
CLOSING_COMMENT = "Светильник заменили."
PHOTO = b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMB"
    "AgEAAAAASUVORK5CYII="
)


def docker(*args, timeout=30):
    return subprocess.run(
        ["docker", *args],
        check=True,
        stdout=subprocess.PIPE,
        text=True,
        timeout=timeout,
    ).stdout.strip()


@pytest.fixture(scope="module")
def postgres_port():
    # Отдельный контейнер и порт, без Compose и тома рабочей БД.
    container = docker(
        "run",
        "--detach",
        "--rm",
        "--tmpfs",
        "/var/lib/postgresql/data",
        "--publish",
        "127.0.0.1::5432",
        "--env",
        f"POSTGRES_USER={USER}",
        "--env",
        f"POSTGRES_PASSWORD={DB_PASSWORD}",
        "postgres:17",
        timeout=180,
    )
    try:
        yield docker("port", container, "5432/tcp").rsplit(":", 1)[1]
    finally:
        docker("stop", container)


@pytest.fixture
def postgres(postgres_port, monkeypatch, tmp_path):
    for name, value in {
        "POSTGRES_HOST": "127.0.0.1",
        "POSTGRES_PORT": postgres_port,
        "POSTGRES_USER": USER,
        "POSTGRES_DB": USER,
        "POSTGRES_PASSWORD": DB_PASSWORD,
    }.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(
        main,
        "settings",
        Settings(
            _env_file=None,
            attachments_dir=tmp_path / "uploads",
            session_cookie_secure=False,
        ),
    )
    get_session_factory.cache_clear()
    get_engine.cache_clear()
    engine = get_engine()
    try:
        deadline = monotonic() + 30
        while True:
            try:
                with engine.connect() as connection:
                    assert connection.scalar(text("SELECT 1")) == 1
                break
            except OperationalError:
                if monotonic() >= deadline:
                    raise
                sleep(0.25)
        config = Config("alembic.ini")
        with engine.connect() as connection:
            config.attributes["connection"] = connection
            command.upgrade(config, "head")
            command.check(config)
        yield get_session_factory()
    finally:
        get_session_factory.cache_clear()
        get_engine.cache_clear()
        engine.dispose()


def ollama_reply(url, **kwargs):
    assert url.endswith("/api/chat")
    details = json.loads(kwargs["json"]["messages"][-1]["content"])
    request = httpx2.Request("POST", url)
    if details["местоположение"] == MANUAL_ADDRESS:
        assert details["адрес с карты"] is None
        return httpx2.Response(503, request=request)
    assert details["адрес с карты"] == MAP_ADDRESSES[MAP_ID].address
    assert details["местоположение"] == "Подъезд 1"
    assert details["описание"] in (INCOMPLETE, COMPLETE)
    enough_info = details["описание"] == COMPLETE
    return httpx2.Response(
        200,
        request=request,
        json={
            "done": True,
            "done_reason": "stop",
            "message": {
                "content": json.dumps(
                    {
                        "enough_info": enough_info,
                        "questions": [] if enough_info else [QUESTION],
                    }
                )
            },
        },
    )


def login(client, name, role):
    form = client.get("/login")
    assert form.status_code == 200
    response = client.post(
        "/login",
        data={
            "csrf_token": form.context["csrf_token"],
            "login": name,
            "password": DEMO_PASSWORD,
        },
    )
    assert response.status_code == 303
    assert response.headers["location"] == f"/{role}"
    return client.get(f"/{role}").context["csrf_token"]


def post(client, url, csrf_token, expected=303, **fields):
    response = client.post(url, data={"csrf_token": csrf_token, **fields})
    assert response.status_code == expected, f"{url}: {response.status_code}"
    return response


def assert_analytics(client, counts, *, submitted, closed):
    page = client.get("/dispatcher/analytics")
    assert page.status_code == 200
    summary = page.context["analytics"]
    assert summary.status_counts == dict(
        zip(
            (RequestStatus.NEW, RequestStatus.IN_PROGRESS, RequestStatus.CLOSED), counts
        )
    )
    assert sum(day.submitted for day in summary.days) == submitted
    assert sum(day.closed for day in summary.days) == closed
    return summary


def test_full_request_cycle(postgres, monkeypatch):
    with postgres() as db:
        seed_demo(
            db,
            DemoSettings(
                _env_file=None,
                demo_resident_password=DEMO_PASSWORD,
                demo_dispatcher_password=DEMO_PASSWORD,
            ),
        )
        seed_executors(db)
    with postgres.begin() as db:
        db.add(
            User(
                login="neighbor",
                role=Role.RESIDENT,
                password_hash=hash_password(DEMO_PASSWORD),
            )
        )

    monkeypatch.setattr("app.ollama.httpx2.post", ollama_reply)
    with (
        TestClient(main.app, follow_redirects=False) as resident,
        TestClient(main.app, follow_redirects=False) as neighbor,
        TestClient(main.app, follow_redirects=False) as dispatcher,
    ):
        resident_token = login(resident, "resident", "resident")
        neighbor_token = login(neighbor, "neighbor", "resident")
        dispatcher_token = login(dispatcher, "dispatcher", "dispatcher")
        assert (
            assert_analytics(
                dispatcher, (0, 0, 0), submitted=0, closed=0
            ).average_closing_time
            is None
        )

        created = post(
            resident,
            "/resident/requests",
            resident_token,
            map_address_id=MAP_ID,
            location="Подъезд 1",
            description=INCOMPLETE,
        )
        card = created.headers["location"]
        dispatcher_card = card.replace("/resident/", "/dispatcher/", 1)
        draft = resident.get(card).context["service_request"]
        place = MAP_ADDRESSES[MAP_ID]
        assert (draft.map_address, draft.latitude, draft.longitude) == (
            place.address,
            place.latitude,
            place.longitude,
        )
        assert neighbor.get(card).status_code == 404
        assert dispatcher.get(card).status_code == 403
        assert dispatcher.get(dispatcher_card).status_code == 404
        assert resident.get("/dispatcher/analytics").status_code == 403
        post(neighbor, f"{card}/edit", neighbor_token, expected=404)
        post(resident, f"{card}/check-ai", "invalid", expected=403)
        blocked = post(resident, f"{card}/submit", resident_token, expected=409)
        assert "Проверьте заявку и выберите способ отправки." in blocked.text

        upload = resident.post(
            f"{card}/attachments",
            data={"csrf_token": resident_token},
            files={"file": ("photo.png", PHOTO, "image/png")},
        )
        assert upload.status_code == 303
        page = resident.get(card)
        attachment = re.search(r'href="(/requests/\d+/attachments/\d+)"', page.text)
        assert attachment is not None
        download_url = attachment[1]
        assert resident.get(download_url).content == PHOTO
        assert neighbor.get(download_url).status_code == 404
        assert dispatcher.get(download_url).status_code == 404

        post(resident, f"{card}/check-ai", resident_token)
        page = resident.get(card)
        assert QUESTION in page.text
        assert (
            page.context["service_request"].ai_check_status
            == AICheckStatus.NEEDS_DETAILS
        )
        post(
            resident,
            f"{card}/edit",
            resident_token,
            map_address_id=MAP_ID,
            location="Подъезд 1",
            description=COMPLETE,
        )
        assert resident.get(card).context["service_request"].ai_check_status is None
        post(resident, f"{card}/check-ai", resident_token)
        stale = post(
            resident,
            f"{card}/edit",
            resident_token,
            text_revision=draft.text_revision,
            location="Подъезд 2",
            description=INCOMPLETE,
            expected=409,
        )
        assert "Черновик уже изменён" in stale.text
        assert resident.get(card).context["service_request"].description == COMPLETE
        assert "Данных достаточно для отправки." in resident.get(card).text
        post(resident, f"{card}/submit", resident_token)
        post(resident, f"{card}/submit", resident_token)
        assert dispatcher.get(download_url).content == PHOTO
        assert neighbor.get(download_url).status_code == 404

        page = dispatcher.get(dispatcher_card)
        executor = page.context["executors"][0]
        post(
            dispatcher,
            f"{dispatcher_card}/start",
            dispatcher_token,
            executor_id=executor.id,
        )
        assert_analytics(dispatcher, (0, 1, 0), submitted=1, closed=0)
        invalid = post(
            dispatcher, f"{dispatcher_card}/close", dispatcher_token, expected=422
        )
        assert "Укажите итоговый комментарий." in invalid.text
        post(
            dispatcher,
            f"{dispatcher_card}/close",
            dispatcher_token,
            closing_comment=CLOSING_COMMENT,
        )
        summary = assert_analytics(dispatcher, (0, 0, 1), submitted=1, closed=1)

        post(resident, "/logout", resident_token)
        resident_token = login(resident, "resident", "resident")
        final = resident.get(card)
        assert final.context["service_request"].status == RequestStatus.CLOSED
        assert all(
            value in final.text
            for value in (
                CLOSING_COMMENT,
                executor.name,
                place.address,
                COMPLETE,
                "photo.png",
            )
        )
        history = final.context["history"]
        assert [
            (entry.previous_status, entry.new_status, entry.actor.login)
            for entry in history
        ] == [
            (RequestStatus.DRAFT, RequestStatus.NEW, "resident"),
            (RequestStatus.NEW, RequestStatus.IN_PROGRESS, "dispatcher"),
            (RequestStatus.IN_PROGRESS, RequestStatus.CLOSED, "dispatcher"),
        ]
        assert (
            summary.average_closing_time
            == history[-1].created_at - history[0].created_at
        )
        assert resident.get(download_url).content == PHOTO

        created = post(
            resident,
            "/resident/requests",
            resident_token,
            location=MANUAL_ADDRESS,
            description="Не работает домофон.",
        )
        manual_card = created.headers["location"]
        manual = resident.get(manual_card).context["service_request"]
        assert manual.location == MANUAL_ADDRESS
        assert (manual.map_address, manual.latitude, manual.longitude) == (
            None,
            None,
            None,
        )
        post(resident, f"{manual_card}/check-ai", resident_token)
        assert "Проверка ИИ не удалась." in resident.get(manual_card).text
        post(resident, f"{manual_card}/submit", resident_token, expected=409)
        post(resident, f"{manual_card}/submit", resident_token, mode="manual")
        dispatcher_manual = manual_card.replace("/resident/", "/dispatcher/", 1)
        assert MANUAL_ADDRESS in dispatcher.get(dispatcher_manual).text
        assert_analytics(dispatcher, (1, 0, 1), submitted=2, closed=1)


def test_cleanup_expired_sessions(postgres, monkeypatch, capsys):
    now = utc_now()
    monkeypatch.setattr(cleanup_sessions, "utc_now", lambda: now)
    with postgres.begin() as db:
        user = User(
            login="cleanup",
            role=Role.RESIDENT,
            password_hash=hash_password(DEMO_PASSWORD),
        )
        expired_guest, _ = create_session(db)
        expired_user, _ = create_session(db, user)
        active_guest, _ = create_session(db)
        active_user, token = create_session(db, user)
        expired_guest.expires_at = now - timedelta(seconds=1)
        expired_user.expires_at = now
        db.flush()
        expired_ids = {expired_guest.id, expired_user.id}
        active_ids = {active_guest.id, active_user.id}

    cleanup_sessions.main()
    assert "Удалено просроченных сессий: 2" in capsys.readouterr().out
    with postgres() as db:
        remaining = set(db.scalars(select(AuthSession.id)))
        assert active_ids <= remaining and not expired_ids & remaining

    cleanup_sessions.main()
    assert "Удалено просроченных сессий: 0" in capsys.readouterr().out
    with TestClient(main.app) as resident:
        resident.cookies.set("session", token)
        assert resident.get("/resident").context["user"].login == "cleanup"
