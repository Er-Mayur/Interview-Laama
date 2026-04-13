from __future__ import annotations

from datetime import date, datetime
import re
from statistics import mean
from typing import Any

from bson import ObjectId
from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, Query, UploadFile, status
from pydantic import BaseModel, Field, ValidationError

from api.deps import get_current_user
from core.config import settings
from core.timezone import ensure_ist_datetime, now_ist, parse_datetime_to_ist
from db.database import get_database
from db.models import EVALUATIONS_COLLECTION, RESUMES_COLLECTION, SESSIONS_COLLECTION, serialize_document
from schemas.interview import DifficultyLevel, InterviewAnswerSubmission, InterviewMode, InterviewSessionCreate
from schemas.resume import ResumeParsedData
from services.interview_engine import interview_engine_service
from services.resume_parser import resume_parser_service


router = APIRouter(tags=["Interviews"])


class InterviewAnswerPayload(BaseModel):
    question: str | None = None
    answer: str = Field(default="", max_length=8000)
    rawTranscript: str | None = Field(default=None, max_length=8000)


def _speech_tokens(value: str) -> list[str]:
    normalized = re.sub(r"[^a-z0-9\s]", " ", str(value or "").lower())
    normalized = re.sub(r"\s+", " ", normalized).strip()
    if not normalized:
        return []
    return [token for token in normalized.split(" ") if token]


def _is_mostly_prompt_echo(candidate: str, prompt: str) -> bool:
    candidate_tokens = _speech_tokens(candidate)
    prompt_tokens = _speech_tokens(prompt)

    if len(candidate_tokens) < 4 or len(prompt_tokens) < 4:
        return False

    candidate_text = " ".join(candidate_tokens)
    prompt_text = " ".join(prompt_tokens)

    if candidate_text == prompt_text:
        return True

    if candidate_text.startswith(prompt_text):
        return True

    if prompt_text.startswith(candidate_text) and len(candidate_tokens) >= int(len(prompt_tokens) * 0.55):
        return True

    prompt_set = set(prompt_tokens)
    overlap = sum(1 for token in candidate_tokens if token in prompt_set)
    overlap_ratio = overlap / max(1, len(candidate_tokens))
    coverage_ratio = overlap / max(1, len(prompt_tokens))
    return overlap_ratio >= 0.82 and coverage_ratio >= 0.55


def _trim_prompt_prefix(candidate: str, prompt: str) -> str:
    candidate_tokens = _speech_tokens(candidate)
    prompt_tokens = _speech_tokens(prompt)

    if not candidate_tokens or not prompt_tokens:
        return re.sub(r"\s+", " ", str(candidate or "")).strip()

    matched = 0
    max_prefix = min(len(candidate_tokens), len(prompt_tokens))
    while matched < max_prefix and candidate_tokens[matched] == prompt_tokens[matched]:
        matched += 1

    required_prefix = max(4, int(len(prompt_tokens) * 0.45))
    if matched >= required_prefix:
        return " ".join(candidate_tokens[matched:]).strip()

    return re.sub(r"\s+", " ", str(candidate or "")).strip()


def _sanitize_answer_transcript(transcript: str, prompt: str | None) -> str:
    cleaned = re.sub(r"\s+", " ", str(transcript or "")).strip()
    if not cleaned:
        return ""

    prompt_text = str(prompt or "").strip()
    if not prompt_text:
        return cleaned

    prompt_tokens = [token for token in re.findall(r"[A-Za-z0-9]+", prompt_text) if token]
    if len(prompt_tokens) < 3:
        return cleaned

    if _is_mostly_prompt_echo(cleaned, prompt_text):
        return ""

    pattern = re.compile(r"\b" + r"\W+".join(re.escape(token) for token in prompt_tokens) + r"\b", re.IGNORECASE)
    sanitized = pattern.sub(" ", cleaned)
    sanitized = re.sub(r"\s+", " ", sanitized).strip()
    sanitized = _trim_prompt_prefix(sanitized, prompt_text)

    if not sanitized:
        return ""

    if _is_mostly_prompt_echo(sanitized, prompt_text):
        return ""

    if _is_mostly_prompt_echo(cleaned, prompt_text) and len(_speech_tokens(sanitized)) < 5:
        return ""

    return sanitized


