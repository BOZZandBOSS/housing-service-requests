from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import and_, case, func, null, or_, select
from sqlalchemy.orm import Session, aliased

from app.models import (
    DISPATCHER_STATUSES,
    RequestHistory,
    RequestStatus,
    ServiceRequest,
)

MOSCOW = ZoneInfo("Europe/Moscow")
PERIOD_DAYS = 30


@dataclass
class DailyRequests:
    day: date
    submitted: int = 0
    closed: int = 0


@dataclass
class RequestAnalytics:
    status_counts: dict[RequestStatus, int]
    days: list[DailyRequests]
    average_closing_time: timedelta | None

    @property
    def peak(self) -> int:
        return max(max(day.submitted, day.closed) for day in self.days)

    @property
    def closing_time_label(self) -> str:
        if self.average_closing_time is None:
            return "Нет данных"
        minutes = int(self.average_closing_time.total_seconds()) // 60
        days, minutes = divmod(minutes, 24 * 60)
        hours, minutes = divmod(minutes, 60)
        return (
            " ".join(
                f"{value} {unit}"
                for value, unit in ((days, "дн."), (hours, "ч"), (minutes, "мин"))
                if value
            )
            or "Меньше минуты"
        )


def get_request_analytics(db: Session, now: datetime) -> RequestAnalytics:
    today = now.astimezone(MOSCOW).date()
    first_day = today - timedelta(days=PERIOD_DAYS - 1)
    start = datetime.combine(first_day, time.min, MOSCOW).astimezone(UTC)
    end = datetime.combine(today + timedelta(days=1), time.min, MOSCOW).astimezone(UTC)
    days = {
        day: DailyRequests(day)
        for day in (first_day + timedelta(days=i) for i in range(PERIOD_DAYS))
    }

    submission = aliased(RequestHistory)
    submitted_at = (
        select(func.min(submission.created_at))
        .where(
            submission.request_id == RequestHistory.request_id,
            submission.previous_status == RequestStatus.DRAFT,
            submission.new_status == RequestStatus.NEW,
            submission.created_at <= RequestHistory.created_at,
        )
        .correlate(RequestHistory)
        .scalar_subquery()
    )
    events = (
        select(
            RequestHistory.new_status,
            null(),
            RequestHistory.created_at,
            case((RequestHistory.new_status == RequestStatus.CLOSED, submitted_at)),
        )
        .join(ServiceRequest)
        .where(
            ServiceRequest.status.in_(DISPATCHER_STATUSES),
            RequestHistory.created_at >= start,
            RequestHistory.created_at < end,
            or_(
                and_(
                    RequestHistory.previous_status == RequestStatus.DRAFT,
                    RequestHistory.new_status == RequestStatus.NEW,
                ),
                and_(
                    RequestHistory.previous_status == RequestStatus.IN_PROGRESS,
                    RequestHistory.new_status == RequestStatus.CLOSED,
                ),
            ),
        )
    )
    totals = (
        select(ServiceRequest.status, func.count(), null(), null())
        .where(ServiceRequest.status.in_(DISPATCHER_STATUSES))
        .group_by(ServiceRequest.status)
    )

    status_counts = dict.fromkeys(DISPATCHER_STATUSES, 0)
    total_closing_time = timedelta()
    timed_closures = 0
    # Один SQL-запрос даёт согласованный результат при параллельном закрытии.
    for status, count, occurred_at, sent_at in db.execute(events.union_all(totals)):
        if occurred_at is None:
            status_counts[status] = count
            continue

        # SQLite возвращает сохранённое UTC-время без tzinfo.
        if occurred_at.tzinfo is None:
            occurred_at = occurred_at.replace(tzinfo=UTC)
        day = days[occurred_at.astimezone(MOSCOW).date()]
        if status == RequestStatus.NEW:
            day.submitted += 1
        else:
            day.closed += 1
            if sent_at is not None:
                if sent_at.tzinfo is None:
                    sent_at = sent_at.replace(tzinfo=UTC)
                total_closing_time += occurred_at - sent_at
                timed_closures += 1

    return RequestAnalytics(
        status_counts=status_counts,
        days=list(days.values()),
        average_closing_time=(
            total_closing_time / timed_closures if timed_closures else None
        ),
    )
