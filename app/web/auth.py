"""Вход, выход и cookie браузера."""

from typing import Annotated

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from app.auth import SESSION_SECONDS, check_csrf, login_session, sign_in, sign_out
from app.web.access import COOKIE_NAME, DB, current_session
from app.web.views import templates

router = APIRouter()


def set_session_cookie(response: Response, token: str, secure: bool) -> None:
    response.set_cookie(
        COOKIE_NAME,
        token,
        max_age=SESSION_SECONDS,
        httponly=True,
        secure=secure,
        samesite="lax",
        path="/",
    )


def delete_session_cookie(response: Response, secure: bool) -> None:
    response.delete_cookie(
        COOKIE_NAME,
        path="/",
        secure=secure,
        httponly=True,
        samesite="lax",
    )


@router.get("/login", response_class=HTMLResponse)
def login_page(request: Request, db: DB) -> Response:
    session, token = login_session(db, current_session(request, db))
    if session.user is not None:
        return RedirectResponse(f"/{session.user.role.value}", status_code=303)
    response = templates.TemplateResponse(
        request=request,
        name="login.html",
        context={"csrf_token": session.csrf_token, "error": None},
    )
    if token is not None:
        set_session_cookie(
            response, token, request.app.state.settings.session_cookie_secure
        )
    return response


@router.post("/login", response_class=HTMLResponse)
def login(
    request: Request,
    db: DB,
    csrf_token: Annotated[str, Form()] = "",
    login: Annotated[str, Form()] = "",
    password: Annotated[str, Form()] = "",
):
    session = check_csrf(current_session(request, db), csrf_token)

    result = sign_in(db, session, login, password)
    if result is None:
        return templates.TemplateResponse(
            request=request,
            name="login.html",
            context={
                "csrf_token": session.csrf_token,
                "error": "Неверный логин или пароль",
            },
            status_code=401,
        )

    new_session, token = result
    response = RedirectResponse(f"/{new_session.user.role.value}", status_code=303)
    set_session_cookie(
        response, token, request.app.state.settings.session_cookie_secure
    )
    return response


@router.post("/logout")
def logout(request: Request, db: DB, csrf_token: Annotated[str, Form()] = ""):
    session = check_csrf(current_session(request, db), csrf_token)

    sign_out(db, session)
    response = RedirectResponse("/login", status_code=303)
    delete_session_cookie(response, request.app.state.settings.session_cookie_secure)
    return response
