"""Пароли и серверные сессии для входа."""

import hashlib
import hmac
import re
import secrets
from datetime import UTC, datetime, timedelta

from pwdlib import PasswordHash
from pwdlib.exceptions import UnknownHashError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.errors import AccessDenied
from app.models import AuthSession, Role, User

password_hash = PasswordHash.recommended()
SESSION_SECONDS = 8 * 60 * 60
TOKEN_PATTERN = re.compile(r"[A-Za-z0-9_-]{43}\Z")


def hash_password(password: str) -> str:
    return password_hash.hash(password)


def verify_password(password: str, hashed: str) -> bool:
    try:
        return password_hash.verify(password, hashed)
    except (UnknownHashError, ValueError):
        # Повреждённый или неизвестный формат хеша не должен приводить к ошибке 500.
        return False


def digest(token: str) -> str:
    return hashlib.sha256(token.encode("ascii")).hexdigest()


def create_session(db: Session, user: User | None = None) -> tuple[AuthSession, str]:
    token = secrets.token_urlsafe(32)
    session = AuthSession(
        token_digest=digest(token),
        user=user,
        csrf_token=secrets.token_urlsafe(32),
        expires_at=datetime.now(UTC) + timedelta(seconds=SESSION_SECONDS),
    )
    db.add(session)
    return session, token


def get_session(db: Session, token: str) -> AuthSession | None:
    if not TOKEN_PATTERN.fullmatch(token):
        return None
    session = db.scalar(
        select(AuthSession).where(AuthSession.token_digest == digest(token))
    )
    if session is None:
        return None
    expires_at = session.expires_at
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=UTC)
    if expires_at <= datetime.now(UTC):
        return None
    return session


def login_session(
    db: Session, current: AuthSession | None
) -> tuple[AuthSession, str | None]:
    """Токен для cookie нужен только при создании новой гостевой сессии."""
    if current is not None:
        return current, None
    session, token = create_session(db)
    db.commit()
    return session, token


def check_csrf(session: AuthSession | None, token: str) -> AuthSession:
    if (
        session is None
        or not TOKEN_PATTERN.fullmatch(token)
        or not hmac.compare_digest(session.csrf_token, token)
    ):
        raise AccessDenied("Недействительный токен формы")
    return session


def require_role(user: User, role: Role) -> None:
    if user.role != role:
        raise AccessDenied("Доступ запрещён")


def sign_in(
    db: Session,
    session: AuthSession,
    login: str,
    password: str,
    *,
    required_role: Role | None = None,
) -> tuple[AuthSession, str] | None:
    if len(login) > 255 or "\x00" in login:
        return None
    user = db.scalar(select(User).where(User.login == login))
    if user is None or not verify_password(password, user.password_hash):
        return None
    if required_role is not None:
        require_role(user, required_role)
    db.delete(session)
    new_session, token = create_session(db, user)
    db.commit()
    return new_session, token


def sign_out(db: Session, session: AuthSession) -> None:
    if session.user is None:
        raise AccessDenied("Доступ запрещён")
    db.delete(session)
    db.commit()
