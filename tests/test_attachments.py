import re
from base64 import b64decode
from urllib.parse import unquote

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import attachments, main
from app.auth import create_session
from app.models import Attachment, Base, Role, ServiceRequest, User
from app.web.access import COOKIE_NAME

PHOTO = b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+a6bc"
    "AAAAASUVORK5CYII="
)
JPEG_HEADER = b"\xff\xd8\xff\xe0"
MP4_HEADER = b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom"
REQUEST_PATH = "/resident/requests/1"
UPLOAD_PATH = f"{REQUEST_PATH}/attachments"
DELETE_DRAFT_PATH = f"{REQUEST_PATH}/delete"


@pytest.fixture
def setup(tmp_path, monkeypatch):
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )

    @event.listens_for(engine, "connect")
    def enable_foreign_keys(connection, _):
        connection.execute("PRAGMA foreign_keys = ON")

    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine)
    directory = tmp_path / "uploads"
    monkeypatch.setattr(main.app.state.settings, "attachments_dir", directory)
    monkeypatch.setattr("app.database.get_session_factory", lambda: factory)

    credentials = {}
    with factory.begin() as db:
        for login, role in [
            ("alice", Role.RESIDENT),
            ("eve", Role.RESIDENT),
            ("bob", Role.DISPATCHER),
        ]:
            user = User(login=login, role=role, password_hash="unused")
            db.add(user)
            db.flush()
            session, token = create_session(db, user)
            credentials[login] = token, session.csrf_token
        db.add_all(
            [
                ServiceRequest(
                    id=index,
                    resident_id=owner_id,
                    location="Подъезд",
                    description="Лифт",
                )
                for index, owner_id in [(1, 1), (2, 1), (3, 2)]
            ]
        )
    try:
        with TestClient(main.app, follow_redirects=False) as client:
            yield client, factory, directory, credentials
    finally:
        engine.dispose()


def sign_in(setup, login):
    client, _, _, credentials = setup
    token, csrf = credentials[login]
    client.cookies.clear()
    client.cookies.set(COOKIE_NAME, token)
    return client, csrf


def upload(client, csrf, content=PHOTO, filename="лифт.png", path=UPLOAD_PATH):
    return client.post(
        path,
        data={"csrf_token": csrf},
        files={"file": (filename, content, "text/plain")},
    )


def stored(setup):
    _, factory, directory, _ = setup
    with factory() as db:
        keys = set(db.scalars(select(Attachment.storage_key)))
    files = {item.name for item in directory.iterdir()} if directory.exists() else set()
    assert keys == files
    return keys


def test_draft_attachment_access_and_download_after_submit(setup, approve_ai):
    client, csrf = sign_in(setup, "alice")
    response = upload(client, csrf, filename="../../лифт <Фото>.png")
    assert response.status_code == 303 and response.headers["location"] == REQUEST_PATH
    (key,) = stored(setup)
    assert re.fullmatch(r"[a-f0-9]{32}", key)
    page = client.get(REQUEST_PATH)
    assert "лифт &lt;Фото&gt;.png" in page.text and key not in page.text
    download_path = re.search(r'href="(/requests/1/attachments/\d+)"', page.text)[1]
    attachment_id = download_path.rsplit("/", 1)[1]
    delete_path = f"{UPLOAD_PATH}/{attachment_id}/delete"
    assert 'enctype="multipart/form-data"' in page.text and delete_path in page.text
    download = client.get(download_path)
    assert download.status_code == 200 and download.content == PHOTO
    assert download.headers["content-type"] == "image/png"
    assert download.headers["content-length"] == str(len(PHOTO))
    assert download.headers["cache-control"] == "private, no-store"
    assert download.headers["x-content-type-options"] == "nosniff"
    assert unquote(download.headers["content-disposition"]) == (
        "attachment; filename*=UTF-8''лифт <Фото>.png"
    )
    assert client.get(f"/static/{key}").status_code == 404
    assert client.get(f"/requests/2/attachments/{attachment_id}").status_code == 404
    assert (
        client.post(
            f"/resident/requests/2/attachments/{attachment_id}/delete",
            data={"csrf_token": csrf},
        ).status_code
        == 404
    )

    client, eve_csrf = sign_in(setup, "eve")
    assert client.get(download_path).status_code == 404
    assert upload(client, eve_csrf).status_code == 404
    assert client.post(delete_path, data={"csrf_token": eve_csrf}).status_code == 404
    client, bob_csrf = sign_in(setup, "bob")
    assert client.get(download_path).status_code == 404
    assert client.get("/dispatcher/requests/1").status_code == 404
    assert upload(client, bob_csrf).status_code == 403
    assert client.post(delete_path, data={"csrf_token": bob_csrf}).status_code == 403
    client.cookies.clear()
    assert client.get(download_path).headers["location"] == "/login"

    client, csrf = sign_in(setup, "alice")
    assert upload(client, "wrong").status_code == 403
    assert client.post(delete_path, data={"csrf_token": "wrong"}).status_code == 403
    approve_ai(client, 1, csrf)
    assert (
        client.post(f"{REQUEST_PATH}/submit", data={"csrf_token": csrf}).status_code
        == 303
    )
    page = client.get(REQUEST_PATH)
    assert download_path in page.text and delete_path not in page.text
    assert 'name="file"' not in page.text
    assert client.get(download_path).content == PHOTO
    assert upload(client, csrf).status_code == 404
    assert client.post(delete_path, data={"csrf_token": csrf}).status_code == 404
    client, _ = sign_in(setup, "bob")
    assert download_path in client.get("/dispatcher/requests/1").text
    assert client.get(download_path).content == PHOTO
    client, _ = sign_in(setup, "eve")
    assert client.get(download_path).status_code == 404
    assert stored(setup) == {key}


