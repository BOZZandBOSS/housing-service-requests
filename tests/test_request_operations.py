"""Правила заявок должны работать без HTTP, cookie и шаблонов."""

from io import BytesIO

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app import attachments, drafts, workflow
from app.config import Settings
from app.errors import AccessDenied, Conflict, InvalidInput, NotFound
from app.models import Base, Executor, RequestStatus, Role, User
from app.requests import get_request, list_requests, request_history


@pytest.fixture
def accounts():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        resident = User(role=Role.RESIDENT, login="resident", password_hash="unused")
        neighbor = User(role=Role.RESIDENT, login="neighbor", password_hash="unused")
        dispatcher = User(
            role=Role.DISPATCHER, login="dispatcher", password_hash="unused"
        )
        db.add_all([resident, neighbor, dispatcher, Executor(id=1, name="Электрик")])
        db.commit()
        yield db, resident, neighbor, dispatcher
    engine.dispose()


def test_request_lifecycle_without_http(accounts, approve_ai):
    db, resident, neighbor, dispatcher = accounts
    data = drafts.DraftInput("  Подъезд 1  ", "Нет света", "pulkovskaya-6k1")
    number = drafts.create_draft(db, resident, data)
    assert not list_requests(db, dispatcher)
    assert not list_requests(db, neighbor)
    with pytest.raises(Conflict):
        workflow.submit_request(db, resident, number, "manual")

    drafts.check_draft_ai(db, resident, number, Settings(_env_file=None))
    workflow.submit_request(db, resident, number)
    workflow.submit_request(db, resident, number)
    with pytest.raises(AccessDenied):
        workflow.start_request(db, resident, number, 1)
    workflow.start_request(db, dispatcher, number, 1)
    with pytest.raises(InvalidInput):
        workflow.close_request(db, dispatcher, number, "  ")
    workflow.close_request(db, dispatcher, number, "  Лампу заменили  ")

    item = get_request(db, resident, number)
    assert item.location == "Подъезд 1"
    assert item.closing_comment == "Лампу заменили"
    assert item.status == RequestStatus.CLOSED
    assert [entry.new_status for entry in request_history(db, item)] == [
        RequestStatus.NEW,
        RequestStatus.IN_PROGRESS,
        RequestStatus.CLOSED,
    ]


def test_draft_permissions_and_revision_without_http(accounts):
    db, resident, neighbor, dispatcher = accounts
    data = drafts.DraftInput("Лифт", "Не работает")
    with pytest.raises(AccessDenied):
        drafts.create_draft(db, dispatcher, data)
    number = drafts.create_draft(db, resident, data)
    with pytest.raises(NotFound):
        drafts.edit_draft(db, neighbor, number, data, 0)
    with pytest.raises(NotFound):
        get_request(db, dispatcher, number)
    with pytest.raises(AccessDenied):
        workflow.submit_request(db, dispatcher, number)
    changes = drafts.DraftInput("Подъезд 1", "Не работает лифт")
    drafts.edit_draft(db, resident, number, changes, 0)
    with pytest.raises(Conflict):
        drafts.edit_draft(db, resident, number, data, 0)
    assert get_request(db, resident, number).description == changes.description


def test_private_file_without_multipart(accounts, tmp_path):
    db, resident, neighbor, dispatcher = accounts
    number = drafts.create_draft(db, resident, drafts.DraftInput("Лифт", "Застрял"))
    content = b"\xff\xd8\xff\xe0"
    upload = attachments.Upload(BytesIO(content), "photo.jpg", len(content))
    attachments.add_attachment(db, resident, number, tmp_path, upload)
    item = get_request(db, resident, number).attachments[0]
    for user in (neighbor, dispatcher):
        with pytest.raises(NotFound):
            attachments.get_download(db, user, number, item.id)
    assert (tmp_path / item.storage_key).read_bytes() == content
    drafts.delete_draft(db, resident, number, tmp_path)
    assert not list(tmp_path.iterdir())
    assert not list_requests(db, resident)
