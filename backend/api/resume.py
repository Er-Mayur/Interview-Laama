from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status

from api.deps import get_current_user
from core.config import settings
from core.timezone import now_ist
from db.database import get_database
from db.models import RESUMES_COLLECTION
from schemas.resume import ResumeParseResponse
from services.resume_parser import resume_parser_service


router = APIRouter(prefix="/resume", tags=["Resume"])


@router.post("/parse", response_model=ResumeParseResponse, status_code=status.HTTP_201_CREATED)
async def parse_resume(
    file: UploadFile = File(...),
    current_user: dict = Depends(get_current_user),
) -> ResumeParseResponse:
    if not file.filename:
        raise HTTPException(status_code=400, detail="File name is required")

    if not file.filename.lower().endswith(".pdf"):
        raise HTTPException(status_code=400, detail="Only PDF resume uploads are supported")

    file_bytes = await file.read()
    max_bytes = settings.max_upload_mb * 1024 * 1024
    if len(file_bytes) > max_bytes:
        raise HTTPException(status_code=413, detail=f"File is too large. Max {settings.max_upload_mb} MB")

    try:
        parsed, extracted_text = await resume_parser_service.parse_resume_pdf(file_bytes)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    db = get_database()
    now = now_ist()

    resume_doc = {
        "user_id": current_user["_id"],
        "file_name": file.filename,
        "mime_type": file.content_type or "application/pdf",
        "parsed": parsed.model_dump(),
        "raw_text": extracted_text,
        "created_at": now,
        "updated_at": now,
    }

    result = await db[RESUMES_COLLECTION].insert_one(resume_doc)

    return ResumeParseResponse(
        id=str(result.inserted_id),
        file_name=file.filename,
        parsed=parsed,
        created_at=now,
    )
