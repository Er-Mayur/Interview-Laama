import asyncio
from datetime import datetime, timedelta
import re
from uuid import uuid4

from bson import ObjectId
from fastapi import BackgroundTasks, HTTPException, status

from db.database import get_database
from db.models import EVALUATIONS_COLLECTION, RESUMES_COLLECTION, SESSIONS_COLLECTION, serialize_document
from core.timezone import ensure_ist_datetime, now_ist, parse_datetime_to_ist
from schemas.evaluation import QuestionEvaluation, SessionEvaluationResponse
from schemas.interview import (
    DifficultyLevel,
    InterviewAnswerSubmission,
    InterviewQuestion,
    InterviewSessionCreate,
    InterviewSessionResponse,
    InterviewState,
    QuestionType,
    LiveTurnResponse,
    RealTimeFeedback,
    SessionStatusResponse,
)
from schemas.resume import ResumeParsedData
from services.evaluator import evaluator_service
from services.question_generator import question_generator_service
from services.stt import build_realtime_feedback
from services.tts import create_tts_service


class InterviewEngineService:
    def __init__(self) -> None:
        self.tts_service = create_tts_service(provider="text")

    async def _find_session(self, session_id: str, user_id: str) -> dict:
        db = get_database()
        session = await db[SESSIONS_COLLECTION].find_one({"_id": ObjectId(session_id), "user_id": user_id})
        if not session:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")
        return session

    def _parse_question(self, raw: dict) -> InterviewQuestion:
        return InterviewQuestion(**raw)

    def _coerce_datetime(self, value: object) -> datetime | None:
        if isinstance(value, datetime):
            return ensure_ist_datetime(value)

        if isinstance(value, str):
            return parse_datetime_to_ist(value)

        return None

    def _resolve_session_timing(self, session: dict, now: datetime) -> tuple[datetime, datetime, int]:
        started_at = self._coerce_datetime(session.get("started_at")) or now
        duration_minutes = int(session.get("duration_minutes") or 20)
        ends_at = self._coerce_datetime(session.get("ends_at")) or (started_at + timedelta(minutes=duration_minutes))
        remaining_seconds = max(0, int((ends_at - now).total_seconds()))
        return started_at, ends_at, remaining_seconds

    def _session_remaining_for_response(self, session: dict, now: datetime) -> int | None:
        ends_at = self._coerce_datetime(session.get("ends_at"))
        if not ends_at:
            return None
        return max(0, int((ends_at - now).total_seconds()))

    def _sanitize_transcript_against_question(self, transcript: str, question_text: str) -> str:
        cleaned = " ".join((transcript or "").split()).strip()
        if not cleaned:
            return ""

        prompt = (question_text or "").strip()
        if not prompt:
            return cleaned

        def _tokens(value: str) -> list[str]:
            normalized = re.sub(r"[^a-z0-9\s]", " ", str(value or "").lower())
            normalized = " ".join(normalized.split())
            if not normalized:
                return []
            return [token for token in normalized.split(" ") if token]

        def _is_mostly_prompt_echo(candidate: str, prompt_text: str) -> bool:
            candidate_tokens = _tokens(candidate)
            prompt_tokens_local = _tokens(prompt_text)

            if len(candidate_tokens) < 4 or len(prompt_tokens_local) < 4:
                return False

            candidate_text = " ".join(candidate_tokens)
            prompt_normalized = " ".join(prompt_tokens_local)

            if candidate_text == prompt_normalized:
                return True
            if candidate_text.startswith(prompt_normalized):
                return True
            if prompt_normalized.startswith(candidate_text) and len(candidate_tokens) >= int(len(prompt_tokens_local) * 0.55):
                return True

            prompt_set = set(prompt_tokens_local)
            overlap = sum(1 for token in candidate_tokens if token in prompt_set)
            overlap_ratio = overlap / max(1, len(candidate_tokens))
            coverage_ratio = overlap / max(1, len(prompt_tokens_local))
            return overlap_ratio >= 0.82 and coverage_ratio >= 0.55

        prompt_tokens = [token for token in re.findall(r"[A-Za-z0-9]+", prompt) if token]
        if len(prompt_tokens) < 3:
            return cleaned

        if _is_mostly_prompt_echo(cleaned, prompt):
            return ""

        pattern = re.compile(r"\b" + r"\W+".join(re.escape(token) for token in prompt_tokens) + r"\b", re.IGNORECASE)
        sanitized = pattern.sub(" ", cleaned)
        sanitized = " ".join(sanitized.split()).strip()

        sanitized_tokens = _tokens(sanitized)
        if not sanitized_tokens:
            return ""

        if _is_mostly_prompt_echo(sanitized, prompt):
            return ""

        if _is_mostly_prompt_echo(cleaned, prompt) and len(sanitized_tokens) < 5:
            return ""

        return sanitized

    def _max_bonus_questions(self, duration_minutes: int) -> int:
        # Bonus flow should not be tightly fixed by count. Keep asking while
        # time remains, with a high safety cap to avoid runaway loops.
        safe_duration = max(1, int(duration_minutes or 20))
        return max(30, safe_duration * 12)

    def _minimum_seconds_for_bonus(self, duration_minutes: int) -> int:
        # Keep bonus questions flowing until the closing seconds of session.
        _ = max(1, int(duration_minutes or 20))
        return 20

    def _follow_up_limit(self, base_question_count: int) -> int:
        return max(1, min(3, max(1, base_question_count) // 3))

    def _should_generate_follow_up(
        self,
        *,
        current_question: InterviewQuestion,
        transcript: str,
        used: int,
        limit: int,
        remaining_questions: int,
    ) -> bool:
        if used >= limit:
            return False

        if remaining_questions <= 0:
            return False

        if current_question.question_type == QuestionType.follow_up:
            return False

        if current_question.text.strip().lower() == "tell me about yourself":
            return False

        if current_question.question_type not in {QuestionType.technical, QuestionType.project}:
            return False

        word_count = len([word for word in transcript.split() if word.strip()])
        return word_count >= 10

    async def _generate_bonus_topic_question(
        self,
        *,
        session: dict,
        user_id: str,
        current_difficulty: object,
    ) -> InterviewQuestion | None:
        db = get_database()

        resume_data = ResumeParsedData()
        resume_id = session.get("resume_id")
        if resume_id:
            try:
                resume_doc = await db[RESUMES_COLLECTION].find_one({"_id": ObjectId(str(resume_id)), "user_id": user_id})
            except Exception:
                resume_doc = None

            if resume_doc:
                with_resume = resume_doc.get("parsed") or {}
                try:
                    resume_data = ResumeParsedData(**with_resume)
                except Exception:
                    resume_data = ResumeParsedData()

        existing_questions = session.get("questions", [])
        asked_texts = [
            str(item.get("text") or "").strip()
            for item in existing_questions
            if isinstance(item, dict) and str(item.get("text") or "").strip()
        ]
        asked_set = {text.lower() for text in asked_texts}
        bonus_index = int(session.get("bonus_questions_asked") or 0) + 1

        difficulty = current_difficulty
        if not isinstance(difficulty, DifficultyLevel):
            try:
                difficulty = DifficultyLevel(str(current_difficulty).lower())
            except Exception:
                difficulty = DifficultyLevel.medium

        role = str(session.get("role") or "Software Engineer").strip()
        company = str(session.get("company") or "the company").strip()

        candidates: list[tuple[str, QuestionType]] = []

        for project in resume_data.projects[:4]:
            project_name = str(project.name or "").strip() or "your recent project"
            tech_stack = [str(item).strip() for item in (project.tech_stack or []) if str(item).strip()]
            tech_hint = ", ".join(tech_stack[:3])

            if tech_hint:
                text = (
                    f"In {project_name}, if the {tech_hint} path fails under production load, "
                    "what would break first and what is your first mitigation?"
                )
            else:
                text = (
                    f"In {project_name}, what implementation bottleneck would you expect first at scale, "
                    "and how would you contain impact quickly?"
                )
            candidates.append((text, QuestionType.project))

        for exp in resume_data.experience[:3]:
            title = str(exp.title or "").strip()
            exp_company = str(exp.company or "").strip()
            context = " at ".join(part for part in [title, exp_company] if part).strip() or "your previous role"
            text = (
                f"From {context}, what design decision gave the biggest reliability gain, "
                f"and how would you apply it for {role} at {company}?"
            )
            candidates.append((text, QuestionType.technical))

        flattened_skills = [str(skill).strip() for skill in resume_data.flattened_skills() if str(skill).strip()]
        for skill in flattened_skills[:4]:
            text = (
                f"Using {skill}, which failure mode is easiest to miss during implementation, "
                "and how do you detect it early in real deployments?"
            )
            candidates.append((text, QuestionType.technical))

        for cert in resume_data.certifications[:2]:
            cert_name = str(cert.name or "").strip()
            if not cert_name:
                continue
            text = (
                f"Your {cert_name} certification suggests strong fundamentals; "
                f"where would you apply that first in this {role} interview context, and why?"
            )
            candidates.append((text, QuestionType.company_specific))

        candidates.append(
            (
                f"For {role} at {company}, what single architecture change would you make first "
                "to improve reliability and observability under growth?",
                QuestionType.company_specific,
            )
        )

        for text, question_type in candidates:
            normalized = " ".join(text.split()).strip()
            lowered = normalized.lower()
            if not normalized:
                continue
            if lowered == "tell me about yourself":
                continue
            if lowered in asked_set:
                continue
            return InterviewQuestion(
                question_id=str(uuid4()),
                question_type=question_type,
                text=normalized,
                difficulty=difficulty,
            )

        fallback_text = (
            f"Bonus question {bonus_index}: For {role} at {company}, "
            "which implementation risk would you address first right now, and why?"
        )
        return InterviewQuestion(
            question_id=str(uuid4()),
            question_type=QuestionType.technical,
            text=fallback_text,
            difficulty=difficulty,
        )

    async def create_session(self, user_id: str, payload: InterviewSessionCreate) -> InterviewSessionResponse:
        db = get_database()

        resume_doc = await db[RESUMES_COLLECTION].find_one({"_id": ObjectId(payload.resume_id), "user_id": user_id})
        if not resume_doc:
            raise HTTPException(status_code=404, detail="Resume not found")

        resume_data = ResumeParsedData(**resume_doc.get("parsed", {}))

        question_count = max(5, min(10, payload.duration_minutes // 3))
        follow_up_limit = self._follow_up_limit(question_count)
        questions = await question_generator_service.generate_questions(
            role=payload.role,
            company=payload.company,
            difficulty=payload.difficulty,
            mode=payload.mode.value,
            resume_data=resume_data,
            job_description=payload.job_description,
            last_questions=[],
            count=question_count,
        )

        now = now_ist()
        session_doc = {
            "user_id": user_id,
            "role": payload.role,
            "company": payload.company,
            "mode": payload.mode.value,
            "difficulty": payload.difficulty.value,
            "job_description": payload.job_description,
            "duration_minutes": payload.duration_minutes,
            "resume_id": payload.resume_id,
            "questions": [question.model_dump() for question in questions],
            "current_question_index": 0,
            "dynamic_followups_used": 0,
            "dynamic_followups_limit": follow_up_limit,
            "bonus_questions_asked": 0,
            "answers": [],
            "feedback_log": [],
            "memory": {
                "last_questions": [question.text for question in questions],
                "user_answers": [],
            },
            "state": InterviewState.init.value,
            "status": "Created",
            "score": None,
            "created_at": now,
            "updated_at": now,
        }

        result = await db[SESSIONS_COLLECTION].insert_one(session_doc)
        session_doc["_id"] = result.inserted_id
        serialized = serialize_document(session_doc)

        return InterviewSessionResponse(
            id=serialized["_id"],
            role=serialized["role"],
            company=serialized["company"],
            mode=serialized["mode"],
            difficulty=serialized["difficulty"],
            state=serialized["state"],
            status=serialized["status"],
            duration_minutes=serialized["duration_minutes"],
            created_at=serialized["created_at"],
        )

    async def start_session(self, session_id: str, user_id: str) -> LiveTurnResponse:
        db = get_database()
        session = await self._find_session(session_id=session_id, user_id=user_id)

        questions = session.get("questions", [])
        if not questions:
            raise HTTPException(status_code=400, detail="No questions generated for this session")

        now = now_ist()
        started_at, ends_at, remaining_seconds = self._resolve_session_timing(session, now)

        if remaining_seconds <= 0:
            await db[SESSIONS_COLLECTION].update_one(
                {"_id": session["_id"]},
                {
                    "$set": {
                        "state": InterviewState.completed.value,
                        "status": "Completed",
                        "started_at": started_at,
                        "ends_at": ends_at,
                        "updated_at": now,
                    }
                },
            )
            return LiveTurnResponse(
                state=InterviewState.completed,
                current_question=None,
                next_question=None,
                feedback=RealTimeFeedback(tips=["Interview duration completed. Preparing final report."]),
                completed=True,
                waiting_for_evaluation=False,
                session_remaining_seconds=0,
            )

        current_index = int(session.get("current_question_index", 0))
        current_question = self._parse_question(questions[current_index])

        await db[SESSIONS_COLLECTION].update_one(
            {"_id": session["_id"]},
            {
                "$set": {
                    "state": InterviewState.asking.value,
                    "status": "Live",
                    "started_at": started_at,
                    "ends_at": ends_at,
                    "updated_at": now,
                }
            },
        )

        await self.tts_service.synthesize(current_question.text)

        return LiveTurnResponse(
            state=InterviewState.asking,
            current_question=current_question,
            next_question=current_question,
            feedback=RealTimeFeedback(tips=["Interview started. Listen carefully and answer with STAR structure."]),
            completed=False,
            waiting_for_evaluation=False,
            session_remaining_seconds=remaining_seconds,
        )

    async def submit_answer(
        self,
        session_id: str,
        user_id: str,
        payload: InterviewAnswerSubmission,
        background_tasks: BackgroundTasks,
    ) -> LiveTurnResponse:
        db = get_database()
        session = await self._find_session(session_id=session_id, user_id=user_id)

        questions = session.get("questions", [])
        if not questions:
            raise HTTPException(status_code=400, detail="Session has no questions")

        current_index = int(session.get("current_question_index", 0))
        if current_index >= len(questions):
            raise HTTPException(status_code=400, detail="Session is already completed")

        current_question = self._parse_question(questions[current_index])
        transcript = self._sanitize_transcript_against_question(payload.transcript, current_question.text)
        now = now_ist()
        started_at, ends_at, remaining_seconds = self._resolve_session_timing(session, now)

        last_questions_memory = [
            str(item).strip()
            for item in (session.get("memory", {}).get("last_questions", []) if isinstance(session.get("memory"), dict) else [])
            if isinstance(item, str) and item.strip()
        ]
        current_question_text = current_question.text.strip()
        if current_question_text:
            last_questions_memory.append(current_question_text)
            seen_last: set[str] = set()
            deduped_last: list[str] = []
            for question_text in last_questions_memory:
                key = question_text.lower()
                if key in seen_last:
                    continue
                seen_last.add(key)
                deduped_last.append(question_text)
            last_questions_memory = deduped_last[-40:]

        if len(transcript.split()) < 3:
            if remaining_seconds <= 0:
                await db[SESSIONS_COLLECTION].update_one(
                    {"_id": session["_id"]},
                    {
                        "$set": {
                            "state": InterviewState.completed.value,
                            "status": "Completed",
                            "started_at": started_at,
                            "ends_at": ends_at,
                            "updated_at": now,
                        }
                    },
                )
                return LiveTurnResponse(
                    state=InterviewState.completed,
                    current_question=None,
                    next_question=None,
                    feedback=RealTimeFeedback(tips=["Interview duration completed. Preparing final report."]),
                    completed=True,
                    waiting_for_evaluation=False,
                    session_remaining_seconds=0,
                )

            tips = [
                "I could not capture enough speech. Please answer again.",
                "Mic check: keep a steady pace and avoid very short responses.",
            ]
            await db[SESSIONS_COLLECTION].update_one(
                {"_id": session["_id"]},
                {
                    "$set": {
                        "state": InterviewState.asking.value,
                        "status": "Live",
                        "started_at": started_at,
                        "ends_at": ends_at,
                        "updated_at": now,
                    },
                    "$push": {
                        "feedback_log": {
                            "tips": tips,
                            "created_at": now,
                            "question_id": current_question.question_id,
                        }
                    },
                },
            )
            return LiveTurnResponse(
                state=InterviewState.asking,
                current_question=current_question,
                next_question=current_question,
                feedback=RealTimeFeedback(tips=tips),
                completed=False,
                waiting_for_evaluation=False,
                session_remaining_seconds=remaining_seconds,
            )

        tips = build_realtime_feedback(
            speech_rate_wpm=payload.speech_rate_wpm,
            silence_ms=payload.silence_ms,
        )

        answer_record = {
            "question_id": current_question.question_id,
            "question_text": current_question.text,
            "transcript": transcript,
            "speech_rate_wpm": payload.speech_rate_wpm,
            "silence_ms": payload.silence_ms,
            "created_at": now_ist(),
        }

        memory = session.get("memory", {"last_questions": [], "user_answers": []})
        user_answers = list(memory.get("user_answers", []))
        user_answers.append(transcript)

        update_ops: dict = {
            "$set": {
                "state": InterviewState.evaluating.value,
                "status": "Live",
                "started_at": started_at,
                "ends_at": ends_at,
                "updated_at": now,
                "memory.user_answers": user_answers[-20:],
                "memory.last_questions": last_questions_memory,
            },
            "$push": {
                "answers": answer_record,
                "feedback_log": {
                    "tips": tips,
                    "created_at": now,
                    "question_id": current_question.question_id,
                },
            },
        }

        next_index = current_index + 1
        next_question: InterviewQuestion | None = None
        completed = next_index >= len(questions)
        time_remaining_after_answer = max(0, int((ends_at - now_ist()).total_seconds()))

        follow_ups_used = int(session.get("dynamic_followups_used") or 0)
        follow_ups_limit = int(session.get("dynamic_followups_limit") or self._follow_up_limit(len(questions)))
        remaining_questions = max(0, len(questions) - next_index)

        if time_remaining_after_answer > 0:
            should_generate_follow_up = self._should_generate_follow_up(
                current_question=current_question,
                transcript=transcript,
                used=follow_ups_used,
                limit=follow_ups_limit,
                remaining_questions=remaining_questions,
            )

            if should_generate_follow_up:
                try:
                    follow_up_question = await asyncio.wait_for(
                        question_generator_service.generate_follow_up(
                            company=str(session.get("company") or "the company"),
                            previous_question=current_question.text,
                            candidate_answer=transcript,
                            difficulty=current_question.difficulty,
                        ),
                        timeout=4.0,
                    )
                except Exception:
                    follow_up_question = None

                if follow_up_question and follow_up_question.text.strip():
                    follow_up_question.follow_up_for = current_question.question_id

                    mutable_questions = list(questions)
                    mutable_questions.insert(next_index, follow_up_question.model_dump())

                    next_question = follow_up_question
                    completed = False

                    update_ops["$set"].update(
                        {
                            "questions": mutable_questions,
                            "current_question_index": next_index,
                            "state": InterviewState.asking.value,
                            "status": "Live",
                            "dynamic_followups_used": follow_ups_used + 1,
                            "dynamic_followups_limit": follow_ups_limit,
                            "memory.last_questions": (last_questions_memory + [follow_up_question.text.strip()])[-40:],
                        }
                    )

            elif completed:
                bonus_questions_asked = int(session.get("bonus_questions_asked") or 0)
                duration_minutes = int(session.get("duration_minutes") or 20)
                max_bonus_questions = self._max_bonus_questions(duration_minutes)
                min_seconds_for_bonus = self._minimum_seconds_for_bonus(duration_minutes)

                if bonus_questions_asked < max_bonus_questions and time_remaining_after_answer >= min_seconds_for_bonus:
                    bonus_question = await self._generate_bonus_topic_question(
                        session=session,
                        user_id=user_id,
                        current_difficulty=current_question.difficulty,
                    )

                    if bonus_question and bonus_question.text.strip():
                        bonus_question.follow_up_for = None

                        mutable_questions = list(questions)
                        mutable_questions.append(bonus_question.model_dump())

                        next_index = len(mutable_questions) - 1
                        next_question = bonus_question
                        completed = False

                        update_ops["$set"].update(
                            {
                                "questions": mutable_questions,
                                "current_question_index": next_index,
                                "state": InterviewState.asking.value,
                                "status": "Live",
                                "bonus_questions_asked": bonus_questions_asked + 1,
                                "memory.last_questions": (last_questions_memory + [bonus_question.text.strip()])[-40:],
                            }
                        )

        if time_remaining_after_answer <= 0:
            completed = True
            next_question = None
            update_ops["$set"].update(
                {
                    "state": InterviewState.completed.value,
                    "status": "Completed",
                }
            )
        elif next_question is not None:
            pass
        elif not completed:
            next_question = self._parse_question(questions[next_index])
            update_ops["$set"].update(
                {
                    "current_question_index": next_index,
                    "state": InterviewState.asking.value,
                    "status": "Live",
                }
            )
        else:
            update_ops["$set"].update(
                {
                    "state": InterviewState.completed.value,
                    "status": "Completed",
                }
            )

        await db[SESSIONS_COLLECTION].update_one({"_id": session["_id"]}, update_ops)

        background_tasks.add_task(
            self._evaluate_answer_background,
            session_id,
            user_id,
            current_question.question_id,
            current_question.text,
            transcript,
        )

        if next_question:
            await self.tts_service.synthesize(next_question.text)

        return LiveTurnResponse(
            state=InterviewState.completed if completed else InterviewState.asking,
            current_question=current_question,
            next_question=next_question,
            feedback=RealTimeFeedback(tips=tips),
            completed=completed,
            waiting_for_evaluation=True,
            session_remaining_seconds=time_remaining_after_answer,
        )

    async def _evaluate_answer_background(
        self,
        session_id: str,
        user_id: str,
        question_id: str,
        question_text: str,
        answer_text: str,
    ) -> None:
        db = get_database()
        evaluation = await evaluator_service.evaluate_answer(
            question_id=question_id,
            question=question_text,
            answer=answer_text,
        )

        existing = await db[EVALUATIONS_COLLECTION].find_one({"session_id": session_id, "user_id": user_id})
        now = now_ist()

        if existing:
            question_evals = [QuestionEvaluation(**item) for item in existing.get("question_evaluations", [])]
            replaced = False
            for index, item in enumerate(question_evals):
                if item.question_id == question_id:
                    question_evals[index] = evaluation
                    replaced = True
                    break
            if not replaced:
                question_evals.append(evaluation)
        else:
            question_evals = [evaluation]

        summary = evaluator_service.summarize(question_evals)

        evaluation_doc = {
            "session_id": session_id,
            "user_id": user_id,
            "overall_score": summary["overall_score"],
            "question_evaluations": [item.model_dump() for item in question_evals],
            "strengths": summary["strengths"],
            "weaknesses": summary["weaknesses"],
            "suggestions": summary["suggestions"],
            "updated_at": now,
            "created_at": existing.get("created_at", now) if existing else now,
        }

        await db[EVALUATIONS_COLLECTION].update_one(
            {"session_id": session_id, "user_id": user_id},
            {"$set": evaluation_doc},
            upsert=True,
        )

        await db[SESSIONS_COLLECTION].update_one(
            {"_id": ObjectId(session_id), "user_id": user_id},
            {
                "$set": {
                    "score": summary["overall_score"],
                    "updated_at": now,
                }
            },
        )

    async def get_session_status(self, session_id: str, user_id: str) -> SessionStatusResponse:
        session = await self._find_session(session_id=session_id, user_id=user_id)
        questions = session.get("questions", [])
        current_index = int(session.get("current_question_index", 0))
        feedback_log = session.get("feedback_log", [])

        progress = 0.0
        if questions:
            progress = min(1.0, current_index / max(1, len(questions)))

        current_question = None
        if questions and current_index < len(questions):
            current_question = self._parse_question(questions[current_index])

        latest_feedback = feedback_log[-1]["tips"] if feedback_log else []
        session_remaining_seconds = self._session_remaining_for_response(session, now_ist())

        return SessionStatusResponse(
            id=str(session["_id"]),
            state=InterviewState(session.get("state", InterviewState.init.value)),
            progress=round(progress, 2),
            current_question=current_question,
            latest_feedback=RealTimeFeedback(tips=list(latest_feedback)),
            score=session.get("score"),
            session_remaining_seconds=session_remaining_seconds,
        )

    async def list_user_sessions(self, user_id: str, limit: int = 25) -> list[dict]:
        db = get_database()
        cursor = db[SESSIONS_COLLECTION].find({"user_id": user_id}).sort("created_at", -1).limit(limit)
        sessions = await cursor.to_list(length=limit)
        return [serialize_document(item) for item in sessions]

    async def get_session_evaluation(self, session_id: str, user_id: str) -> SessionEvaluationResponse:
        db = get_database()
        evaluation = await db[EVALUATIONS_COLLECTION].find_one({"session_id": session_id, "user_id": user_id})
        if not evaluation:
            raise HTTPException(status_code=404, detail="Evaluation not found")

        serialized = serialize_document(evaluation)
        return SessionEvaluationResponse(**serialized)


interview_engine_service = InterviewEngineService()
