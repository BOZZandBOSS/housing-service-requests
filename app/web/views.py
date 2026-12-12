"""Общие настройки Jinja2, страницы ошибок и карточка заявки."""

from fastapi import HTTPException, Request
from fastapi.exception_handlers import (
    http_exception_handler,
    request_validation_exception_handler,
)
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.attachments import MAX_ATTACHMENTS
from app.config import APP_DIR
from app.errors import AccessDenied, Conflict, NotFound
from app.geocoding import FOUND_ADDRESS_ID
from app.map_addresses import MAP_ADDRESSES
from app.models import RequestStatus, Role
from app.requests import get_request, list_executors, request_history
from app.web.access import Account, LoginRequired

templates = Jinja2Templates(directory=APP_DIR / "templates")
templates.env.globals["max_attachments"] = MAX_ATTACHMENTS
templates.env.globals["map_addresses"] = MAP_ADDRESSES
templates.env.globals["found_address_id"] = FOUND_ADDRESS_ID
templates.env.globals["status_labels"] = {
    RequestStatus.DRAFT: "Черновик",
    RequestStatus.NEW: "Новая",
    RequestStatus.IN_PROGRESS: "В работе",
    RequestStatus.CLOSED: "Закрыта",
}


def login_redirect(request: Request, exc: LoginRequired) -> RedirectResponse:
    return RedirectResponse("/login", status_code=303)


async def operation_error(
    request: Request, exc: AccessDenied | NotFound | Conflict
) -> Response:
    status = {AccessDenied: 403, NotFound: 404, Conflict: 409}[type(exc)]
    return await show_http_error(request, HTTPException(status, detail=str(exc)))


async def show_http_error(
    request: Request, exc: StarletteHTTPException | RequestValidationError
) -> Response:
    accepted = request.headers.get("accept", "").split(",")
    if request.url.path.startswith("/api/"):
        # Не возвращаем содержимое JSON с паролем при ошибке валидации.
        if isinstance(exc, RequestValidationError):
            exc = HTTPException(422, detail="Проверьте данные запроса")
        response = await http_exception_handler(request, exc)
        response.headers["Cache-Control"] = "no-store"
        return response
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


def resident_redirect(request_id: int) -> RedirectResponse:
    return RedirectResponse(f"/resident/requests/{request_id}", status_code=303)


def detail_response(
    request: Request,
    db: Session,
    account: Account,
    request_id: int,
    *,
    status_code: int = 200,
    attachment_error: str | None = None,
    submission_error: str | None = None,
    assignment_error: str | None = None,
    closing_comment: str = "",
    closing_error: str | None = None,
) -> HTMLResponse:
    item = get_request(db, account.user, request_id)
    context = {
        "user": account.user,
        "csrf_token": account.csrf_token,
        "service_request": item,
        "history": request_history(db, item),
    }
    if account.user.role == Role.DISPATCHER:
        context.update(
            executors=list_executors(db) if item.status == RequestStatus.NEW else [],
            assignment_error=assignment_error,
            closing_comment=closing_comment,
            closing_error=closing_error,
        )
    else:
        context.update(
            attachment_error=attachment_error, submission_error=submission_error
        )
    return templates.TemplateResponse(
        request=request,
        name="request_detail.html",
        context=context,
        status_code=status_code,
    )