def _parse_object_id(value: str) -> ObjectId:
    try:
        return ObjectId(value)
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Interview not found") from exc


def _parse_iso_date(raw: str | None) -> date | None:
    if not raw:
        return None
    try:
        return date.fromisoformat(raw)
    except ValueError:
        return None


def _difficulty_to_backend(raw: str) -> DifficultyLevel:
    normalized = (raw or "").strip().lower()
    if normalized in {"easy"}:
        return DifficultyLevel.easy
    if normalized in {"moderate", "medium"}:
        return DifficultyLevel.medium
    if normalized in {"hard"}:
        return DifficultyLevel.hard
    return DifficultyLevel.medium


def _difficulty_to_frontend(raw: str) -> str:
    normalized = (raw or "").strip().lower()
    if normalized == "medium":
        return "Moderate"
    if normalized == "easy":
        return "Easy"
    if normalized == "hard":
        return "Hard"
    return raw or "Moderate"


def _status_to_frontend(status_value: str | None, state_value: str | None, has_questions: bool) -> str:
    status_norm = (status_value or "").strip().lower().replace(" ", "-")
    state_norm = (state_value or "").strip().lower().replace(" ", "-")

    if status_norm in {"creating", "ready", "in-progress", "completed", "interrupted", "failed", "live"}:
        return "in-progress" if status_norm == "live" else status_norm

    if status_norm in {"created", "init", "initialized"}:
        return "ready" if has_questions else "creating"

    if status_norm in {"live", "active"} or state_norm in {"asking", "listening", "processing", "evaluating"}:
        return "in-progress"

    if status_norm in {"completed", "done", "finished"} or state_norm == "completed":
        return "completed"

    if status_norm in {"interrupted", "paused"}:
        return "interrupted"

    return "ready" if has_questions else "failed"


def _jd_analysis(job_description: str) -> dict[str, Any]:
    text = (job_description or "").strip()
    length = len(text)

    quality_score = max(1, min(10, round(length / 120)))
    warning = quality_score < 5

    if warning:
        message = "Job description seems brief. Add responsibilities and required skills for stronger question quality."
        gaps = ["Add role scope, technical requirements, and outcome expectations."]
    else:
        message = "Job description quality is sufficient for tailored interview generation."
        gaps = []

    return {
        "quality_score": quality_score,
        "warning": warning,
        "message": message,
        "gaps": gaps,
    }


def _as_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _build_skill_scores(question_evaluations: list[dict[str, Any]]) -> dict[str, float]:
    if not question_evaluations:
        return {
            "technological_knowledge": 0,
            "communication": 0,
            "problem_solving": 0,
            "leadership": 0,
            "cultural_fit": 0,
        }

    technical_scores: list[float] = []
    communication_scores: list[float] = []
    confidence_scores: list[float] = []
    relevance_scores: list[float] = []
    depth_scores: list[float] = []

    for evaluation in question_evaluations:
        breakdown = evaluation.get("breakdown") or {}
        technical_scores.append(_as_float(breakdown.get("technical_accuracy")))
        communication_scores.append(_as_float(breakdown.get("communication_clarity")))
        confidence_scores.append(_as_float(breakdown.get("confidence")))
        relevance_scores.append(_as_float(breakdown.get("relevance")))
        depth_scores.append(_as_float(breakdown.get("depth")))

    def avg(values: list[float]) -> float:
        return round(mean(values), 2) if values else 0.0

    technical = avg(technical_scores)
    communication = avg(communication_scores)
    confidence = avg(confidence_scores)
    relevance = avg(relevance_scores)
    depth = avg(depth_scores)

    return {
        "technological_knowledge": technical,
        "communication": communication,
        "problem_solving": round((technical + depth) / 2, 2),
        "leadership": confidence,
        "cultural_fit": round((relevance + communication) / 2, 2),
    }


