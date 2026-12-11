"""Список, аналитика и действия диспетчера."""

from typing import Annotated

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from app import models, workflow
from app.analytics import get_request_analytics
from app.errors import InvalidInput
from app.models import DISPATCHER_STATUSES, Role
from app.requests import list_requests
from app.web.access import DB, RequestID, require_account
from app.web.views import detail_response, templates

router = APIRouter(prefix="/dispatcher")


@router.get("")
def dispatcher(request: Request, db: DB, status: str = ""):
    account = require_account(request, db, Role.DISPATCHER)
    try:
        service_requests = list_requests(db, account.user, status)
    except InvalidInput as exc:
        raise HTTPException(422, detail=exc.errors["status"]) from exc
    return templates.TemplateResponse(
        request=request,
        name="dispatcher.html",
        context={
            "user": account.user,
            "csrf_token": account.csrf_token,
            "service_requests": service_requests,
            "selected_status": status,
            "status_options": DISPATCHER_STATUSES,
        },
    )


@router.get("/analytics", response_class=HTMLResponse)
def dispatcher_analytics(request: Request, db: DB):
    account = require_account(request, db, Role.DISPATCHER)
    return templates.TemplateResponse(
        request=request,
        name="dispatcher_analytics.html",
        context={
            "user": account.user,
            "csrf_token": account.csrf_token,
            "analytics": get_request_analytics(db, models.utc_now()),
        },
    )


@router.get("/requests/{request_id}")
def dispatcher_request_detail(request: Request, request_id: RequestID, db: DB):
    account = require_account(request, db, Role.DISPATCHER)
    return detail_response(request, db, account, request_id)


def parse_executor_id(value: str) -> int | None:
    # Слишком длинные строки и знаки отклоняем до преобразования в число.
    if not (1 <= len(value) <= 10 and value.isascii() and value.isdecimal()):
        return None
    return int(value)


@router.post("/requests/{request_id}/start")
def start_request(
    request: Request,
    request_id: RequestID,
    db: DB,
    csrf_token: Annotated[str, Form()] = "",
    executor_id: Annotated[str, Form()] = "",
):
    account = require_account(request, db, Role.DISPATCHER, csrf_token)
    try:
        workflow.start_request(
            db, account.user, request_id, parse_executor_id(executor_id)
        )
    except InvalidInput as exc:
        return detail_response(
            request,
            db,
            account,
            request_id,
            assignment_error=exc.errors["executor_id"],
            status_code=422,
        )
    return RedirectResponse(f"/dispatcher/requests/{request_id}", status_code=303)


@router.post("/requests/{request_id}/close")
def close_request(
    request: Request,
    request_id: RequestID,
    db: DB,
    csrf_token: Annotated[str, Form()] = "",
    closing_comment: Annotated[str, Form()] = "",
):
    account = require_account(request, db, Role.DISPATCHER, csrf_token)
    try:
        workflow.close_request(db, account.user, request_id, closing_comment)
    except InvalidInput as exc:
        return detail_response(
            request,
            db,
            account,
            request_id,
            closing_comment=closing_comment,
            closing_error=exc.errors["closing_comment"],
            status_code=422,
        )
    return RedirectResponse(f"/dispatcher/requests/{request_id}", status_code=303)
