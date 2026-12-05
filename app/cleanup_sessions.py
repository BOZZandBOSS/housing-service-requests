"""Удалить просроченные серверные сессии по явной команде."""

from sqlalchemy import delete

from app.database import get_session_factory
from app.models import AuthSession, utc_now


def main() -> None:
    with get_session_factory().begin() as db:
        result = db.execute(
            delete(AuthSession).where(AuthSession.expires_at <= utc_now())
        )
        deleted = result.rowcount
    print(f"Удалено просроченных сессий: {deleted}")


if __name__ == "__main__":
    main()