def _compute_scores(session_doc: dict[str, Any], evaluation_doc: dict[str, Any] | None) -> dict[str, Any]:
    if evaluation_doc:
        overall = _as_float(evaluation_doc.get("overall_score"), _as_float(session_doc.get("score"), 0.0))
        question_evaluations = evaluation_doc.get("question_evaluations") or []

        if question_evaluations:
            communication = []
            confidence = []
            technical = []
            relevance = []
            depth = []

            for item in question_evaluations:
                breakdown = item.get("breakdown") or {}
                communication.append(_as_float(breakdown.get("communication_clarity")))
                confidence.append(_as_float(breakdown.get("confidence")))
                technical.append(_as_float(breakdown.get("technical_accuracy")))
                relevance.append(_as_float(breakdown.get("relevance")))
                depth.append(_as_float(breakdown.get("depth")))

            fluency = round(mean(communication), 2) if communication else 0.0
            content_quality = round(mean([(t + r + d) / 3 for t, r, d in zip(technical, relevance, depth)]), 2) if technical else 0.0
            confidence_score = round(mean(confidence), 2) if confidence else 0.0
        else:
            fluency = 0.0
            content_quality = 0.0
            confidence_score = 0.0

        skills = _build_skill_scores(question_evaluations)
    else:
        overall = _as_float(session_doc.get("score"), 0.0)
        fluency = 0.0
        content_quality = 0.0
        confidence_score = 0.0
        skills = {
            "technological_knowledge": 0,
            "communication": 0,
            "problem_solving": 0,
            "leadership": 0,
            "cultural_fit": 0,
        }

    return {
        "overall": round(overall, 2),
        "fluency": round(fluency, 2),
        "content_quality": round(content_quality, 2),
        "confidence": round(confidence_score, 2),
        "skills": skills,
    }


def _split_suggestions(items: list[str]) -> tuple[list[str], list[str]]:
    technical_keywords = {
        "architecture",
        "system",
        "design",
        "algorithm",
        "code",
        "debug",
        "api",
        "database",
        "performance",
        "scal",
    }

    technical: list[str] = []
    behavioral: list[str] = []

    for suggestion in items:
        normalized = suggestion.lower()
        if any(keyword in normalized for keyword in technical_keywords):
            technical.append(suggestion)
        else:
            behavioral.append(suggestion)

    if not behavioral and technical:
        behavioral = technical[:2]
    if not technical and behavioral:
        technical = behavioral[:2]

    return behavioral[:5], technical[:5]


def _build_transcript(session_doc: dict[str, Any], evaluation_doc: dict[str, Any] | None) -> list[dict[str, Any]]:
    answers = session_doc.get("answers") or []
    if not answers:
        return []

    evaluations_by_qid: dict[str, dict[str, Any]] = {}
    if evaluation_doc:
        for item in evaluation_doc.get("question_evaluations") or []:
            question_id = str(item.get("question_id") or "")
            if question_id:
                evaluations_by_qid[question_id] = item

    transcript: list[dict[str, Any]] = []

    for answer in answers:
        question_id = str(answer.get("question_id") or "")
        evaluation = evaluations_by_qid.get(question_id, {})

        score_100 = _as_float(evaluation.get("score"), 0.0)
        score_10 = round(score_100 / 10, 2) if score_100 else 0.0

        suggestions = [str(item) for item in (evaluation.get("suggestions") or []) if str(item).strip()]
        weaknesses = [str(item) for item in (evaluation.get("weaknesses") or []) if str(item).strip()]
        strengths = [str(item) for item in (evaluation.get("strengths") or []) if str(item).strip()]

        feedback = ""
        if suggestions:
            feedback = suggestions[0]
        elif weaknesses:
            feedback = weaknesses[0]
        elif strengths:
            feedback = strengths[0]

        question_text = str(answer.get("question_text") or answer.get("question") or "").strip()
        answer_text = str(answer.get("transcript") or answer.get("answer") or "").strip()

        transcript.append(
            {
                "question": question_text,
                "answer": answer_text,
                "correctedAnswer": answer_text,
                "score": score_10,
                "feedback": feedback,
            }
        )

    return transcript