def test_count_limit_and_delete_in_draft(setup):
    client, csrf = sign_in(setup, "alice")
    for content, name in [
        (PHOTO, "фото.png"),
        (MP4_HEADER, "видео.mp4"),
        (JPEG_HEADER, "фото.jpg"),
    ]:
        assert upload(client, csrf, content, name).status_code == 303
    before = stored(setup)
    assert len(before) == 3
    page = client.get(REQUEST_PATH)
    assert "Достигнут лимит" in page.text and 'name="file"' not in page.text
    rejected = upload(client, csrf)
    assert rejected.status_code == 422 and "до 3 файлов" in rejected.text
    assert stored(setup) == before
    download_path = re.search(r'href="(/requests/1/attachments/\d+)"', page.text)[1]
    delete_path = f"{UPLOAD_PATH}/{download_path.rsplit('/', 1)[1]}/delete"
    assert client.post(delete_path, data={"csrf_token": csrf}).status_code == 303
    assert client.get(download_path).status_code == 404
    assert 'name="file"' in client.get(REQUEST_PATH).text
    assert len(stored(setup)) == 2
    assert upload(client, csrf).status_code == 303
    assert len(stored(setup)) == 3


@pytest.mark.parametrize("with_attachments", [False, True])
def test_delete_draft_removes_only_its_files_and_returns_to_list(
    setup, with_attachments
):
    client, csrf = sign_in(setup, "alice")
    other_path = "/resident/requests/2"
    assert upload(client, csrf, path=f"{other_path}/attachments").status_code == 303
    other_files = stored(setup)
    if with_attachments:
        assert upload(client, csrf).status_code == 303
        assert upload(client, csrf, MP4_HEADER, "видео.mp4").status_code == 303
    page = client.get(REQUEST_PATH)
    assert f'action="{DELETE_DRAFT_PATH}"' in page.text
    assert "Удалить черновик" in page.text

    response = client.post(DELETE_DRAFT_PATH, data={"csrf_token": csrf})
    assert response.status_code == 303 and response.headers["location"] == "/resident"
    assert stored(setup) == other_files
    assert client.get(REQUEST_PATH).status_code == 404
    assert client.post(DELETE_DRAFT_PATH, data={"csrf_token": csrf}).status_code == 404
    page = client.get("/resident")
    assert f'href="{REQUEST_PATH}"' not in page.text
    assert f'href="{other_path}"' in page.text


