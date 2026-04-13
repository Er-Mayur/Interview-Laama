from __future__ import annotations

from datetime import datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30), name="Asia/Kolkata")
UTC = timezone.utc


def now_ist() -> datetime:
    return datetime.now(IST)


def ensure_ist_datetime(value: datetime) -> datetime:
    if value.tzinfo is None:
        # MongoDB stores naive datetimes as UTC; interpret naive values as UTC before converting.
        return value.replace(tzinfo=UTC).astimezone(IST)
    return value.astimezone(IST)


def parse_datetime_to_ist(value: object) -> datetime | None:
    if isinstance(value, datetime):
        return ensure_ist_datetime(value)

    if isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
        return ensure_ist_datetime(parsed)

    return None
