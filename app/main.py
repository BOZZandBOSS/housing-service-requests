from contextlib import ExitStack
from pathlib import Path
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, Form, HTTPException, Request
from fastapi import Path as PathParameter
from fastapi.exception_handlers import (
    http_exception_handler,
    request_validation_exception_handler,
)
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlalchemy import case, or_, select, update
from sqlalchemy.orm import Session, joinedload, load_only
from starlette.datastructures import FormData, UploadFile
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.analytics import get_request_analytics
from app.attachments import (
    MAX_ATTACHMENTS,
    AttachmentError,
    attachment_form,
    attachment_response,
    download_resources,
    save_attachment,
    stage_attachment_removal,
    validate_upload,
)
from app.auth import (
    COOKIE_NAME,
    check_csrf,
    create_session,
    get_session,
    require_role,
    set_session_cookie,
    verify_password,
)
from app.config import STATIC_DIR, Settings
from app.database import get_db
from app.geocoding import (
    FOUND_ADDRESS_ID,
    FoundAddress,
    GeocodingError,
    nearest_house,
    read_address,
    sign_address,
)
from app.map_addresses import MAP_ADDRESSES
from app.models import (
    DISPATCHER_STATUSES,
    AICheckStatus,
    Attachment,
    Executor,
    RequestHistory,
    RequestStatus,
    Role,
    ServiceRequest,
    User,
    utc_now,
)
from app.ollama import OllamaError, review_request

settings = Settings()
app = FastAPI(title=settings.app_name, debug=settings.app_debug)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
templates = Jinja2Templates(directory=Path(__file__).parent / "templates")
templates.env.globals["max_attachments"] = MAX_ATTACHMENTS
templates.env.globals["map_addresses"] = MAP_ADDRESSES
templates.env.globals["found_address_id"] = FOUND_ADDRESS_ID
templates.env.globals["status_labels"] = {
    RequestStatus.DRAFT: "Черновик",
    RequestStatus.NEW: "Новая",
    RequestStatus.IN_PROGRESS: "В работе",
    RequestStatus.CLOSED: "Закрыта",
}
DB = Annotated[Session, Depends(get_db)]
# Номера заявок и вложений должны помещаться в положительный INTEGER PostgreSQL.
RequestID = Annotated[int, PathParameter(ge=1, le=2147483647)]


@app.exception_handler(StarletteHTTPException)
@app.exception_handler(RequestValidationError)
async def show_http_error(
    request: Request, exc: StarletteHTTPException | RequestValidationError
) -> Response:
    accepted = request.headers.get("accept", "").split(",")
    if "text/html" in (value.strip() for value in accepted):
        if isinstance(exc, RequestValidationError):
            exc = HTTPException(422, detail="Проверьте адрес страницы и данные формы")
        message = {
            "Not Found": "Страница не найдена",
            "Method Not Allowed": "Действие недоступно на этой странице",
        }.get(str(exc.detail), exc.detail)
        response = templates.TemplateResponse(
            request=request,
            name="error.html",
            context={"message": message},
            status_code=exc.status_code,
            headers=exc.headers,
        )
    elif isinstance(exc, RequestValidationError):
        response = await request_validation_exception_handler(request, exc)
    else:
        response = await http_exception_handler(request, exc)
    response.headers.add_vary_header("Accept")
    return response


