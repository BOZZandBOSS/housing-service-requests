"""Список и карточка заявок жителя для Android."""

from datetime import UTC, datetime

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel

from app.models import RequestStatus, Role, User
from app.requests import get_request, list_requests, request_history
from app.web.access import DB, RequestID, require_account

router = APIRouter(prefix="/api/resident/requests")


class RequestSummary(BaseModel):
    id: int
    status: RequestStatus
    display_location: str


class RequestList(BaseModel):
    requests: list[RequestSummary]


class ExecutorInfo(BaseModel):
    name: str
    specialization: str | None


class AttachmentInfo(BaseModel):
    id: int
    filename: str


class HistoryEntry(BaseModel):
    created_at: datetime
    actor: str
    previous_status: RequestStatus | None
    new_status: RequestStatus
    comment: str | None


class RequestDetail(RequestSummary):
    description: str
    created_at: datetime
    executor: ExecutorInfo | None
    attachments: list[AttachmentInfo]
    closing_comment: str | None
    history: list[HistoryEntry]


def as_utc(value: datetime) -> datetime:
    # SQLite возвращает хранимое время UTC без часового пояса.
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def resident(request: Request, response: Response, db: DB) -> User:
    response.headers["Cache-Control"] = "no-store"
    return require_account(request, db, Role.RESIDENT, redirect=False).user


@router.get("")
def requests_list(request: Request, response: Response, db: DB) -> RequestList:
    user = resident(request, response, db)
    return RequestList(
        requests=[
            RequestSummary.model_validate(item, from_attributes=True)
            for item in list_requests(db, user)
        ]
    )


@router.get("/{request_id}")
def request_detail(
    request: Request, response: Response, db: DB, request_id: RequestID
) -> RequestDetail:
    item = get_request(db, resident(request, response, db), request_id)
    return RequestDetail(
        id=item.id,
        status=item.status,
        display_location=item.display_location,
        description=item.description,
        created_at=as_utc(item.created_at),
        executor=ExecutorInfo.model_validate(item.executor, from_attributes=True)
        if item.executor
        else None,
        attachments=[
            AttachmentInfo(id=file.id, filename=file.filename)
            for file in item.attachments
        ],
        closing_comment=item.closing_comment
        if item.status == RequestStatus.CLOSED
        else None,
        history=[
            HistoryEntry(
                created_at=as_utc(entry.created_at),
                actor=entry.actor.login,
                previous_status=entry.previous_status,
                new_status=entry.new_status,
                comment=entry.comment,
            )
            for entry in request_history(db, item)
        ],
    )