def _build_final_report(
    scores: dict[str, Any],
    transcript: list[dict[str, Any]],
    evaluation_doc: dict[str, Any] | None,
) -> dict[str, Any]:
    overall_100 = _as_float(scores.get("overall"), 0.0)
    overall_10 = round(overall_100 / 10, 2)

    strengths = [str(item) for item in (evaluation_doc or {}).get("strengths", []) if str(item).strip()]
    weaknesses = [str(item) for item in (evaluation_doc or {}).get("weaknesses", []) if str(item).strip()]
    suggestions = [str(item) for item in (evaluation_doc or {}).get("suggestions", []) if str(item).strip()]

    behavioral_suggestions, technical_suggestions = _split_suggestions(suggestions)

    if overall_100 >= 80:
        summary_text = "Strong interview performance with clear structure and solid technical reasoning."
    elif overall_100 >= 60:
        summary_text = "Good baseline performance with room to improve depth and precision in explanations."
    elif overall_100 > 0:
        summary_text = "Developing performance. Focus on concise structure and concrete examples to improve impact."
    else:
        summary_text = "Interview report is being prepared."

    report_questions = []
    for index, item in enumerate(transcript, start=1):
        report_questions.append(
            {
                "number": index,
                "section": "Interview",
                "questionText": item.get("question") or "",
                "userAnswer": item.get("answer") or "",
                "comment": item.get("feedback") or "",
                "suggestion": item.get("feedback") or "",
                "expectedAnswer": "",
                "score": int(round(_as_float(item.get("score"), 0.0))),
            }
        )

    return {
        "overall_score": overall_10,
        "summary": summary_text,
        "summary_text": summary_text,
        "behavioral_suggestions": behavioral_suggestions,
        "technical_suggestions": technical_suggestions,
        "skill_scores": scores.get("skills") or {},
        "strengths": strengths,
        "weaknesses": weaknesses,
        "suggestions": suggestions,
        "questions": report_questions,
    }


def _build_resume_snapshot(parsed_resume: ResumeParsedData, current_user: dict[str, Any]) -> dict[str, Any]:
    personal_info = parsed_resume.personal_info.model_dump()
    if not personal_info.get("name"):
        personal_info["name"] = current_user.get("name", "")
    if not personal_info.get("email"):
        personal_info["email"] = current_user.get("email", "")

    education_entries: list[dict[str, Any]] = []
    for entry in parsed_resume.education:
        duration_label = ""
        if entry.duration.start or entry.duration.end:
            duration_label = " - ".join([part for part in [entry.duration.start, entry.duration.end] if part])

        education_entries.append(
            {
                "degree": entry.degree or "",
                "institution": entry.institution or "",
                "year": entry.year or duration_label,
                "gpa": entry.cgpa or entry.percentage or "",
            }
        )

    experience_entries: list[dict[str, Any]] = []
    for entry in parsed_resume.experience:
        duration_label = ""
        if entry.duration.start or entry.duration.end:
            duration_label = " - ".join([part for part in [entry.duration.start, entry.duration.end] if part])

        experience_entries.append(
            {
                "title": entry.title or "",
                "company": entry.company or "",
                "duration": duration_label,
                "bullets": entry.responsibilities,
            }
        )

    project_entries: list[dict[str, Any]] = []
    for entry in parsed_resume.projects:
        description = entry.description or ""
        if not description and entry.responsibilities:
            description = entry.responsibilities[0]

        project_entries.append(
            {
                "name": entry.name or "",
                "description": description,
                "tech_stack": entry.tech_stack,
            }
        )

    skills_map = parsed_resume.skills
    if not skills_map:
        flattened = parsed_resume.flattened_skills()
        skills_map = {"Core": flattened} if flattened else {}

    return {
        "personal_info": personal_info,
        "education": education_entries,
        "experience": experience_entries,
        "projects": project_entries,
        "skills": skills_map,
    }