@app.get("/", response_class=HTMLResponse)
def home(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(
        request=request, name="index.html", context={"title": app.title}
    )


@app.get("/login", response_class=HTMLResponse)
def login_page(request: Request, db: DB) -> Response:
    session = get_session(request, db)
    if session is not None and session.user is not None:
        return RedirectResponse(f"/{session.user.role.value}", status_code=303)
    token = None
    if session is None:
        session, token = create_session(db)
        db.commit()
    response = templates.TemplateResponse(
        request=request,
        name="login.html",
        context={"csrf_token": session.csrf_token, "error": None},
    )
    if token is not None:
        set_session_cookie(response, token, settings.session_cookie_secure)
    return response


@app.post("/login", response_class=HTMLResponse)
def login(
    request: Request,
    db: DB,
    csrf_token: Annotated[str, Form()] = "",
    login: Annotated[str, Form()] = "",
    password: Annotated[str, Form()] = "",
):
    session = get_session(request, db)
    check_csrf(session, csrf_token)
    user = (
        db.scalar(select(User).where(User.login == login))
        if len(login) <= 255 and "\x00" not in login
        else None
    )
    if user is None or not verify_password(password, user.password_hash):
        return templates.TemplateResponse(
            request=request,
            name="login.html",
            context={
                "csrf_token": session.csrf_token,
                "error": "Неверный логин или пароль",
            },
            status_code=401,
        )
    db.delete(session)
    _, token = create_session(db, user)
    db.commit()
    response = RedirectResponse(f"/{user.role.value}", status_code=303)
    set_session_cookie(response, token, settings.session_cookie_secure)
    return response


@app.post("/logout")
def logout(request: Request, db: DB, csrf_token: Annotated[str, Form()] = ""):
    session = get_session(request, db)
    check_csrf(session, csrf_token)
    if session.user is None:
        raise HTTPException(status_code=403, detail="Доступ запрещён")
    db.delete(session)
    db.commit()
    response = RedirectResponse("/login", status_code=303)
    response.delete_cookie(
        COOKIE_NAME,
        path="/",
        secure=settings.session_cookie_secure,
        httponly=True,
        samesite="lax",
    )
    return response


@app.get("/resident")
def resident(request: Request, db: DB):
    session = get_session(request, db)
    user = require_role(session, Role.RESIDENT)
    if user is None:
        return RedirectResponse("/login", status_code=303)
    service_requests = db.scalars(
        request_list_query()
        .where(ServiceRequest.resident_id == user.id)
        .order_by(ServiceRequest.created_at.desc(), ServiceRequest.id.desc())
    ).all()
    return templates.TemplateResponse(
        request=request,
        name="resident.html",
        context={
            "user": user,
            "csrf_token": session.csrf_token,
            "service_requests": service_requests,
        },
    )


def request_list_query():
    # Описания, вопросы ИИ и комментарии нужны только в карточке.
    return select(ServiceRequest).options(
        load_only(
            ServiceRequest.id,
            ServiceRequest.status,
            ServiceRequest.location,
            ServiceRequest.map_address,
        )
    )


@app.get("/resident/requests/new")
def new_request(request: Request, db: DB):
    session = get_session(request, db)
    user = require_role(session, Role.RESIDENT)
    if user is None:
        return RedirectResponse("/login", status_code=303)
    return draft_form(request, user, session.csrf_token)


@app.post("/resident/requests/address-lookup")
def lookup_address(
    request: Request,
    db: DB,
    latitude: Annotated[float, Form(ge=-90, le=90)],
    longitude: Annotated[float, Form(ge=-180, le=180)],
    csrf_token: Annotated[str, Form()] = "",
):
    session = get_session(request, db)
    if require_role(session, Role.RESIDENT) is None:
        raise HTTPException(status_code=401, detail="Войдите в аккаунт жителя")
    check_csrf(session, csrf_token)
    db.rollback()
    try:
        address = nearest_house(latitude, longitude)
    except GeocodingError:
        raise HTTPException(status_code=503, detail="Поиск адреса недоступен") from None
    if address is None:
        return None
    return {**address.model_dump(), "token": sign_address(address, csrf_token)}


def draft_form(
    request: Request,
    user: User,
    csrf_token: str,
    *,
    edit_id: int | None = None,
    text_revision: int = 0,
    location: str = "",
    description: str = "",
    map_address_id: str | None = "",
    found_address: FoundAddress | None = None,
    errors: dict[str, str] | None = None,
):
    status_code = 200
    if errors:
        status_code = 409 if "conflict" in errors else 422
    return templates.TemplateResponse(
        request=request,
        name="request_form.html",
        context={
            "user": user,
            "csrf_token": csrf_token,
            "edit_id": edit_id,
            "text_revision": text_revision,
            "location": location,
            "description": description,
            "map_address_id": map_address_id,
            "found_address": found_address,
            "address_token": sign_address(found_address, csrf_token)
            if found_address
            else "",
            "errors": errors or {},
        },
        status_code=status_code,
    )


def draft_form_errors(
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


def map_address_values(
    map_address_id: str, found_address: FoundAddress | None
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


@app.post("/resident/requests")
def create_request(
    request: Request,
    db: DB,
    csrf_token: Annotated[str, Form()] = "",
    location: Annotated[str, Form()] = "",
    description: Annotated[str, Form()] = "",
    map_address_id: Annotated[str, Form()] = "",
    address_token: Annotated[str, Form()] = "",
):
    session = get_session(request, db)
    user = require_role(session, Role.RESIDENT)
    if user is None:
        return RedirectResponse("/login", status_code=303)
    check_csrf(session, csrf_token)
    clean_location = location.strip()
    clean_description = description.strip()
    found_address = (
        read_address(address_token, csrf_token)
        if map_address_id == FOUND_ADDRESS_ID
        else None
    )
    address_values = map_address_values(map_address_id, found_address)
    errors = draft_form_errors(clean_location, clean_description, address_values)
    if errors:
        return draft_form(
            request,
            user,
            csrf_token,
            location=location,
            description=description,
            map_address_id=map_address_id,
            found_address=found_address,
            errors=errors,
        )
    service_request = ServiceRequest(
        resident_id=user.id,
        status=RequestStatus.DRAFT,
        location=clean_location,
        description=clean_description,
        **address_values,
    )
    db.add(service_request)
    db.commit()
    return RedirectResponse(f"/resident/requests/{service_request.id}", status_code=303)


def get_own_draft(db: Session, request_id: int, resident_id: int) -> ServiceRequest:
    service_request = db.scalar(
        select(ServiceRequest).where(
            ServiceRequest.id == request_id,
            ServiceRequest.resident_id == resident_id,
            ServiceRequest.status == RequestStatus.DRAFT,
        )
    )
    if service_request is None:
        raise HTTPException(status_code=404, detail="Черновик не найден")
    return service_request


def lock_own_draft(db: Session, request_id: int, resident_id: int) -> None:
    # Изменение вложений, отправка и удаление используют одну блокировку строки.
    result = db.execute(
        update(ServiceRequest)
        .where(
            ServiceRequest.id == request_id,
            ServiceRequest.resident_id == resident_id,
            ServiceRequest.status == RequestStatus.DRAFT,
        )
        .values(updated_at=utc_now())
    )
    if result.rowcount != 1:
        raise HTTPException(status_code=404, detail="Черновик не найден")


def get_own_request(db: Session, request_id: int, resident_id: int) -> ServiceRequest:
    service_request = db.scalar(
        select(ServiceRequest).where(
            ServiceRequest.id == request_id,
            ServiceRequest.resident_id == resident_id,
        )
    )
    if service_request is None:
        raise HTTPException(status_code=404, detail="Заявка не найдена")
    return service_request


def request_history(db: Session, request_id: int) -> list[RequestHistory]:
    return list(
        db.scalars(
            select(RequestHistory)
            .where(RequestHistory.request_id == request_id)
            .options(joinedload(RequestHistory.actor))
            .order_by(RequestHistory.created_at, RequestHistory.id)
        )
    )


@app.get("/resident/requests/{request_id}")
def request_detail(request: Request, request_id: RequestID, db: DB):
    session = get_session(request, db)
    user = require_role(session, Role.RESIDENT)
    if user is None:
        return RedirectResponse("/login", status_code=303)
    service_request = get_own_request(db, request_id, user.id)
    return resident_detail_response(request, db, session, user, service_request)


def resident_detail_response(
    request,
    db,
    session,
    user,
    service_request,
    *,
    attachment_error=None,
    submission_error=None,
    status_code=200,
):
    return templates.TemplateResponse(
        request=request,
        name="request_detail.html",
        context={
            "user": user,
            "csrf_token": session.csrf_token,
            "service_request": service_request,
            "history": request_history(db, service_request.id),
            "attachment_error": attachment_error,
            "submission_error": submission_error,
        },
        status_code=status_code,
    )


@app.get("/resident/requests/{request_id}/edit")
def edit_request_page(request: Request, request_id: RequestID, db: DB):
    session = get_session(request, db)
    user = require_role(session, Role.RESIDENT)
    if user is None:
        return RedirectResponse("/login", status_code=303)
    service_request = get_own_draft(db, request_id, user.id)
    return draft_form(
        request,
        user,
        session.csrf_token,
        edit_id=service_request.id,
        text_revision=service_request.text_revision,
        location=service_request.location,
        description=service_request.description,
        map_address_id=service_request.map_address_id,
        found_address=saved_found_address(service_request),
    )


def saved_found_address(service_request: ServiceRequest) -> FoundAddress | None:
    if service_request.map_address_id != FOUND_ADDRESS_ID:
        return None
    return FoundAddress(
        address=service_request.map_address,
        latitude=service_request.latitude,
        longitude=service_request.longitude,
    )


@app.post("/resident/requests/{request_id}/edit")
def edit_request(
    request: Request,
    request_id: RequestID,
    db: DB,
    csrf_token: Annotated[str, Form()] = "",
    location: Annotated[str, Form()] = "",
    description: Annotated[str, Form()] = "",
    map_address_id: Annotated[str, Form()] = "",
    address_token: Annotated[str, Form()] = "",
    text_revision: Annotated[int, Form(ge=0, le=2147483647)] = 0,
):
    session = get_session(request, db)
    user = require_role(session, Role.RESIDENT)
    if user is None:
        return RedirectResponse("/login", status_code=303)
    check_csrf(session, csrf_token)
    get_own_draft(db, request_id, user.id)
    clean_location = location.strip()
    clean_description = description.strip()
    found_address = (
        read_address(address_token, csrf_token)
        if map_address_id == FOUND_ADDRESS_ID
        else None
    )
    address_values = map_address_values(map_address_id, found_address)
    errors = draft_form_errors(clean_location, clean_description, address_values)

    def show_form(errors: dict[str, str]):
        return draft_form(
            request,
            user,
            csrf_token,
            edit_id=request_id,
            text_revision=text_revision,
            location=location,
            description=description,
            map_address_id=map_address_id,
            found_address=found_address,
            errors=errors,
        )

    if errors:
        return show_form(errors)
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
            ServiceRequest.id == request_id,
            ServiceRequest.resident_id == user.id,
            ServiceRequest.status == RequestStatus.DRAFT,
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
        get_own_draft(db, request_id, user.id)
        return show_form(
            {"conflict": "Черновик уже изменён. Ваши правки не сохранены."}
        )
    db.commit()
    return RedirectResponse(f"/resident/requests/{request_id}", status_code=303)


@app.post("/resident/requests/{request_id}/delete")
def delete_draft(
    request: Request,
    request_id: RequestID,
    db: DB,
    csrf_token: Annotated[str, Form()] = "",
):
    session = get_session(request, db)
    user = require_role(session, Role.RESIDENT)
    if user is None:
        return RedirectResponse("/login", status_code=303)
    check_csrf(session, csrf_token)
    lock_own_draft(db, request_id, user.id)
    draft = get_own_draft(db, request_id, user.id)
    with stage_attachment_removal(settings.attachments_dir, draft.attachments):
        for attachment in draft.attachments:
            db.delete(attachment)
        db.flush()
        db.delete(draft)
        db.commit()
    return RedirectResponse("/resident", status_code=303)


@app.post("/resident/requests/{request_id}/check-ai")
def check_draft_ai(
    request: Request,
    request_id: RequestID,
    db: DB,
    csrf_token: Annotated[str, Form()] = "",
):
    session = get_session(request, db)
    user = require_role(session, Role.RESIDENT)
    if user is None:
        return RedirectResponse("/login", status_code=303)
    check_csrf(session, csrf_token)
    resident_id = user.id
    draft = get_own_draft(db, request_id, resident_id)
    redirect = RedirectResponse(f"/resident/requests/{request_id}", status_code=303)
    previous_status = draft.ai_check_status
    if previous_status in (AICheckStatus.READY, AICheckStatus.NEEDS_DETAILS):
        return redirect
    revision = draft.text_revision
    address, location, description = (
        draft.map_address,
        draft.location,
        draft.description,
    )
    # Освобождаем подключение к БД перед ожиданием модели.
    db.rollback()

    try:
        review = review_request(
            settings, address=address, location=location, description=description
        )
    except OllamaError:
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
            ServiceRequest.id == request_id,
            ServiceRequest.resident_id == resident_id,
            ServiceRequest.status == RequestStatus.DRAFT,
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
    return redirect


@app.post("/resident/requests/{request_id}/submit")
def submit_request(
    request: Request,
    request_id: RequestID,
    db: DB,
    csrf_token: Annotated[str, Form()] = "",
    mode: Annotated[Literal["checked", "manual"], Form()] = "checked",
):
    session = get_session(request, db)
    user = require_role(session, Role.RESIDENT)
    if user is None:
        return RedirectResponse("/login", status_code=303)
    check_csrf(session, csrf_token)
    submitted_at = utc_now()
    required_check = (
        AICheckStatus.UNAVAILABLE if mode == "manual" else AICheckStatus.READY
    )
    # Условный UPDATE допускает только одну отправку, в том числе параллельную.
    result = db.execute(
        update(ServiceRequest)
        .where(
            ServiceRequest.id == request_id,
            ServiceRequest.resident_id == user.id,
            ServiceRequest.status == RequestStatus.DRAFT,
            ServiceRequest.ai_check_status == required_check,
        )
        .values(status=RequestStatus.NEW, updated_at=submitted_at)
    )
    if result.rowcount == 1:
        db.add(
            RequestHistory(
                request_id=request_id,
                actor_id=user.id,
                previous_status=RequestStatus.DRAFT,
                new_status=RequestStatus.NEW,
                created_at=submitted_at,
            )
        )
        db.commit()
    else:
        service_request = get_own_request(db, request_id, user.id)
        if service_request.status == RequestStatus.DRAFT:
            return resident_detail_response(
                request,
                db,
                session,
                user,
                service_request,
                submission_error="Проверьте заявку и выберите способ отправки.",
                status_code=409,
            )
    return RedirectResponse(f"/resident/requests/{request_id}", status_code=303)


@app.get("/dispatcher")
def dispatcher(request: Request, db: DB, status: str = ""):
    session = get_session(request, db)
    user = require_role(session, Role.DISPATCHER)
    if user is None:
        return RedirectResponse("/login", status_code=303)
    if status and status not in DISPATCHER_STATUSES:
        raise HTTPException(status_code=422, detail="Недопустимый фильтр статуса")
    query = request_list_query().where(ServiceRequest.status.in_(DISPATCHER_STATUSES))
    if status:
        query = query.where(ServiceRequest.status == RequestStatus(status))
    service_requests = db.scalars(
        query.order_by(ServiceRequest.created_at.desc(), ServiceRequest.id.desc())
    ).all()
    return templates.TemplateResponse(
        request=request,
        name="dispatcher.html",
        context={
            "user": user,
            "csrf_token": session.csrf_token,
            "service_requests": service_requests,
            "selected_status": status,
            "status_options": DISPATCHER_STATUSES,
        },
    )


@app.get("/dispatcher/analytics", response_class=HTMLResponse)
def dispatcher_analytics(request: Request, db: DB):
    session = get_session(request, db)
    user = require_role(session, Role.DISPATCHER)
    if user is None:
        return RedirectResponse("/login", status_code=303)
    return templates.TemplateResponse(
        request=request,
        name="dispatcher_analytics.html",
        context={
            "user": user,
            "csrf_token": session.csrf_token,
            "analytics": get_request_analytics(db, utc_now()),
        },
    )


@app.get("/dispatcher/requests/{request_id}")
def dispatcher_request_detail(request: Request, request_id: RequestID, db: DB):
    session = get_session(request, db)
    user = require_role(session, Role.DISPATCHER)
    if user is None:
        return RedirectResponse("/login", status_code=303)
    service_request = get_dispatcher_request(db, request_id)
    return dispatcher_detail_response(request, db, session, user, service_request)


def get_dispatcher_request(db: Session, request_id: int) -> ServiceRequest:
    service_request = db.scalar(
        select(ServiceRequest)
        .where(
            ServiceRequest.id == request_id,
            ServiceRequest.status.in_(DISPATCHER_STATUSES),
        )
        .options(joinedload(ServiceRequest.resident))
    )
    if service_request is None:
        raise HTTPException(status_code=404, detail="Заявка не найдена")
    return service_request


def dispatcher_detail_response(
    request,
    db,
    session,
    user,
    service_request,
    *,
    assignment_error=None,
    closing_comment="",
    closing_error=None,
    status_code=200,
):
    return templates.TemplateResponse(
        request=request,
        name="request_detail.html",
        context={
            "user": user,
            "csrf_token": session.csrf_token,
            "service_request": service_request,
            "history": request_history(db, service_request.id),
            "executors": db.scalars(
                select(Executor).order_by(Executor.name, Executor.id)
            ).all()
            if service_request.status == RequestStatus.NEW
            else [],
            "assignment_error": assignment_error,
            "closing_comment": closing_comment,
            "closing_error": closing_error,
        },
        status_code=status_code,
    )


@app.post("/dispatcher/requests/{request_id}/start")
def start_request(
    request: Request,
    request_id: RequestID,
    db: DB,
    csrf_token: Annotated[str, Form()] = "",
    executor_id: Annotated[str, Form()] = "",
):
    session = get_session(request, db)
    user = require_role(session, Role.DISPATCHER)
    if user is None:
        return RedirectResponse("/login", status_code=303)
    check_csrf(session, csrf_token)
    service_request = get_dispatcher_request(db, request_id)
    if service_request.status != RequestStatus.NEW:
        raise HTTPException(
            status_code=409, detail="В работу можно взять только новую заявку"
        )
    # Ограничиваем число до преобразования и SQL (integer в PostgreSQL).
    valid_id = (
        1 <= len(executor_id) <= 10
        and executor_id.isascii()
        and executor_id.isdecimal()
        and 1 <= int(executor_id) <= 2147483647
    )
    executor = db.get(Executor, int(executor_id)) if valid_id else None
    if executor is None:
        return dispatcher_detail_response(
            request,
            db,
            session,
            user,
            service_request,
            assignment_error="Выберите существующего исполнителя из справочника.",
            status_code=422,
        )
    started_at = utc_now()
    # Только один диспетчер может выполнить переход, даже из устаревшей формы.
    result = db.execute(
        update(ServiceRequest)
        .where(
            ServiceRequest.id == request_id, ServiceRequest.status == RequestStatus.NEW
        )
        .values(
            executor_id=executor.id,
            status=RequestStatus.IN_PROGRESS,
            updated_at=started_at,
        )
    )
    if result.rowcount != 1:
        raise HTTPException(
            status_code=409, detail="В работу можно взять только новую заявку"
        )
    db.add(
        RequestHistory(
            request_id=request_id,
            actor_id=user.id,
            previous_status=RequestStatus.NEW,
            new_status=RequestStatus.IN_PROGRESS,
            comment=f"Назначен исполнитель: {executor.name}.",
            created_at=started_at,
        )
    )
    db.commit()
    return RedirectResponse(f"/dispatcher/requests/{request_id}", status_code=303)


@app.post("/dispatcher/requests/{request_id}/close")
def close_request(
    request: Request,
    request_id: RequestID,
    db: DB,
    csrf_token: Annotated[str, Form()] = "",
    closing_comment: Annotated[str, Form()] = "",
):
    session = get_session(request, db)
    user = require_role(session, Role.DISPATCHER)
    if user is None:
        return RedirectResponse("/login", status_code=303)
    check_csrf(session, csrf_token)
    service_request = get_dispatcher_request(db, request_id)
    status_error = "Закрыть можно только заявку в работе"
    if service_request.status != RequestStatus.IN_PROGRESS:
        raise HTTPException(status_code=409, detail=status_error)

    comment = closing_comment.strip()
    error = None
    if not comment:
        error = "Укажите итоговый комментарий."
    elif "\x00" in comment:
        error = "Комментарий не должен содержать нулевой символ."
    elif len(comment) > 10000:
        error = "Комментарий должен содержать не более 10000 символов."
    if error:
        return dispatcher_detail_response(
            request,
            db,
            session,
            user,
            service_request,
            closing_comment=closing_comment,
            closing_error=error,
            status_code=422,
        )

    closed_at = utc_now()
    result = db.execute(
        update(ServiceRequest)
        .where(
            ServiceRequest.id == request_id,
            ServiceRequest.status == RequestStatus.IN_PROGRESS,
        )
        .values(
            status=RequestStatus.CLOSED, closing_comment=comment, updated_at=closed_at
        )
    )
    if result.rowcount != 1:
        raise HTTPException(status_code=409, detail=status_error)
    db.add(
        RequestHistory(
            request_id=request_id,
            actor_id=user.id,
            previous_status=RequestStatus.IN_PROGRESS,
            new_status=RequestStatus.CLOSED,
            comment=comment,
            created_at=closed_at,
        )
    )
    db.commit()
    return RedirectResponse(f"/dispatcher/requests/{request_id}", status_code=303)


def get_attachment(db: Session, request_id: int, attachment_id: int) -> Attachment:
    attachment = db.scalar(
        select(Attachment).where(
            Attachment.id == attachment_id, Attachment.request_id == request_id
        )
    )
    if attachment is None:
        raise HTTPException(status_code=404, detail="Вложение не найдено")
    return attachment


@app.post("/resident/requests/{request_id}/attachments")
def upload_attachment(
    request: Request,
    request_id: RequestID,
    db: DB,
    form: Annotated[FormData, Depends(attachment_form)],
):
    session = get_session(request, db)
    user = require_role(session, Role.RESIDENT)
    if user is None:
        return RedirectResponse("/login", status_code=303)
    csrf_token = form.get("csrf_token")
    check_csrf(session, csrf_token if isinstance(csrf_token, str) else "")
    draft = get_own_draft(db, request_id, user.id)
    file = form.get("file")

    try:
        if not isinstance(file, UploadFile):
            raise AttachmentError("Выберите файл.")
        media_type, size, filename = validate_upload(file)
        lock_own_draft(db, request_id, user.id)
        if len(draft.attachments) >= MAX_ATTACHMENTS:
            raise AttachmentError(
                f"К заявке можно приложить до {MAX_ATTACHMENTS} файлов."
            )
        save_attachment(
            db,
            settings.attachments_dir,
            Attachment(
                request_id=request_id,
                filename=filename,
                media_type=media_type,
                size=size,
            ),
            file,
        )
    except AttachmentError as error:
        db.rollback()
        return resident_detail_response(
            request,
            db,
            session,
            user,
            draft,
            attachment_error=str(error),
            status_code=422,
        )
    return RedirectResponse(f"/resident/requests/{request_id}", status_code=303)


@app.post("/resident/requests/{request_id}/attachments/{attachment_id}/delete")
def delete_attachment(
    request: Request,
    request_id: RequestID,
    attachment_id: RequestID,
    db: DB,
    csrf_token: Annotated[str, Form()] = "",
):
    session = get_session(request, db)
    user = require_role(session, Role.RESIDENT)
    if user is None:
        return RedirectResponse("/login", status_code=303)
    check_csrf(session, csrf_token)
    lock_own_draft(db, request_id, user.id)
    attachment = get_attachment(db, request_id, attachment_id)
    with stage_attachment_removal(settings.attachments_dir, [attachment]):
        db.delete(attachment)
        db.commit()
    return RedirectResponse(f"/resident/requests/{request_id}", status_code=303)


@app.get("/requests/{request_id}/attachments/{attachment_id}")
def download_attachment(
    request: Request,
    request_id: RequestID,
    attachment_id: RequestID,
    db: DB,
    resources: Annotated[ExitStack, Depends(download_resources)],
):
    session = get_session(request, db)
    if session is None or session.user is None:
        return RedirectResponse("/login", status_code=303)
    if session.user.role == Role.DISPATCHER:
        get_dispatcher_request(db, request_id)
    else:
        get_own_request(db, request_id, session.user.id)
    attachment = get_attachment(db, request_id, attachment_id)
    return attachment_response(settings.attachments_dir, attachment, resources)
