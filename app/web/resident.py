"""Кабинет жителя и формы черновика."""

from dataclasses import dataclass
from typing import Annotated

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import RedirectResponse

from app import drafts, workflow
from app.errors import Conflict, InvalidInput
from app.geocoding import (
    FOUND_ADDRESS_ID,
    GeocodingError,
    nearest_house,
    read_address,
    sign_address,
)
from app.models import Role
from app.requests import MAX_ID, get_own_draft, list_requests
from app.web.access import DB, Account, RequestID, require_account
from app.web.views import detail_response, resident_redirect, templates

router = APIRouter(prefix="/resident")


@router.get("")
def resident(request: Request, db: DB):
    account = require_account(request, db, Role.RESIDENT)
    return templates.TemplateResponse(
        request=request,
        name="resident.html",
        context={
            "user": account.user,
            "csrf_token": account.csrf_token,
            "service_requests": list_requests(db, account.user),
        },
    )


@router.get("/requests/new")
def new_request(request: Request, db: DB):
    account = require_account(request, db, Role.RESIDENT)
    return draft_form(request, account)


@router.post("/requests/address-lookup")
def lookup_address(
    request: Request,
    db: DB,
    latitude: Annotated[float, Form(ge=-90, le=90)],
    longitude: Annotated[float, Form(ge=-180, le=180)],
    csrf_token: Annotated[str, Form()] = "",
):
    require_account(request, db, Role.RESIDENT, csrf_token, redirect=False)
    db.rollback()
    try:
        address = nearest_house(latitude, longitude)
    except GeocodingError:
        raise HTTPException(status_code=503, detail="Поиск адреса недоступен") from None
    if address is None:
        return None
    return {**address.model_dump(), "token": sign_address(address, csrf_token)}


@dataclass
class DraftForm:
    csrf_token: Annotated[str, Form()] = ""
    location: Annotated[str, Form()] = ""
    description: Annotated[str, Form()] = ""
    map_address_id: Annotated[str, Form()] = ""
    address_token: Annotated[str, Form()] = ""

    def to_input(self) -> drafts.DraftInput:
        found = (
            read_address(self.address_token, self.csrf_token)
            if self.map_address_id == FOUND_ADDRESS_ID
            else None
        )
        return drafts.DraftInput(
            self.location, self.description, self.map_address_id, found
        )


def draft_form(
    request: Request,
    account: Account,
    *,
    edit_id: int | None = None,
    text_revision: int = 0,
    data: drafts.DraftInput = drafts.DraftInput("", ""),
    errors: dict[str, str] | None = None,
):
    csrf_token = account.csrf_token
    status_code = 200
    if errors:
        status_code = 409 if "conflict" in errors else 422
    return templates.TemplateResponse(
        request=request,
        name="request_form.html",
        context={
            "user": account.user,
            "csrf_token": csrf_token,
            "edit_id": edit_id,
            "text_revision": text_revision,
            "location": data.location,
            "description": data.description,
            "map_address_id": data.map_address_id,
            "found_address": data.found_address,
            "address_token": sign_address(data.found_address, csrf_token)
            if data.found_address
            else "",
            "errors": errors or {},
        },
        status_code=status_code,
    )


def save_form(
    request: Request,
    db: DB,
    form: DraftForm,
    *,
    edit_id: int | None = None,
    text_revision: int = 0,
):
    account = require_account(request, db, Role.RESIDENT, form.csrf_token)
    data = form.to_input()
    try:
        if edit_id is None:
            request_id = drafts.create_draft(db, account.user, data)
        else:
            drafts.edit_draft(db, account.user, edit_id, data, text_revision)
            request_id = edit_id
    except InvalidInput as exc:
        errors = exc.errors
    except Conflict as exc:
        errors = {"conflict": str(exc)}
    else:
        return resident_redirect(request_id)

    return draft_form(
        request,
        account,
        edit_id=edit_id,
        text_revision=text_revision,
        data=data,
        errors=errors,
    )


@router.post("/requests")
def create_request(
    request: Request,
    db: DB,
    form: Annotated[DraftForm, Depends()],
):
    return save_form(request, db, form)


@router.get("/requests/{request_id}")
def request_detail(request: Request, request_id: RequestID, db: DB):
    account = require_account(request, db, Role.RESIDENT)
    return detail_response(request, db, account, request_id)


@router.get("/requests/{request_id}/edit")
def edit_request_page(request: Request, request_id: RequestID, db: DB):
    account = require_account(request, db, Role.RESIDENT)
    draft = get_own_draft(db, account.user, request_id)
    return draft_form(
        request,
        account,
        edit_id=draft.id,
        text_revision=draft.text_revision,
        data=drafts.DraftInput.from_draft(draft),
    )


@router.post("/requests/{request_id}/edit")
def edit_request(
    request: Request,
    request_id: RequestID,
    db: DB,
    form: Annotated[DraftForm, Depends()],
    text_revision: Annotated[int, Form(ge=0, le=MAX_ID)] = 0,
):
    return save_form(request, db, form, edit_id=request_id, text_revision=text_revision)


@router.post("/requests/{request_id}/delete")
def delete_draft(
    request: Request,
    request_id: RequestID,
    db: DB,
    csrf_token: Annotated[str, Form()] = "",
):
    account = require_account(request, db, Role.RESIDENT, csrf_token)
    drafts.delete_draft(
        db, account.user, request_id, request.app.state.settings.attachments_dir
    )
    return RedirectResponse("/resident", status_code=303)


@router.post("/requests/{request_id}/check-ai")
def check_draft_ai(
    request: Request,
    request_id: RequestID,
    db: DB,
    csrf_token: Annotated[str, Form()] = "",
):
    account = require_account(request, db, Role.RESIDENT, csrf_token)
    drafts.check_draft_ai(db, account.user, request_id, request.app.state.settings)
    return resident_redirect(request_id)


@router.post("/requests/{request_id}/submit")
def submit_request(
    request: Request,
    request_id: RequestID,
    db: DB,
    csrf_token: Annotated[str, Form()] = "",
    mode: Annotated[workflow.SubmissionMode, Form()] = "checked",
):
    account = require_account(request, db, Role.RESIDENT, csrf_token)
    try:
        workflow.submit_request(db, account.user, request_id, mode)
    except Conflict as error:
        return detail_response(
            request,
            db,
            account,
            request_id,
            submission_error=str(error),
            status_code=409,
        )
    return resident_redirect(request_id)
