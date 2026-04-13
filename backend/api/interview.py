from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, status
from fastapi.responses import StreamingResponse

from api.deps import get_current_user
from core.llm import ollama_client
from schemas.interview import (
    InterviewAnswerSubmission,
    InterviewSessionCreate,
    InterviewSessionResponse,
    LiveTurnResponse,
    SessionStatusResponse,
)
from services.interview_engine import interview_engine_service


router = APIRouter(prefix="/interview", tags=["Interview"])


@router.post("/sessions", response_model=InterviewSessionResponse, status_code=status.HTTP_201_CREATED)
async def create_session(payload: InterviewSessionCreate, current_user: dict = Depends(get_current_user)) -> InterviewSessionResponse:
    return await interview_engine_service.create_session(user_id=current_user["_id"], payload=payload)


@router.get("/sessions", response_model=list[InterviewSessionResponse])
async def list_sessions(current_user: dict = Depends(get_current_user)) -> list[InterviewSessionResponse]:
    rows = await interview_engine_service.list_user_sessions(user_id=current_user["_id"])
    response: list[InterviewSessionResponse] = []

    for row in rows:
        response.append(
            InterviewSessionResponse(
                id=row["_id"],
                role=row["role"],
                company=row["company"],
                mode=row["mode"],
                difficulty=row["difficulty"],
                state=row["state"],
                status=row["status"],
                duration_minutes=row["duration_minutes"],
                created_at=row["created_at"],
            )
        )

    return response


@router.post("/sessions/{session_id}/start", response_model=LiveTurnResponse)
async def start_session(session_id: str, current_user: dict = Depends(get_current_user)) -> LiveTurnResponse:
    return await interview_engine_service.start_session(session_id=session_id, user_id=current_user["_id"])


@router.post("/sessions/{session_id}/answer", response_model=LiveTurnResponse)
async def submit_answer(
    session_id: str,
    payload: InterviewAnswerSubmission,
    background_tasks: BackgroundTasks,
    current_user: dict = Depends(get_current_user),
) -> LiveTurnResponse:
    return await interview_engine_service.submit_answer(
        session_id=session_id,
        user_id=current_user["_id"],
        payload=payload,
        background_tasks=background_tasks,
    )


@router.get("/sessions/{session_id}/status", response_model=SessionStatusResponse)
async def session_status(session_id: str, current_user: dict = Depends(get_current_user)) -> SessionStatusResponse:
    return await interview_engine_service.get_session_status(session_id=session_id, user_id=current_user["_id"])


@router.get("/sessions/{session_id}/question-stream")
async def stream_current_question(session_id: str, current_user: dict = Depends(get_current_user)) -> StreamingResponse:
    status_response = await interview_engine_service.get_session_status(session_id=session_id, user_id=current_user["_id"])
    if not status_response.current_question:
        raise HTTPException(status_code=404, detail="Current question not available")

    prompt = f"Rephrase this interview question naturally in one or two lines: {status_response.current_question.text}"

    async def event_stream():
        async for chunk in ollama_client.stream_text(prompt=prompt, system="Return plain text only."):
            yield chunk

    return StreamingResponse(event_stream(), media_type="text/plain")
