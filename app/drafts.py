"""Создание, правка, удаление и проверка текста черновика."""

from dataclasses import dataclass
from pathlib import Path
from typing import Self

from sqlalchemy import case, or_, update
from sqlalchemy.orm import Session

from app import ollama
from app.attachments import stage_attachment_removal
from app.auth import require_role
from app.config import Settings
from app.errors import Conflict, InvalidInput
from app.geocoding import FOUND_ADDRESS_ID, FoundAddress
from app.map_addresses import MAP_ADDRESSES
from app.models import AICheckStatus, Role, ServiceRequest, User, utc_now
from app.requests import get_own_draft, lock_own_draft, own_draft


@dataclass(frozen=True)
class DraftInput:
    location: str
    description: str
    map_address_id: str | None = ""
    found_address: FoundAddress | None = None

    @classmethod
    def from_draft(cls, draft: ServiceRequest) -> Self:
        found = None
        if draft.map_address_id == FOUND_ADDRESS_ID:
            found = FoundAddress(
                address=draft.map_address,
                latitude=draft.latitude,
                longitude=draft.longitude,
            )
        return cls(draft.location, draft.description, draft.map_address_id, found)


def _validation_errors(
    location: str,
    description: str,
    address_values: dict[str, str | float | None] | None,
) -> dict[str, str]:
    errors = {}
    if address_values is None:
        errors["map_address_id"] = (
            "Выберите адрес на карте или в списке либо введите его вручную."
        )
    if not location and (address_values is None or not address_values["map_address"]):
        errors["location"] = "Укажите местоположение."
    elif "\x00" in location:
        errors["location"] = "Местоположение не должно содержать нулевой символ."
    elif len(location) > 255:
        errors["location"] = "Местоположение должно содержать не более 255 символов."
    if not description:
        errors["description"] = "Укажите описание."
    elif "\x00" in description:
        errors["description"] = "Описание не должно содержать нулевой символ."
    elif len(description) > 10000:
        errors["description"] = "Описание должно содержать не более 10000 символов."
    return errors


def _map_address_values(
    map_address_id: str | None, found_address: FoundAddress | None
) -> dict[str, str | float | None] | None:
    selected = (
        found_address
        if map_address_id == FOUND_ADDRESS_ID
        else MAP_ADDRESSES.get(map_address_id)
    )
    if map_address_id and selected is None:
        return None
    return {
        "map_address_id": map_address_id if selected else None,
        "map_address": selected.address if selected else None,
        "latitude": selected.latitude if selected else None,
        "longitude": selected.longitude if selected else None,
    }


def _validated_values(
    data: DraftInput,
) -> tuple[str, str, dict[str, str | float | None]]:
    location = data.location.strip()
    description = data.description.strip()
    address = _map_address_values(data.map_address_id, data.found_address)
    errors = _validation_errors(location, description, address)
    if errors or address is None:
        raise InvalidInput(errors)
    return location, description, address


def create_draft(db: Session, user: User, data: DraftInput) -> int:
    require_role(user, Role.RESIDENT)
    location, description, address = _validated_values(data)
    draft = ServiceRequest(
        resident_id=user.id, location=location, description=description, **address
    )
    db.add(draft)
    db.flush()
    request_id = draft.id
    db.commit()
    return request_id


def edit_draft(
    db: Session, user: User, request_id: int, data: DraftInput, text_revision: int
) -> None:
    get_own_draft(db, user, request_id)
    clean_location, clean_description, address_values = _validated_values(data)
    text_changed = or_(
        ServiceRequest.location != clean_location,
        ServiceRequest.description != clean_description,
        ServiceRequest.map_address_id.is_distinct_from(
            address_values["map_address_id"]
        ),
        ServiceRequest.map_address.is_distinct_from(address_values["map_address"]),
    )
    # Проверяем версию из открытой формы в том же UPDATE, что и статус.
    result = db.execute(
        update(ServiceRequest)
        .where(
            own_draft(user, request_id),
            ServiceRequest.text_revision == text_revision,
        )
        .values(
            location=clean_location,
            description=clean_description,
            text_revision=case(
                (text_changed, ServiceRequest.text_revision + 1),
                else_=ServiceRequest.text_revision,
            ),
            ai_check_status=case(
                (text_changed, None), else_=ServiceRequest.ai_check_status
            ),
            ai_questions=case((text_changed, None), else_=ServiceRequest.ai_questions),
            updated_at=utc_now(),
            **address_values,
        )
    )

    if result.rowcount != 1:
        get_own_draft(db, user, request_id)
        raise Conflict("Черновик уже изменён. Ваши правки не сохранены.")
    db.commit()


def delete_draft(db: Session, user: User, request_id: int, directory: Path) -> None:
    lock_own_draft(db, user, request_id)
    draft = get_own_draft(db, user, request_id)
    with stage_attachment_removal(directory, draft.attachments):
        for attachment in draft.attachments:
            db.delete(attachment)
        db.flush()
        db.delete(draft)
        db.commit()


def check_draft_ai(
    db: Session, user: User, request_id: int, settings: Settings
) -> None:
    draft = get_own_draft(db, user, request_id)
    condition = own_draft(user, request_id)
    previous_status = draft.ai_check_status
    if previous_status in (AICheckStatus.READY, AICheckStatus.NEEDS_DETAILS):
        return
    revision = draft.text_revision
    address, location, description = (
        draft.map_address,
        draft.location,
        draft.description,
    )
    # Освобождаем подключение к БД перед ожиданием модели.
    db.rollback()

    try:
        review = ollama.review_request(
            settings, address=address, location=location, description=description
        )
    except ollama.OllamaError:
        status, questions = AICheckStatus.UNAVAILABLE, None
    else:
        status = (
            AICheckStatus.READY if review.enough_info else AICheckStatus.NEEDS_DETAILS
        )
        questions = review.questions

    # Поздний ответ не меняет другой текст и не затирает уже сохранённую проверку.
    db.execute(
        update(ServiceRequest)
        .where(
            condition,
            ServiceRequest.text_revision == revision,
            ServiceRequest.ai_check_status == previous_status,
        )
        .values(
            ai_check_status=status,
            ai_questions=questions,
            updated_at=ServiceRequest.updated_at,
        )
    )
    db.commit()