def test_delete_draft_requires_owner_csrf_and_draft_status(setup, approve_ai):
    client, csrf = sign_in(setup, "alice")
    assert upload(client, csrf).status_code == 303
    before = stored(setup)
    assert client.get(DELETE_DRAFT_PATH).status_code == 405
    assert (
        client.post(DELETE_DRAFT_PATH, data={"csrf_token": "wrong"}).status_code == 403
    )
    client, csrf = sign_in(setup, "eve")
    assert client.post(DELETE_DRAFT_PATH, data={"csrf_token": csrf}).status_code == 404
    client, csrf = sign_in(setup, "bob")
    assert client.post(DELETE_DRAFT_PATH, data={"csrf_token": csrf}).status_code == 403
    client.cookies.clear()
    assert client.post(DELETE_DRAFT_PATH).headers["location"] == "/login"

    client, csrf = sign_in(setup, "alice")
    approve_ai(client, 1, csrf)
    assert (
        client.post(f"{REQUEST_PATH}/submit", data={"csrf_token": csrf}).status_code
        == 303
    )
    page = client.get(REQUEST_PATH)
    assert "Удалить черновик" not in page.text
    assert client.post(DELETE_DRAFT_PATH, data={"csrf_token": csrf}).status_code == 404
    assert client.get(REQUEST_PATH).status_code == 200
    assert stored(setup) == before


@pytest.mark.parametrize(
    "content", [b"", b"GIF89a", b"<svg/>", b"\x00\x00\x00\x10ftypheic\x00\x00\x00\x00"]
)
def test_rejected_content_leaves_no_file_or_record(setup, content):
    client, csrf = sign_in(setup, "alice")
    rejected = upload(client, csrf, content, "image.png")
    assert rejected.status_code == 422 and 'id="attachment-error"' in rejected.text
    assert not stored(setup)


@pytest.mark.parametrize(
    "header,limit", [(PHOTO, 10_000_000), (MP4_HEADER, 30_000_000)]
)
def test_exact_byte_limits(setup, header, limit):
    client, csrf = sign_in(setup, "alice")
    content = header.ljust(limit, b"\x00")
    assert upload(client, csrf, content).status_code == 303
    before = stored(setup)
    with setup[1]() as db:
        assert db.scalar(select(Attachment.size)) == limit
    assert upload(client, csrf, content + b"x").status_code == 422
    assert stored(setup) == before


def test_multipart_body_bound_and_one_file_per_form(setup, monkeypatch):
    client, csrf = sign_in(setup, "alice")
    double = client.post(
        UPLOAD_PATH,
        data={"csrf_token": csrf},
        files=[
            ("file", ("one.png", PHOTO)),
            ("file", ("two.png", PHOTO)),
        ],
    )
    assert double.status_code == 400
    monkeypatch.setattr("app.web.attachments.MAX_UPLOAD_BODY", 600)
    assert upload(client, csrf, PHOTO.ljust(601, b"\x00")).status_code == 413
    assert not stored(setup)


def test_file_copy_failure_cleans_partial_write(setup, monkeypatch):
    client, csrf = sign_in(setup, "alice")

    def fail(source, destination):
        destination.write(source.read(1))
        raise OSError("temporary write failure")

    monkeypatch.setattr(attachments, "copyfileobj", fail)
    with pytest.raises(OSError, match="temporary write failure"):
        upload(client, csrf)
    assert not stored(setup)


@pytest.mark.parametrize("operation", ["upload", "delete_attachment", "delete_draft"])
def test_db_failure_restores_files(setup, monkeypatch, operation):
    client, csrf = sign_in(setup, "alice")
    if operation != "upload":
        assert upload(client, csrf).status_code == 303
    if operation == "delete_draft":
        assert upload(client, csrf, MP4_HEADER, "видео.mp4").status_code == 303
    before = stored(setup)

    def fail_commit(self):
        raise RuntimeError("temporary commit failure")

    monkeypatch.setattr(setup[1].class_, "commit", fail_commit)
    with pytest.raises(RuntimeError, match="temporary commit failure"):
        if operation == "upload":
            upload(client, csrf)
        elif operation == "delete_attachment":
            client.post(f"{UPLOAD_PATH}/1/delete", data={"csrf_token": csrf})
        else:
            client.post(DELETE_DRAFT_PATH, data={"csrf_token": csrf})
    assert stored(setup) == before
    assert client.get(REQUEST_PATH).status_code == 200
