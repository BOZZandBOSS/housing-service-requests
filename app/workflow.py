"""Переходы статусов заявки и история. Каждая операция атомарна."""

from typing import Literal

from sqlalchemy import Update, update
from sqlalchemy.orm import Session

from app import models
from app.auth import require_role
from app.errors import Conflict, InvalidInput
from app.models import (
    AICheckStatus,
    Executor,
    RequestHistory,
    RequestStatus,
    Role,
    ServiceRequest,
    User,
)
from app.requests import MAX_ID, get_request

SubmissionMode = Literal["checked", "manual"]


def _transition(
    db: Session,
    user: User,
    request_id: int,
    previous: RequestStatus,
    target: RequestStatus,
    *,
    change: Update,
    comment: str | None = None,
) -> bool:
    """Только победитель условного UPDATE добавляет запись истории."""
    change = change.where(
        ServiceRequest.id == request_id, ServiceRequest.status == previous
    )
    now = models.utc_now()
    result = db.execute(change.values(status=target, updated_at=now))
    if result.rowcount != 1:
        return False
    db.add(
        RequestHistory(
            request_id=request_id,
            actor_id=user.id,
            previous_status=previous,
            new_status=target,
            comment=comment,
            created_at=now,
        )
    )
    db.commit()
    return True


def submit_request(
    db: Session, user: User, request_id: int, mode: SubmissionMode = "checked"
) -> None:
    require_role(user, Role.RESIDENT)
    required_check = {
        "checked": AICheckStatus.READY,
        "manual": AICheckStatus.UNAVAILABLE,
    }[mode]
    sent = _transition(
        db,
        user,
        request_id,
        RequestStatus.DRAFT,
        RequestStatus.NEW,
        change=update(ServiceRequest).where(
            ServiceRequest.resident_id == user.id,
            ServiceRequest.ai_check_status == required_check,
        ),
    )
    # Повторная отправка своей уже принятой заявки успешна без новой записи.
    if not sent and get_request(db, user, request_id).status == RequestStatus.DRAFT:
        raise Conflict("Проверьте заявку и выберите способ отправки.")


def start_request(
    db: Session, user: User, request_id: int, executor_id: int | None
) -> None:
    require_role(user, Role.DISPATCHER)
    status_error = "В работу можно взять только новую заявку"
    if get_request(db, user, request_id).status != RequestStatus.NEW:
        raise Conflict(status_error)
    executor = (
        db.get(Executor, executor_id)
        if executor_id is not None and 1 <= executor_id <= MAX_ID
        else None
    )
    if executor is None:
        raise InvalidInput(
            {"executor_id": "Выберите существующего исполнителя из справочника."}
        )
    if not _transition(
        db,
        user,
        request_id,
        RequestStatus.NEW,
        RequestStatus.IN_PROGRESS,
        change=update(ServiceRequest).values(executor_id=executor.id),
        comment=f"Назначен исполнитель: {executor.name}.",
    ):
        raise Conflict(status_error)


def close_request(
    db: Session, user: User, request_id: int, closing_comment: str
) -> None:
    require_role(user, Role.DISPATCHER)
    status_error = "Закрыть можно только заявку в работе"
    if get_request(db, user, request_id).status != RequestStatus.IN_PROGRESS:
        raise Conflict(status_error)
    comment = closing_comment.strip()
    error = None
    if not comment:
        error = "Укажите итоговый комментарий."
    elif "\x00" in comment:
        error = "Комментарий не должен содержать нулевой символ."
    elif len(comment) > 10000:
        error = "Комментарий должен содержать не более 10000 символов."

    if error:
        raise InvalidInput({"closing_comment": error})
    if not _transition(
        db,
        user,
        request_id,
        RequestStatus.IN_PROGRESS,
        RequestStatus.CLOSED,
        change=update(ServiceRequest).values(closing_comment=comment),
        comment=comment,
    ):
        raise Conflict(status_error)