def _build_interview_payload(
    session_doc: dict[str, Any],
    evaluation_doc: dict[str, Any] | None,
    *,
    include_transcript: bool,
    current_user: dict[str, Any],
    resume_doc: dict[str, Any] | None = None,
) -> dict[str, Any]:
    has_questions = bool(session_doc.get("questions"))
    status = _status_to_frontend(session_doc.get("status"), session_doc.get("state"), has_questions)

    scores = _compute_scores(session_doc, evaluation_doc)
    transcript = _build_transcript(session_doc, evaluation_doc) if include_transcript else []

    generated_questions = [
        {"questionText": str(item.get("text") or "").strip()}
        for item in (session_doc.get("questions") or [])
        if str(item.get("text") or "").strip()
    ]

    jd_analysis = session_doc.get("jd_analysis") or _jd_analysis(str(session_doc.get("job_description") or ""))

    resume_snapshot = session_doc.get("structured_resume_snapshot")
    if not resume_snapshot and resume_doc and isinstance(resume_doc.get("parsed"), dict):
        parsed = ResumeParsedData(**resume_doc["parsed"])
        resume_snapshot = _build_resume_snapshot(parsed, current_user)

    final_report = None
    if status == "completed" or include_transcript:
        final_report = _build_final_report(scores, transcript, evaluation_doc)

    created_at = session_doc.get("created_at") or session_doc.get("createdAt") or now_ist()

    return {
        "_id": str(session_doc.get("_id") or ""),
        "jobTitle": session_doc.get("role") or session_doc.get("jobTitle") or "",
        "company": session_doc.get("company") or "",
        "status": status,
        "createdAt": created_at,
        "duration": int(session_doc.get("duration_minutes") or session_doc.get("duration") or 20),
        "difficulty": _difficulty_to_frontend(str(session_doc.get("difficulty") or "Moderate")),
        "mode": session_doc.get("mode") or "Technical",
        "jdAnalysis": jd_analysis,
        "generatedQuestions": generated_questions,
        "questionBank": {
            "metadata": {
                "total_questions": len(generated_questions),
            },
            "questions": generated_questions,
        },
        "questions": transcript,
        "scores": scores,
        "finalReport": final_report,
        "resumeSnapshot": resume_snapshot,
        "resume_id": session_doc.get("resume_id"),
    }


