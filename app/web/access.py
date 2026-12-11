"""Общие параметры и проверка доступа к веб-страницам."""

from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, HTTPException, Path, Request
from sqlalchemy.orm import Session

from app import auth
from app.database import get_db
from app.models import AuthSession, Role, User
from app.requests import MAX_ID

COOKIE_NAME = "session"
DB = Annotated[Session, Depends(get_db)]
RequestID = Annotated[int, Path(ge=1, le=MAX_ID)]


class LoginRequired(Exception):
    """Для продолжения нужно перейти на страницу входа."""


def current_session(request: Request, db: Session) -> AuthSession | None:
    return auth.get_session(db, request.cookies.get(COOKIE_NAME, ""))


@dataclass(frozen=True)
class Account:
    """Для защищённых страниц пользователь всегда известен."""

    user: User
    csrf_token: str


def require_account(
    request: Request,
    db: Session,
    role: Role | None = None,
    csrf_token: str = "",
    *,
    redirect: bool = True,
) -> Account:
    # Вызывается после валидации пути и формы, до любых операций с заявкой.
    session = current_session(request, db)
    if session is None or session.user is None:
        if not redirect:
            raise HTTPException(status_code=401, detail="Войдите в аккаунт жителя")
        raise LoginRequired
    if role is not None:
        auth.require_role(session.user, role)
    if request.method == "POST":
        auth.check_csrf(session, csrf_token)
    return Account(session.user, session.csrf_token)
