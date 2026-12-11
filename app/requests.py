"""Доступ к заявкам и связанные с ними выборки."""

from sqlalchemy import select, update
from sqlalchemy.orm import Session, joinedload, load_only

from app.auth import require_role
from app.errors import InvalidInput, NotFound
from app.models import (
    DISPATCHER_STATUSES,
    Executor,
    RequestHistory,
    RequestStatus,
    Role,
    ServiceRequest,
    User,
    utc_now,
)

MAX_ID = 2147483647  # Верхняя граница INTEGER в PostgreSQL.


def _visible_requests(user: User):
    query = select(ServiceRequest)
    if user.role == Role.DISPATCHER:
        return query.where(ServiceRequest.status.in_(DISPATCHER_STATUSES))
    require_role(user, Role.RESIDENT)
    return query.where(ServiceRequest.resident_id == user.id)


def list_requests(db: Session, user: User, status: str = "") -> list[ServiceRequest]:
    query = _visible_requests(user)
    if status:
        if status not in DISPATCHER_STATUSES:
            raise InvalidInput({"status": "Недопустимый фильтр статуса"})
        query = query.where(ServiceRequest.status == RequestStatus(status))
    # Описания, вопросы ИИ и комментарии нужны только в карточке.
    query = query.options(
        load_only(
            ServiceRequest.id,
            ServiceRequest.status,
            ServiceRequest.location,
            ServiceRequest.map_address,
        )
    ).order_by(ServiceRequest.created_at.desc(), ServiceRequest.id.desc())
    return list(db.scalars(query))


def get_request(db: Session, user: User, request_id: int) -> ServiceRequest:
    query = _visible_requests(user).where(ServiceRequest.id == request_id)
    if user.role == Role.DISPATCHER:
        query = query.options(joinedload(ServiceRequest.resident))
    item = db.scalar(query)
    if item is None:
        raise NotFound("Заявка не найдена")
    return item


def own_draft(user: User, request_id: int):
    """Общее условие для чтения черновика и атомарных изменений."""
    require_role(user, Role.RESIDENT)
    return (
        (ServiceRequest.id == request_id)
        & (ServiceRequest.resident_id == user.id)
        & (ServiceRequest.status == RequestStatus.DRAFT)
    )


def get_own_draft(db: Session, user: User, request_id: int) -> ServiceRequest:
    draft = db.scalar(select(ServiceRequest).where(own_draft(user, request_id)))
    if draft is None:
        raise NotFound("Черновик не найден")
    return draft


def lock_own_draft(db: Session, user: User, request_id: int) -> None:
    # Запись блокирует строку до завершения операции с файлами или удаления.
    result = db.execute(
        update(ServiceRequest)
        .where(own_draft(user, request_id))
        .values(updated_at=utc_now())
    )
    if result.rowcount != 1:
        raise NotFound("Черновик не найден")


def list_executors(db: Session) -> list[Executor]:
    return list(db.scalars(select(Executor).order_by(Executor.name, Executor.id)))


def request_history(db: Session, item: ServiceRequest) -> list[RequestHistory]:
    return list(
        db.scalars(
            select(RequestHistory)
            .where(RequestHistory.request_id == item.id)
            .options(joinedload(RequestHistory.actor))
            .order_by(RequestHistory.created_at, RequestHistory.id)
        )
    )