@router.get("/interviews")
async def list_interviews(
    page: int = Query(default=1, ge=1),
    limit: int = Query(default=5, ge=1, le=50),
    status_filter: str | None = Query(default=None, alias="status"),
    search: str | None = Query(default=None),
    from_date_raw: str | None = Query(default=None, alias="from"),
    to_date_raw: str | None = Query(default=None, alias="to"),
    current_user: dict = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_database()
    raw_sessions = await db[SESSIONS_COLLECTION].find({"user_id": current_user["_id"]}).sort("created_at", -1).to_list(length=500)

    sessions = [serialize_document(item) or {} for item in raw_sessions]

    search_query = (search or "").strip().lower()
    normalized_status = (status_filter or "all").strip().lower()
    from_date = _parse_iso_date(from_date_raw)
    to_date = _parse_iso_date(to_date_raw)

    filtered_sessions: list[dict[str, Any]] = []

    for session_doc in sessions:
        mapped_status = _status_to_frontend(
            session_doc.get("status"),
            session_doc.get("state"),
            bool(session_doc.get("questions")),
        )

        if normalized_status not in {"", "all"} and mapped_status != normalized_status:
            continue

        role = str(session_doc.get("role") or "").lower()
        company = str(session_doc.get("company") or "").lower()
        if search_query and search_query not in role and search_query not in company:
            continue

        created_at = session_doc.get("created_at")
        created_date: date | None = None
        if isinstance(created_at, datetime):
            created_date = ensure_ist_datetime(created_at).date()
        elif isinstance(created_at, str):
            parsed_created = parse_datetime_to_ist(created_at)
            created_date = parsed_created.date() if parsed_created else None

        if from_date and created_date and created_date < from_date:
            continue
        if to_date and created_date and created_date > to_date:
            continue

        filtered_sessions.append(session_doc)

    total = len(filtered_sessions)
    total_pages = max(1, (total + limit - 1) // limit)
    if page > total_pages and total > 0:
        page = total_pages

    start = (page - 1) * limit
    end = start + limit
    page_sessions = filtered_sessions[start:end]

    completed_sessions = [
        session_doc
        for session_doc in filtered_sessions
        if _status_to_frontend(session_doc.get("status"), session_doc.get("state"), bool(session_doc.get("questions"))) == "completed"
    ]

    summary_ids: set[str] = set()
    for item in page_sessions[:]:
        if item.get("_id"):
            summary_ids.add(str(item["_id"]))
    for item in completed_sessions[:2]:
        if item.get("_id"):
            summary_ids.add(str(item["_id"]))

    evaluations_map: dict[str, dict[str, Any]] = {}
    if summary_ids:
        evaluation_rows = await db[EVALUATIONS_COLLECTION].find(
            {
                "user_id": current_user["_id"],
                "session_id": {"$in": list(summary_ids)},
            }
        ).to_list(length=len(summary_ids))
        evaluations_map = {
            str(row.get("session_id")): (serialize_document(row) or {})
            for row in evaluation_rows
            if row.get("session_id")
        }

    interviews = [
        _build_interview_payload(
            session_doc,
            evaluations_map.get(str(session_doc.get("_id"))),
            include_transcript=False,
            current_user=current_user,
        )
        for session_doc in page_sessions
    ]

    completed_payloads = [
        _build_interview_payload(
            session_doc,
            evaluations_map.get(str(session_doc.get("_id"))),
            include_transcript=False,
            current_user=current_user,
        )
        for session_doc in completed_sessions[:2]
    ]

    total_minutes = sum(int(item.get("duration_minutes") or item.get("duration") or 0) for item in filtered_sessions)
    scored_values = [_as_float(item.get("score"), 0.0) for item in filtered_sessions if item.get("score") is not None]
    average_score = round(mean(scored_values), 2) if scored_values else 0.0

    return {
        "interviews": interviews,
        "pagination": {
            "page": page,
            "limit": limit,
            "total": total,
            "totalPages": total_pages,
            "hasNext": page < total_pages,
            "hasPrev": page > 1,
        },
        "summary": {
            "total": total,
            "completed": len(completed_sessions),
            "totalMinutes": total_minutes,
            "averageScore": average_score,
            "latestCompleted": completed_payloads[0] if len(completed_payloads) > 0 else None,
            "previousCompleted": completed_payloads[1] if len(completed_payloads) > 1 else None,
        },
    }


@router.post("/interviews", status_code=status.HTTP_201_CREATED)
async def create_interview(
    jobTitle: str = Form(...),
    company: str = Form(...),
    jobDescription: str = Form(...),
    difficulty: str = Form("Moderate"),
    duration: int = Form(20),
    resume: UploadFile = File(...),
    current_user: dict = Depends(get_current_user),
) -> dict[str, Any]:
    role_text = (jobTitle or "").strip()
    company_text = (company or "").strip()

    if len(role_text) < 2:
        raise HTTPException(status_code=422, detail="Job title must be at least 2 characters")

    if len(company_text) < 2:
        raise HTTPException(status_code=422, detail="Company must be at least 2 characters")

    if not resume.filename:
        raise HTTPException(status_code=400, detail="Resume file is required")

    if duration < 10 or duration > 30:
        raise HTTPException(status_code=422, detail="Duration must be between 10 and 30 minutes")

    if len(jobDescription.strip()) < 50:
        raise HTTPException(status_code=422, detail="Job description must be at least 50 characters")

    if not resume.filename.lower().endswith(".pdf"):
        raise HTTPException(status_code=400, detail="Only PDF resumes are supported")

    file_bytes = await resume.read()
    max_bytes = settings.max_upload_mb * 1024 * 1024
    if len(file_bytes) > max_bytes:
        raise HTTPException(status_code=413, detail=f"File is too large. Max {settings.max_upload_mb} MB")

    try:
        parsed_resume, extracted_text = await resume_parser_service.parse_resume_pdf(file_bytes)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    db = get_database()
    now = now_ist()

    resume_doc = {
        "user_id": current_user["_id"],
        "file_name": resume.filename,
        "mime_type": resume.content_type or "application/pdf",
        "parsed": parsed_resume.model_dump(),
        "raw_text": extracted_text,
        "created_at": now,
        "updated_at": now,
    }
    resume_result = await db[RESUMES_COLLECTION].insert_one(resume_doc)
    resume_id = str(resume_result.inserted_id)

    jd_analysis = _jd_analysis(jobDescription)
    snapshot = _build_resume_snapshot(parsed_resume, current_user)

    try:
        session_payload = InterviewSessionCreate(
            role=role_text,
            company=company_text,
            resume_id=resume_id,
            job_description=jobDescription.strip(),
            difficulty=_difficulty_to_backend(difficulty),
            mode=InterviewMode.technical,
            duration_minutes=duration,
        )
    except ValidationError as exc:
        messages = []
        for error in exc.errors():
            field_name = ".".join(str(part) for part in error.get("loc", []))
            field_message = str(error.get("msg") or "Invalid value")
            messages.append(f"{field_name}: {field_message}" if field_name else field_message)

        detail = "; ".join(messages) if messages else "Invalid interview input"
        raise HTTPException(status_code=422, detail=detail) from exc

    session_response = await interview_engine_service.create_session(user_id=current_user["_id"], payload=session_payload)

    session_object_id = _parse_object_id(session_response.id)
    await db[SESSIONS_COLLECTION].update_one(
        {"_id": session_object_id, "user_id": current_user["_id"]},
        {
            "$set": {
                "status": "Ready",
                "jd_analysis": jd_analysis,
                "structured_resume_snapshot": snapshot,
                "updated_at": now_ist(),
            }
        },
    )

    session_doc = await db[SESSIONS_COLLECTION].find_one({"_id": session_object_id, "user_id": current_user["_id"]})
    if not session_doc:
        raise HTTPException(status_code=500, detail="Failed to load created interview")

    serialized = serialize_document(session_doc) or {}
    interview_payload = _build_interview_payload(
        serialized,
        evaluation_doc=None,
        include_transcript=False,
        current_user=current_user,
    )

    return {"interview": interview_payload}


@router.get("/interviews/{session_id}")
async def get_interview(session_id: str, current_user: dict = Depends(get_current_user)) -> dict[str, Any]:
    db = get_database()

    session_doc = await db[SESSIONS_COLLECTION].find_one({"_id": _parse_object_id(session_id), "user_id": current_user["_id"]})
    if not session_doc:
        raise HTTPException(status_code=404, detail="Interview not found")

    serialized_session = serialize_document(session_doc) or {}
    evaluation_doc = await db[EVALUATIONS_COLLECTION].find_one({"session_id": session_id, "user_id": current_user["_id"]})
    serialized_evaluation = serialize_document(evaluation_doc) if evaluation_doc else None

    resume_doc = None
    resume_id = serialized_session.get("resume_id")
    if resume_id:
        try:
            resume_doc = await db[RESUMES_COLLECTION].find_one({"_id": ObjectId(resume_id), "user_id": current_user["_id"]})
            resume_doc = serialize_document(resume_doc) if resume_doc else None
        except Exception:
            resume_doc = None

    interview_payload = _build_interview_payload(
        serialized_session,
        serialized_evaluation,
        include_transcript=True,
        current_user=current_user,
        resume_doc=resume_doc,
    )

    return {"interview": interview_payload}


@router.post("/interviews/{session_id}/start")
async def start_interview(session_id: str, current_user: dict = Depends(get_current_user)) -> dict[str, Any]:
    db = get_database()

    turn = await interview_engine_service.start_session(session_id=session_id, user_id=current_user["_id"])

    session_doc = await db[SESSIONS_COLLECTION].find_one({"_id": _parse_object_id(session_id), "user_id": current_user["_id"]})
    if not session_doc:
        raise HTTPException(status_code=404, detail="Interview not found")

    serialized_session = serialize_document(session_doc) or {}
    question_number = int(serialized_session.get("current_question_index") or 0) + 1
    question_text = ""

    if turn.next_question and turn.next_question.text:
        question_text = turn.next_question.text
    elif turn.current_question and turn.current_question.text:
        question_text = turn.current_question.text

    return {
        "question": question_text,
        "question_number": question_number,
        "completed": bool(turn.completed),
        "session_remaining_seconds": turn.session_remaining_seconds,
    }


@router.post("/interviews/{session_id}/answer")
async def answer_interview(
    session_id: str,
    payload: InterviewAnswerPayload,
    background_tasks: BackgroundTasks,
    current_user: dict = Depends(get_current_user),
) -> dict[str, Any]:
    transcript = _sanitize_answer_transcript(
        transcript=(payload.rawTranscript or payload.answer or ""),
        prompt=payload.question,
    )
    if not transcript:
        raise HTTPException(status_code=422, detail="Answer cannot be empty")

    service_payload = InterviewAnswerSubmission(
        transcript=transcript,
        speech_rate_wpm=0,
        silence_ms=0,
    )

    turn = await interview_engine_service.submit_answer(
        session_id=session_id,
        user_id=current_user["_id"],
        payload=service_payload,
        background_tasks=background_tasks,
    )

    db = get_database()
    session_doc = await db[SESSIONS_COLLECTION].find_one({"_id": _parse_object_id(session_id), "user_id": current_user["_id"]})
    if not session_doc:
        raise HTTPException(status_code=404, detail="Interview not found")

    serialized_session = serialize_document(session_doc) or {}
    question_number = int(serialized_session.get("current_question_index") or 0) + 1

    feedback_text = " ".join(turn.feedback.tips).strip() if turn.feedback and turn.feedback.tips else ""

    response: dict[str, Any] = {
        "evaluation": {
            "feedback": feedback_text,
        },
        "completed": bool(turn.completed),
        "question_number": question_number,
        "session_remaining_seconds": turn.session_remaining_seconds,
    }

    if turn.next_question and turn.next_question.text and not turn.completed:
        response["next_question"] = turn.next_question.text

    return response


@router.post("/interviews/{session_id}/end")
async def end_interview(session_id: str, current_user: dict = Depends(get_current_user)) -> dict[str, Any]:
    db = get_database()

    session_object_id = _parse_object_id(session_id)
    session_doc = await db[SESSIONS_COLLECTION].find_one({"_id": session_object_id, "user_id": current_user["_id"]})
    if not session_doc:
        raise HTTPException(status_code=404, detail="Interview not found")

    await db[SESSIONS_COLLECTION].update_one(
        {"_id": session_object_id, "user_id": current_user["_id"]},
        {
            "$set": {
                "status": "Completed",
                "state": "COMPLETED",
                "updated_at": now_ist(),
            }
        },
    )

    updated_doc = await db[SESSIONS_COLLECTION].find_one({"_id": session_object_id, "user_id": current_user["_id"]})
    serialized_session = serialize_document(updated_doc) if updated_doc else serialize_document(session_doc)
    serialized_session = serialized_session or {}

    evaluation_doc = await db[EVALUATIONS_COLLECTION].find_one({"session_id": session_id, "user_id": current_user["_id"]})
    serialized_evaluation = serialize_document(evaluation_doc) if evaluation_doc else None

    transcript = _build_transcript(serialized_session, serialized_evaluation)
    scores = _compute_scores(serialized_session, serialized_evaluation)
    final_report = _build_final_report(scores, transcript, serialized_evaluation)

    return {"finalReport": final_report}


@router.post("/interviews/{session_id}/interrupt")
async def interrupt_interview(session_id: str, current_user: dict = Depends(get_current_user)) -> dict[str, Any]:
    db = get_database()

    result = await db[SESSIONS_COLLECTION].update_one(
        {"_id": _parse_object_id(session_id), "user_id": current_user["_id"]},
        {
            "$set": {
                "status": "Interrupted",
                "state": "COMPLETED",
                "updated_at": now_ist(),
            }
        },
    )

    if result.matched_count == 0:
        raise HTTPException(status_code=404, detail="Interview not found")

    return {"ok": True, "status": "interrupted"}
