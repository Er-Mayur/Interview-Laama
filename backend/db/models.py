from collections.abc import Mapping
from datetime import datetime
from typing import Any

from bson import ObjectId

from core.timezone import ensure_ist_datetime

USERS_COLLECTION = "users"
RESUMES_COLLECTION = "resumes"
SESSIONS_COLLECTION = "sessions"
EVALUATIONS_COLLECTION = "evaluations"
REPORTS_COLLECTION = "reports"


def to_object_id(value: str | ObjectId) -> ObjectId:
    if isinstance(value, ObjectId):
        return value
    return ObjectId(value)


def serialize_document(document: Mapping[str, Any] | None) -> dict[str, Any] | None:
    if not document:
        return None

    serialized: dict[str, Any] = {}
    for key, value in document.items():
        if isinstance(value, ObjectId):
            serialized[key] = str(value)
        elif isinstance(value, datetime):
            serialized[key] = ensure_ist_datetime(value)
        elif isinstance(value, dict):
            nested = serialize_document(value)
            serialized[key] = nested if nested is not None else {}
        elif isinstance(value, list):
            serialized[key] = [serialize_document(item) if isinstance(item, dict) else item for item in value]
        else:
            serialized[key] = value
    return serialized
