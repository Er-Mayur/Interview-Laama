from datetime import datetime
from enum import Enum

from pydantic import BaseModel, Field


class DifficultyLevel(str, Enum):
    easy = "Easy"
    medium = "Medium"
    hard = "Hard"


class InterviewMode(str, Enum):
    hr = "HR"
    technical = "Technical"
    system_design = "System Design"


class InterviewState(str, Enum):
    init = "INIT"
    asking = "ASKING"
    listening = "LISTENING"
    processing = "PROCESSING"
    evaluating = "EVALUATING"
    completed = "COMPLETED"


class QuestionType(str, Enum):
    behavioral = "behavioral"
    technical = "technical"
    project = "project"
    company_specific = "company_specific"
    follow_up = "follow_up"


class InterviewSessionCreate(BaseModel):
    role: str = Field(min_length=2, max_length=100)
    company: str = Field(min_length=2, max_length=100)
    resume_id: str
    job_description: str = Field(min_length=50, max_length=5000)
    difficulty: DifficultyLevel
    mode: InterviewMode = InterviewMode.technical
    duration_minutes: int = Field(ge=10, le=30)


class InterviewQuestion(BaseModel):
    question_id: str
    question_type: QuestionType
    text: str
    difficulty: DifficultyLevel
    follow_up_for: str | None = None


class InterviewSessionResponse(BaseModel):
    id: str
    role: str
    company: str
    mode: InterviewMode
    difficulty: DifficultyLevel
    state: InterviewState
    status: str
    duration_minutes: int
    created_at: datetime


class InterviewAnswerSubmission(BaseModel):
    transcript: str = Field(min_length=1, max_length=8000)
    speech_rate_wpm: float = Field(default=0, ge=0, le=300)
    silence_ms: int = Field(default=0, ge=0, le=20000)


class RealTimeFeedback(BaseModel):
    tips: list[str] = Field(default_factory=list)


class LiveTurnResponse(BaseModel):
    state: InterviewState
    current_question: InterviewQuestion | None = None
    next_question: InterviewQuestion | None = None
    feedback: RealTimeFeedback
    completed: bool = False
    waiting_for_evaluation: bool = False
    session_remaining_seconds: int | None = None


class SessionStatusResponse(BaseModel):
    id: str
    state: InterviewState
    progress: float
    current_question: InterviewQuestion | None = None
    latest_feedback: RealTimeFeedback
    score: float | None = None
    session_remaining_seconds: int | None = None
