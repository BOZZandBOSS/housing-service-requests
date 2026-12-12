"""JSON для входа жителя через Android с обычной серверной сессией."""

from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Header, HTTPException, Request, Response
from pydantic import BaseModel, SecretStr

from app.auth import check_csrf, login_session, require_role, sign_in, sign_out
from app.errors import AccessDenied, Conflict
from app.models import AuthSession, Role
from app.web.access import DB, current_session
from app.web.auth import delete_session_cookie, set_session_cookie

router = APIRouter(prefix="/api")
Csrf = Annotated[str, Header(alias="X-CSRF-Token")]


class Credentials(BaseModel):
    login: str
    password: SecretStr


class Resident(BaseModel):
    login: str
    role: Role


class SessionInfo(BaseModel):
    user: Resident | None
    csrf_token: str
    expires_in: int


def session_info(session: AuthSession, response: Response) -> SessionInfo:
    user = None
    if session.user is not None:
        require_role(session.user, Role.RESIDENT)
        user = Resident(login=session.user.login, role=session.user.role)
    expires = session.expires_at
    if expires.tzinfo is None:
        expires = expires.replace(tzinfo=UTC)
    response.headers["Cache-Control"] = "no-store"
    return SessionInfo(
        user=user,
        csrf_token=session.csrf_token,
        expires_in=max(0, int((expires - datetime.now(UTC)).total_seconds())),
    )


@router.get("/session")
def read_session(request: Request, response: Response, db: DB) -> SessionInfo:
    """Вернуть жителя или выдать гостевую сессию для формы входа."""
    session, token = login_session(db, current_session(request, db))
    if token is not None:
        set_session_cookie(
            response, token, request.app.state.settings.session_cookie_secure
        )
    return session_info(session, response)


@router.post("/login")
def login(
    request: Request,
    response: Response,
    db: DB,
    credentials: Credentials,
    csrf_token: Csrf = "",
) -> SessionInfo:
    session = check_csrf(current_session(request, db), csrf_token)
    if session.user is not None:
        raise Conflict("Сначала выйдите из аккаунта")
    try:
        result = sign_in(
            db,
            session,
            credentials.login,
            credentials.password.get_secret_value(),
            required_role=Role.RESIDENT,
        )
    except AccessDenied as exc:
        raise HTTPException(
            403, detail={"code": "resident_required", "message": str(exc)}
        ) from exc
    if result is None:
        raise HTTPException(401, detail="Неверный логин или пароль")
    new_session, token = result
    set_session_cookie(
        response, token, request.app.state.settings.session_cookie_secure
    )
    return session_info(new_session, response)


@router.post("/logout", status_code=204)
def logout(request: Request, response: Response, db: DB, csrf_token: Csrf = "") -> None:
    session = current_session(request, db)
    if session is None or session.user is None:
        raise HTTPException(401, detail="Сессия завершена")
    require_role(session.user, Role.RESIDENT)
    sign_out(db, check_csrf(session, csrf_token))
    delete_session_cookie(response, request.app.state.settings.session_cookie_secure)
